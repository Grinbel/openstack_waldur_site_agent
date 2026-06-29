"""
OpenStack Client — BaseClient implementation using openstacksdk.

Replaces the old 3-layer stack (OpenStackClient -> KeystoneClient -> keystoneclient)
with a single class that talks directly to OpenStack via ``openstack.connect()``.

Mapping:
    Resource   = Keystone Project
    Association = Keystone Role Assignment
    Limits     = Nova + Cinder + Swift quotas
    Usage      = External metrics (see usage_collector.py)
"""

from typing import Any, Optional

import openstack
import openstack.exceptions
import structlog
from waldur_site_agent.backend.clients import Association, BaseClient, ClientResource
from waldur_site_agent.backend.exceptions import BackendError

from waldur_site_agent_openstack.config import OpenStackConfig
from waldur_site_agent_openstack.utils import (
    retry_on_exception,
    sanitize_for_openstack,
)

logger = structlog.get_logger()


class OpenStackClientError(BackendError):
    """Error raised by OpenStackClient operations."""


# ---------------------------------------------------------------------------
# Quota service mapping
# ---------------------------------------------------------------------------
# Authoritative, hardcoded map of every supported quota component to the
# OpenStack service that enforces it. The component name is also the
# OpenStack-native quota key (verbatim in the Nova/Cinder SDK call), so the
# config's ``backend_components`` keys MUST be drawn from this table — that is
# the single contract that makes a Waldur limit land on the tenant.
#
#   "nova"   -> compute.update_quota_set / get_quota_set
#   "cinder" -> block_storage.update_quota_set / get_quota_set
#   "swift"  -> object_store account quota-bytes metadata
#   "none"   -> Waldur-only component, never pushed to OpenStack (e.g. GPU)
#
# To expose a new quota (or a new Cinder volume type, e.g. "gigabytes_ssd"),
# add the key here — that is the one place to edit.
QUOTA_SERVICE: dict[str, str] = {
    # Nova (compute)
    "cores": "nova",
    "ram": "nova",
    "instances": "nova",
    # Cinder (block storage): totals + per-volume-type keys (<metric>_<type>)
    "gigabytes": "cinder",
    "volumes": "cinder",
    "snapshots": "cinder",
    "gigabytes_nvme": "cinder",
    "volumes_nvme": "cinder",
    "snapshots_nvme": "cinder",
    "gigabytes_standard": "cinder",
    "volumes_standard": "cinder",
    "snapshots_standard": "cinder",
    # Swift (object storage)
    "storage_cold": "swift",
    # Waldur-only (no OpenStack quota target)
    "gpu": "none",
}

_NOVA_KEYS = frozenset(k for k, s in QUOTA_SERVICE.items() if s == "nova")
_CINDER_KEYS = frozenset(k for k, s in QUOTA_SERVICE.items() if s == "cinder")
_SWIFT_KEYS = frozenset(k for k, s in QUOTA_SERVICE.items() if s == "swift")


class OpenStackClient(BaseClient):
    """BaseClient implementation backed by openstacksdk.

    Constructor resolves the target domain and default role eagerly so that
    misconfiguration is caught at startup rather than at request time.
    """

    def __init__(self, config: OpenStackConfig) -> None:
        self.config = config
        self._conn = openstack.connect(**config.get_openstack_connect_kwargs())
        self._domain_id: str = self._resolve_domain_id()
        self._role_id: str = self._resolve_role_id()

        logger.info(
            "keystone.client.initialized",
            auth_url=config.auth_url,
            default_domain=config.default_domain,
            nova_quota_keys=sorted(_NOVA_KEYS),
            cinder_quota_keys=sorted(_CINDER_KEYS),
            swift_quota_keys=sorted(_SWIFT_KEYS),
        )

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    @retry_on_exception(max_attempts=3)
    def _resolve_domain_id(self) -> str:
        """Resolve ``config.default_domain`` to a domain ID (fail-fast)."""
        domain = self._conn.identity.find_domain(self.config.default_domain)
        if domain is None:
            raise OpenStackClientError(
                f"Domain '{self.config.default_domain}' not found in Keystone. "
                f"Check 'default_domain' in backend_settings."
            )
        return domain.id

    @retry_on_exception(max_attempts=3)
    def _resolve_role_id(self) -> str:
        """Resolve ``config.default_role`` to a role ID (fail-fast)."""
        role = self._conn.identity.find_role(self.config.default_role)
        if role is None:
            raise OpenStackClientError(
                f"Role '{self.config.default_role}' not found in Keystone. "
                f"Check 'default_role' in backend_settings."
            )
        return role.id

    @retry_on_exception(max_attempts=3)
    def _find_project(self, name: str) -> Any:
        """Find a project by name within our domain.

        Returns:
            Project resource or ``None``.
        """
        return self._conn.identity.find_project(name, domain_id=self._domain_id)

    @retry_on_exception(max_attempts=3)
    def _find_project_by_id(self, project_id: str) -> Any:
        """Find a project by UUID (needed for quota APIs)."""
        try:
            return self._conn.identity.get_project(project_id)
        except openstack.exceptions.NotFoundException:
            return None

    @retry_on_exception(max_attempts=3)
    def _ensure_user(self, username: str) -> Any:
        """Find or create a user based on ``config.create_users_if_not_exist``.

        Returns:
            User resource.

        Raises:
            OpenStackClientError: If user not found and auto-creation disabled.
        """
        user = self._conn.identity.find_user(username, domain_id=self._domain_id)
        if user is not None:
            return user

        if not self.config.create_users_if_not_exist:
            raise OpenStackClientError(
                f"User '{username}' not found and auto-creation is disabled"
            )

        user = self._conn.identity.create_user(
            name=username,
            domain_id=self._domain_id,
            enabled=self.config.user_enabled_by_default,
        )
        logger.info("keystone.user.created", user=username)
        return user

    def update_project_enabled(self, name: str, enabled: bool) -> bool:
        """Enable or disable a project. Used for downscale/pause/restore.

        Args:
            name: Project name.
            enabled: Target state.

        Returns:
            True on success, False if project not found.
        """
        project = self._find_project(name)
        if project is None:
            logger.warning(
                "keystone.project.not_found",
                resource_backend_id=name,
                action="enable_toggle",
            )
            return False
        self._conn.identity.update_project(project.id, enabled=enabled)
        logger.info(
            "keystone.project.enabled_changed",
            resource_backend_id=name,
            enabled=enabled,
        )
        return True

    @retry_on_exception(max_attempts=3)
    def set_project_description(self, name: str, description: str) -> bool:
        """Update a project's description (name is left unchanged).

        Args:
            name: Project name (== resource backend ID).
            description: New description text.

        Returns:
            True on success, False if the project was not found.
        """
        project = self._find_project(name)
        if project is None:
            logger.warning(
                "keystone.project.not_found",
                resource_backend_id=name,
                action="set_description",
            )
            return False
        self._conn.identity.update_project(project.id, description=description)
        logger.info("keystone.project.description_set", resource_backend_id=name)
        return True

    def _tag_project(self, project_id: str, tag: str) -> None:
        """Add a tag to a project."""
        try:
            self._conn.identity.update_project(project_id, tags=[tag])
        except Exception as exc:
            logger.warning(
                "keystone.project.tag_failed",
                project_id=project_id,
                tag=tag,
                error=str(exc),
            )

    @retry_on_exception(max_attempts=3)
    def _decommission_project(self, name: str) -> str:
        """Soft-delete: disable, revoke roles, stop VMs, detach volumes, tag.

        Args:
            name: Project name.

        Returns:
            Status message.
        """
        project = self._find_project(name)
        if project is None:
            return f"Project '{name}' not found"

        # 1. Revoke all member role assignments.
        # Use role_assignments(scope_project_id=...) to list EVERY assignment on
        # the project. role_assignments_filter(project=...) is the *effective*
        # filter and raises "Either group or user should be specified" without a
        # user/group — mirror list_resource_users() which already does this.
        try:
            assignments = list(
                self._conn.identity.role_assignments(scope_project_id=project.id)
            )
            for assignment in assignments:
                user_id = getattr(assignment, "user", {})
                if isinstance(user_id, dict):
                    user_id = user_id.get("id")
                role_id = getattr(assignment, "role", {})
                if isinstance(role_id, dict):
                    role_id = role_id.get("id")
                if user_id and role_id:
                    try:
                        self._conn.identity.unassign_project_role_from_user(
                            project.id, user_id, role_id
                        )
                    except Exception:
                        pass
        except Exception as exc:
            logger.warning(
                "keystone.project.decommission_revoke_failed",
                resource_backend_id=name,
                error=str(exc),
            )

        # 2. Stop all VMs in the project
        try:
            for server in self._conn.compute.servers(project_id=project.id):
                if server.status == "ACTIVE":
                    self._conn.compute.stop_server(server.id)
        except Exception as exc:
            logger.warning(
                "nova.servers.stop_failed",
                resource_backend_id=name,
                error=str(exc),
            )

        # 3. Detach all volumes
        try:
            for volume in self._conn.block_storage.volumes(project_id=project.id):
                for attachment in volume.attachments or []:
                    try:
                        self._conn.compute.delete_volume_attachment(
                            attachment["id"], attachment["server_id"]
                        )
                    except Exception:
                        pass
        except Exception as exc:
            logger.warning(
                "cinder.volumes.detach_failed",
                resource_backend_id=name,
                error=str(exc),
            )

        # 4. Disable the project
        self._conn.identity.update_project(project.id, enabled=False)

        # 5. Tag with "deleted_on_waldur"
        self._tag_project(project.id, "deleted_on_waldur")

        logger.info("keystone.project.decommissioned", resource_backend_id=name)
        return f"Project '{name}' decommissioned (disabled + tagged)"

    # ------------------------------------------------------------------
    # BaseClient abstract methods (all 13)
    # ------------------------------------------------------------------

    @retry_on_exception(max_attempts=3)
    def list_resources(self) -> list[ClientResource]:
        """List all projects in our domain as ClientResource."""
        resources: list[ClientResource] = []
        for project in self._conn.identity.projects(domain_id=self._domain_id):
            resources.append(
                ClientResource(
                    name=project.name,
                    description=getattr(project, "description", "") or "",
                    organization=self.config.default_domain,
                )
            )
        return resources

    @retry_on_exception(max_attempts=3)
    def get_resource(self, resource_id: str) -> Optional[ClientResource]:
        """Get project by name."""

        project = self._find_project(resource_id)
        if project is None:
            return None
        return ClientResource(
            name=project.name,
            description=getattr(project, "description", "") or "",
            organization=self.config.default_domain,
        )

    @retry_on_exception(max_attempts=3)
    def create_resource(
        self,
        name: str,
        description: str,
        organization: str,
        parent_name: Optional[str] = None,
    ) -> str:
        """Create OpenStack project in our domain.

        Args:
            name: Project name (becomes resource_backend_id).
            description: Project description.
            organization: Ignored (domain is set by config).
            parent_name: Ignored (flat structure).

        Returns:
            Project name as backend ID.
        """
        safe_name = sanitize_for_openstack(name)
        try:
            self._conn.identity.create_project(
                name=safe_name,
                domain_id=self._domain_id,
                description=description or f"Waldur managed: {safe_name}",
                enabled=True,
            )
            logger.info("keystone.project.created", resource_backend_id=safe_name)
        except openstack.exceptions.ConflictException:
            logger.debug(
                "keystone.project.already_exists", resource_backend_id=safe_name
            )
        return safe_name

    @retry_on_exception(max_attempts=3)
    def delete_resource(self, name: str) -> str:
        """Delete (or decommission) a project by name.

        Behaviour depends on ``config.hard_delete``:
        - False (default): soft-delete via ``_decommission_project``
        - True: permanent deletion

        Args:
            name: Project name.

        Returns:
            Status message.
        """
        if not self.config.hard_delete:
            return self._decommission_project(name)

        project = self._find_project(name)
        if project is None:
            return f"Project '{name}' not found"

        self._conn.identity.delete_project(project.id)
        logger.info("keystone.project.deleted", resource_backend_id=name)
        return f"Project '{name}' deleted"

    @retry_on_exception(max_attempts=3)
    def set_resource_limits(
        self, resource_id: str, limits_dict: dict[str, int]
    ) -> Optional[str]:
        """Set quotas for a project, dispatching to the correct OpenStack service.

        Each key is routed via the hardcoded :data:`QUOTA_SERVICE` table. Keys
        mapped to ``"none"`` (Waldur-only) are silently skipped; keys absent
        from the table are logged as a warning and dropped.

        Args:
            resource_id: Project name.
            limits_dict: Flat dict of quota keys and values in backend-native units.

        Returns:
            None on success.
        """
        project = self._find_project(resource_id)
        if project is None:
            raise OpenStackClientError(
                f"Project '{resource_id}' not found for quota update"
            )

        nova_quotas = {k: v for k, v in limits_dict.items() if k in _NOVA_KEYS}
        cinder_quotas = {k: v for k, v in limits_dict.items() if k in _CINDER_KEYS}
        swift_quotas = {k: v for k, v in limits_dict.items() if k in _SWIFT_KEYS}

        unknown = set(limits_dict) - set(QUOTA_SERVICE)
        if unknown:
            logger.warning(
                "quota.keys.unmapped",
                keys=sorted(unknown),
                resource_backend_id=resource_id,
            )

        if nova_quotas:
            self._conn.compute.update_quota_set(project.id, **nova_quotas)
            logger.debug(
                "nova.quota.set", resource_backend_id=resource_id, quotas=nova_quotas
            )

        if cinder_quotas:
            self._conn.block_storage.update_quota_set(project.id, **cinder_quotas)
            logger.debug(
                "cinder.quota.set",
                resource_backend_id=resource_id,
                quotas=cinder_quotas,
            )

        for key, value in swift_quotas.items():
            try:
                self._conn.object_store.set_account_metadata(
                    account=project.id,
                    **{"x-account-meta-quota-bytes": str(value)},
                )
                logger.debug(
                    "swift.quota.set",
                    resource_backend_id=resource_id,
                    key=key,
                    bytes=value,
                )
            except Exception as exc:
                logger.warning(
                    "swift.quota.set_failed",
                    resource_backend_id=resource_id,
                    key=key,
                    error=str(exc),
                )

        return None

    @retry_on_exception(max_attempts=3)
    def get_resource_limits(self, resource_id: str) -> dict[str, int]:
        """Read quotas from Nova + Cinder + Swift for all table-mapped keys.

        Returns values in backend-native units (e.g. RAM in MB, Swift in
        bytes). The backend filters this down to the components actually
        configured for the offering before pushing to Waldur.

        Args:
            resource_id: Project name.

        Returns:
            Flat dict of quota key → value.
        """
        project = self._find_project(resource_id)
        if project is None:
            return {}

        merged: dict[str, int] = {}

        try:
            nova_qs = self._conn.compute.get_quota_set(project.id)
            for key in _NOVA_KEYS:
                val = getattr(nova_qs, key, None)
                if val is not None:
                    merged[key] = val
        except Exception as exc:
            logger.warning(
                "nova.quota.get_failed",
                resource_backend_id=resource_id,
                error=str(exc),
            )

        try:
            cinder_qs = self._conn.block_storage.get_quota_set(project.id)
            for key in _CINDER_KEYS:
                val = getattr(cinder_qs, key, None)
                if val is not None:
                    merged[key] = val
        except Exception as exc:
            logger.warning(
                "cinder.quota.get_failed",
                resource_backend_id=resource_id,
                error=str(exc),
            )

        try:
            meta = self._conn.object_store.get_account_metadata(account=project.id)
            quota_bytes = meta.get("x-account-meta-quota-bytes")
            if quota_bytes is not None:
                for key in _SWIFT_KEYS:
                    merged[key] = int(quota_bytes)
        except Exception as exc:
            logger.debug(
                "swift.quota.get_skipped",
                resource_backend_id=resource_id,
                error=str(exc),
            )

        return merged

    @retry_on_exception(max_attempts=3)
    def get_resource_usage(self, resource_id: str) -> dict[str, int]:
        """Read point-in-time quota usage (``in_use``) from Nova + Cinder.

        Uses ``get_quota_set(project, usage=True)``: openstacksdk fills the
        resource's ``.usage`` attribute with a ``{quota_key: in_use}`` dict from
        the ``/detail`` endpoint. Only keys known to :data:`QUOTA_SERVICE` are
        kept. Values are in backend-native units (RAM in MB); the backend layer
        converts to Waldur units.

        Args:
            resource_id: Project name.

        Returns:
            Flat dict ``{quota_key: in_use}``. Empty if the project is missing.
        """
        project = self._find_project(resource_id)
        if project is None:
            logger.warning(
                "get_resource_usage.find_project.failed",
                resource_backend_id=resource_id,
                error=str(exc),
            )
            return {}

        merged: dict[str, int] = {}

        try:
            nova_qs = self._conn.compute.get_quota_set(project.id, usage=True)
            for key, value in (nova_qs.usage or {}).items():
                if key in _NOVA_KEYS and value is not None:
                    merged[key] = value
        except Exception as exc:
            logger.warning(
                "nova.usage.get_failed",
                resource_backend_id=resource_id,
                error=str(exc),
            )

        try:
            cinder_qs = self._conn.block_storage.get_quota_set(project.id, usage=True)
            for key, value in (cinder_qs.usage or {}).items():
                if key in _CINDER_KEYS and value is not None:
                    merged[key] = value
        except Exception as exc:
            logger.warning(
                "cinder.usage.get_failed",
                resource_backend_id=resource_id,
                error=str(exc),
            )

        logger.debug(
            "openstack.usage.read", resource_backend_id=resource_id, usage=merged
        )
        return merged

    def get_resource_user_limits(self, resource_id: str) -> dict[str, dict[str, int]]:
        """Per-user quotas are not supported in OpenStack. Returns empty."""
        return {}

    def set_resource_user_limits(
        self, resource_id: str, username: str, limits_dict: dict[str, int]
    ) -> str:
        """Per-user quotas are not supported in OpenStack. No-op."""
        return ""

    @retry_on_exception(max_attempts=3)
    def get_association(self, user: str, resource_id: str) -> Optional[Association]:
        """Check if user has any role in the project."""
        project = self._find_project(resource_id)
        if project is None:
            return None

        user_obj = self._conn.identity.find_user(user, domain_id=self._domain_id)
        if user_obj is None:
            return None

        assignments = list(
            self._conn.identity.role_assignments_filter(
                user=user_obj.id, project=project.id
            )
        )
        if not assignments:
            return None

        return Association(account=resource_id, user=user, value=len(assignments))

    @retry_on_exception(max_attempts=3)
    def create_association(
        self, username: str, resource_id: str, default_account: Optional[str] = None
    ) -> str:
        """Assign default role to user in project.

        NEVER creates a project — raises if project not found.

        Args:
            username: OpenStack username.
            resource_id: Project name.
            default_account: Ignored (Slurm-specific).

        Returns:
            Success message.
        """
        project = self._find_project(resource_id)
        if project is None:
            raise OpenStackClientError(
                f"Project '{resource_id}' not found — cannot create association. "
                f"Projects must be created via create_resource, not here."
            )

        user = self._ensure_user(username)

        self._conn.identity.assign_project_role_to_user(
            project.id, user.id, self._role_id
        )
        logger.info(
            "keystone.role.assigned",
            user=username,
            resource_backend_id=resource_id,
            role=self.config.default_role,
        )
        return (
            f"Assigned '{self.config.default_role}' to '{username}' in '{resource_id}'"
        )

    @retry_on_exception(max_attempts=3)
    def delete_association(self, username: str, resource_id: str) -> str:
        """Revoke all roles from user in project."""
        project = self._find_project(resource_id)
        if project is None:
            return f"Project '{resource_id}' not found"

        user_obj = self._conn.identity.find_user(username, domain_id=self._domain_id)
        if user_obj is None:
            return f"User '{username}' not found"

        assignments = list(
            self._conn.identity.role_assignments_filter(
                user=user_obj.id, project=project.id
            )
        )
        logger.info(
            "assignments_fetched",
            username=username,
            project=resource_id,
            count=len(assignments),
        )
        for i, assignment in enumerate(assignments):
            assignment_payload = (
                assignment.to_dict()
                if hasattr(assignment, "to_dict")
                else vars(assignment)
                if hasattr(assignment, "__dict__")
                else str(assignment)
            )
            logger.info(
                "assignment_detail",
                index=i,
                username=username,
                project=resource_id,
                content=assignment_payload,
            )

        for assignment in assignments:
            assignment_payload = (
                assignment.to_dict()
                if hasattr(assignment, "to_dict")
                else vars(assignment)
                if hasattr(assignment, "__dict__")
                else {}
            )
            role_id = None
            if isinstance(assignment_payload, dict):
                role_candidate = assignment_payload.get("role", assignment_payload)
                if isinstance(role_candidate, dict):
                    role_id = role_candidate.get("id")
                elif isinstance(role_candidate, str):
                    role_id = role_candidate

            if not role_id:
                role_id = getattr(assignment, "role", None)
                if isinstance(role_id, dict):
                    role_id = role_id.get("id")

            if role_id:
                try:
                    self._conn.identity.unassign_project_role_from_user(
                        project.id, user_obj.id, role_id
                    )
                except Exception as exc:
                    logger.warning(
                        "keystone.role.revoke_failed",
                        user=username,
                        resource_backend_id=resource_id,
                        error=str(exc),
                    )
            else:
                logger.warning(
                    "keystone.role.revoke_skipped",
                    user=username,
                    resource_backend_id=resource_id,
                    assignment=assignment_payload,
                )

        # Verify by checking remaining assignments
        remaining_assignments = list(
            self._conn.identity.role_assignments_filter(
                user=user_obj.id, project=project.id
            )
        )
        if remaining_assignments:
            logger.error(
                "association_delete_failed",
                username=username,
                project=resource_id,
                remaining_count=len(remaining_assignments),
            )
            return f"Failed to revoke all roles from '{username}' in '{resource_id}' ({len(remaining_assignments)} remaining)"

        logger.info("association_deleted", username=username, project=resource_id)
        return f"Revoked all roles from '{username}' in '{resource_id}'"

    def get_usage_report(
        self, resource_ids: list[str], timezone: Optional[str] = None
    ) -> list:
        """Usage reporting — returns empty for now (see usage_collector.py)."""
        return []

    @retry_on_exception(max_attempts=3)
    def list_resource_users(self, resource_id: str) -> list[str]:
        """List usernames with role assignments in a project.

        Uses role_assignments(scope_project_id=...) to query all assignments
        on a project without requiring a specific user/group filter.
        Batches user ID resolution to avoid N+1 lookups.
        """
        project = self._find_project(resource_id)
        if project is None:
            logger.warning(
                "keystone.project.not_found",
                resource_backend_id=resource_id,
                action="list_users",
            )
            return []

        logger.debug(
            "keystone.users.project_resolved",
            resource_backend_id=resource_id,
            project_id=project.id,
        )

        assignments = list(
            self._conn.identity.role_assignments(scope_project_id=project.id)
        )

        logger.debug(
            "keystone.users.assignments_fetched",
            resource_backend_id=resource_id,
            count=len(assignments),
        )
        for idx, assignment in enumerate(assignments):
            for attr in ("id", "user", "group", "role", "scope"):
                val = getattr(assignment, attr, None)
                if val is not None:
                    logger.debug(
                        "keystone.users.assignment_detail",
                        resource_backend_id=resource_id,
                        index=idx,
                        attr=attr,
                        value=str(val),
                    )

        # Collect unique user IDs (skip group-only assignments)
        user_ids: set[str] = set()
        for assignment in assignments:
            uid = getattr(assignment, "user", None)
            if isinstance(uid, dict):
                uid = uid.get("id")
            if uid:
                user_ids.add(uid)

        # Batch resolve
        usernames: list[str] = []
        for uid in user_ids:
            try:
                user_obj = self._conn.identity.get_user(uid)
                if user_obj and user_obj.name:
                    usernames.append(user_obj.name)
                    logger.debug(
                        "keystone.user.resolved", user=user_obj.name, user_id=uid
                    )
            except Exception as exc:
                logger.debug(
                    "keystone.user.resolve_failed", user_id=uid, error=str(exc)
                )

        logger.info(
            "keystone.users.listed",
            resource_backend_id=resource_id,
            count=len(usernames),
        )
        return usernames

    # ------------------------------------------------------------------
    # Extra helpers (not in BaseClient ABC)
    # ------------------------------------------------------------------

    @retry_on_exception(max_attempts=3)
    def list_resource_users_by_domain(self) -> list:
        """List all users in the managed domain.

        Returns:
            List of user resources from openstacksdk.
        """
        return list(self._conn.identity.users(domain_id=self._domain_id))

    @retry_on_exception(max_attempts=3)
    def find_user_by_name(self, name: str) -> Optional[Any]:
        """Find a Keystone user by ``name`` in the managed domain.

        Used by :class:`OpenStackUsernameManagementBackend.get_username`
        to cheaply check whether a user with the candidate name already
        exists (O(1) lookup rather than listing the whole domain).

        Args:
            name: Candidate Keystone user name.

        Returns:
            The user resource, or ``None`` if not found.
        """
        return self._conn.identity.find_user(name, domain_id=self._domain_id)

    @retry_on_exception(max_attempts=3)
    def get_cloudkitty_summary(
        self,
        project_id: str,
        begin: str,
        end: str,
        groupby: tuple[str, ...] = ("type",),
        api_version: str = "v2",
    ) -> list[dict[str, Any]]:
        """Query CloudKitty (the 'rating' service) ``/summary`` for one project.

        Uses the authenticated openstacksdk session via the generic ``rating``
        proxy, so no extra client or dependency is needed. CloudKitty is asked
        for the per-project usage over ``[begin, end)`` grouped by resource
        ``type`` (e.g. ``instance``, ``cpu``, ``memory``).

        Args:
            project_id: OpenStack project (tenant) UUID.
            begin: Period start, ISO 8601 (e.g. ``2026-06-01T00:00:00``).
            end: Period end, ISO 8601.
            groupby: CloudKitty groupby attributes (defaults to ``("type",)``).
            api_version: CloudKitty API version path segment (``"v2"``).

        Returns:
            List of row dicts; each row has the groupby fields (e.g. ``type``)
            and a numeric ``qty``. Empty list if CloudKitty returns nothing.
        """
        params: list[tuple[str, str]] = [
            ("filters", f"project_id:{project_id}"),
            ("begin", begin),
            ("end", end),
            ("response_format", "object"),
        ]
        params.extend(("groupby", attr) for attr in groupby)

        response = self._conn.rating.get(f"/{api_version}/summary", params=params)
        payload = response.json() or {}
        rows = payload.get("results", []) if isinstance(payload, dict) else []
        logger.debug(
            "cloudkitty.summary.fetched",
            project_id=project_id,
            begin=begin,
            end=end,
            rows=len(rows),
        )
        return rows

    @retry_on_exception(max_attempts=3)
    def get_flavor(self, flavor_ref: str) -> Optional[Any]:
        """Resolve a Nova flavor by id or name.

        Used by usage reporting to expand a CloudKitty flavor reference into its
        compute specs (``vcpus``, ``ram`` in MB).

        Args:
            flavor_ref: Flavor id or name.

        Returns:
            The Nova flavor resource, or ``None`` if it no longer exists.
        """
        return self._conn.compute.find_flavor(flavor_ref, ignore_missing=True)

    # ------------------------------------------------------------------
    # Concrete BaseClient method — not applicable to OpenStack
    # ------------------------------------------------------------------

    def create_linux_user_homedir(self, username: str, uupdatemask: str = "") -> str:
        """Not applicable to OpenStack."""
        raise NotImplementedError(
            "create_linux_user_homedir is not applicable to OpenStack"
        )
