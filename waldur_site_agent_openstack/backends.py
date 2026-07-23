"""
OpenStack Backend for waldur-site-agent.

Implements BaseBackend using openstacksdk via OpenStackClient.
Two-layer architecture: OpenStackBackend -> OpenStackClient -> openstack.connect().
"""

from typing import Any, Optional, Union

import structlog
from waldur_api_client.models.offering_user import OfferingUser
from waldur_api_client.models.resource import Resource as WaldurResource
from waldur_site_agent.backend.backends import (
    AbstractUsernameManagementBackend,
    BaseBackend,
)
from waldur_site_agent.backend.exceptions import BackendError

from waldur_site_agent_openstack.config import OpenStackConfig
from waldur_site_agent_openstack.instant_usage_collector import InstantUsageCollector
from waldur_site_agent_openstack.openstack_client import QUOTA_SERVICE, OpenStackClient
from waldur_site_agent_openstack.usage_collector import UsageCollector
from waldur_site_agent_openstack.utils import (
    sanitize_username_for_keystone,
)

logger = structlog.get_logger()


class OpenStackBackend(BaseBackend):
    """OpenStack backend for waldur-site-agent.

    Handles:
    - Project creation/deletion (order_processing_backend)
    - User synchronization (membership_sync_backend)
    - Quota management (Nova + Cinder + Swift)
    - Health checks and diagnostics

    Architecture:
        waldur-site-agent -> OpenStackBackend -> OpenStackClient -> openstacksdk
    """

    def __init__(
        self,
        backend_settings: dict[str, Any],
        backend_components: dict[str, dict],
    ) -> None:
        """Initialize OpenStack backend.

        Args:
            backend_settings: Configuration dict from waldur-site-agent config.
            backend_components: Resource components definition (quota keys, unit_factors).

        Raises:
            BackendError: If initialization fails.
        """
        super().__init__(backend_settings, backend_components)

        try:
            self.config = OpenStackConfig.from_backend_settings(backend_settings)
            self.config.validate()
            self.client = OpenStackClient(self.config)
            self.backend_type = "openstack"
            self._validate_component_mapping()

            # Usage reporting — built only when enabled. config.usage_source picks
            # the source: "nova_cinder" (default, instant in_use from Nova+Cinder)
            # or "cloudkitty" (time-integrated, parked). Both expose collect().
            self.usage_collector: Optional[
                Union[InstantUsageCollector, UsageCollector]
            ] = None
            if self.config.reporting_enabled:
                if self.config.usage_source == "cloudkitty":
                    self.usage_collector = UsageCollector(
                        self.client,
                        backend_components,
                        flavor_groupby=self.config.cloudkitty_flavor_groupby,
                        memory_divisor=self.config.cloudkitty_memory_divisor,
                        api_version=self.config.cloudkitty_api_version,
                    )
                else:
                    self.usage_collector = InstantUsageCollector(
                        self.client, backend_components
                    )

            logger.info(
                "plugin.backend.initialized",
                auth_url=self.config.auth_url,
                default_domain=self.config.default_domain,
            )
            logger.debug(
                "plugin.backend.config_loaded",
                config=self.config.sanitize_for_logging(),
            )

        except Exception as e:
            raise BackendError(f"Failed to initialize OpenStack backend: {e}") from e

    def _validate_component_mapping(self) -> None:
        """Warn about configured components that have no OpenStack quota mapping.

        Every component in ``backend_components`` must be a key in
        :data:`QUOTA_SERVICE`, otherwise its limit (whether set by a user in
        the Waldur UI or fixed by the operator in config) cannot be pushed to
        the tenant. Components mapped to ``"none"`` are Waldur-only by design.
        """
        for component in self.backend_components or {}:
            service = QUOTA_SERVICE.get(component)
            if service is None:
                logger.warning(
                    "plugin.component.unmapped",
                    component=component,
                    hint=(
                        "component key is not in QUOTA_SERVICE; its limit will "
                        "NOT be enforced on OpenStack — fix the config key or "
                        "add it to the table"
                    ),
                )
            elif service == "none":
                logger.debug("plugin.component.waldur_only", component=component)
            else:
                logger.debug(
                    "plugin.component.mapped", component=component, service=service
                )

    # ------------------------------------------------------------------
    # Abstract methods (required by BaseBackend)
    # ------------------------------------------------------------------

    def ping(self, raise_exception: bool = False) -> bool:
        """Check if OpenStack is accessible.

        Args:
            raise_exception: If True, raise exception on failure instead of
                returning False.

        Returns:
            True if backend is accessible.
        """
        try:
            self.client._conn.authorize()
            logger.debug("keystone.ping.ok")
            return True
        except Exception as err:
            logger.error("keystone.ping.failed", error=str(err))
            if raise_exception:
                raise BackendError(f"Cannot connect to OpenStack: {err}") from err
            return False

    def diagnostics(self) -> bool:
        """Run diagnostics on the OpenStack backend.

        Returns:
            True if all checks pass.
        """
        checks_passed = True
        log = logger.bind(action="diagnostics")

        # Check 1: connectivity
        try:
            self.client._conn.authorize()
            log.info("keystone.auth.checked", result="ok")
        except Exception as e:
            log.error("keystone.auth.checked", result="failed", error=str(e))
            checks_passed = False

        # Check 2: domain resolution (already resolved at init, but verify)
        try:
            domain = self.client._conn.identity.find_domain(self.config.default_domain)
            if domain:
                log.info(
                    "keystone.domain.checked",
                    result="ok",
                    domain=self.config.default_domain,
                )
            else:
                log.warning(
                    "keystone.domain.checked",
                    result="not_found",
                    domain=self.config.default_domain,
                )
                checks_passed = False
        except Exception as e:
            log.error("keystone.domain.checked", result="failed", error=str(e))
            checks_passed = False

        # Check 3: default role
        try:
            role = self.client._conn.identity.find_role(self.config.default_role)
            if role:
                log.info(
                    "keystone.role.checked", result="ok", role=self.config.default_role
                )
            else:
                log.warning(
                    "keystone.role.checked",
                    result="not_found",
                    role=self.config.default_role,
                )
                checks_passed = False
        except Exception as e:
            log.error("keystone.role.checked", result="failed", error=str(e))

        if checks_passed:
            log.info("plugin.diagnostic.completed", result="all_passed")
        else:
            log.warning("plugin.diagnostic.completed", result="some_failed")

        return checks_passed

    def list_components(self) -> list[str]:
        """List available resource components from backend_components config.

        Returns:
            List of component names (e.g. ["cores", "ram", "storage_hot"]).
        """
        return list(self.backend_components.keys()) if self.backend_components else []

    def _get_usage_report(self, resource_backend_ids: list[str]) -> dict:
        """Get usage report for resources from CloudKitty.

        Returns ``{}`` when reporting is disabled (``reporting_enabled: false``)
        or if the CloudKitty query fails, so a reporting outage never blocks the
        rest of the sync.

        Args:
            resource_backend_ids: List of project names (resource backend IDs).

        Returns:
            ``{backend_id: {"TOTAL_ACCOUNT_USAGE": {component: qty}}}`` or ``{}``.
        """
        if self.usage_collector is None:
            return {}
        try:
            return self.usage_collector.collect(resource_backend_ids)
        except Exception as exc:
            logger.error("plugin.usage.report_failed", error=str(exc))
            return {}

    def _collect_resource_limits(
        self, waldur_resource: WaldurResource
    ) -> tuple[dict[str, int], dict[str, int]]:
        """Translate Waldur limits via backend_components unit_factor.

        Args:
            waldur_resource: Waldur resource with limits.

        Returns:
            Tuple of (backend_limits, waldur_limits).
        """
        backend_limits: dict[str, int] = {}
        waldur_limits: dict[str, int] = {}
        resource_limits = (
            waldur_resource.limits.to_dict() if waldur_resource.limits else {}
        )

        for component, data in self.backend_components.items():
            unit_factor = data.get("unit_factor", 1)
            if data.get("accounting_type") == "limit" and component in resource_limits:
                # LIMIT components: value chosen by the user in the Waldur order.
                # Reported to BOTH OpenStack (enforce) and Waldur (resource.limits).
                backend_limits[component] = int(
                    resource_limits[component] * unit_factor
                )
                waldur_limits[component] = resource_limits[component]
            elif (
                data.get("accounting_type") == "usage" and data.get("limit") is not None
            ):
                # USAGE components: an operator-fixed ceiling. Pushed to OpenStack
                # ONLY — deliberately NOT added to waldur_limits.
                #
                # Waldur's offering.get_limit_components() excludes non-LIMIT
                # components, so a usage key landing in resource.limits makes
                # format_limits_list() raise KeyError -> HTTP 500 on
                # set_state_done, leaving the order "erred" (see quotas.md,
                # 2026-06-23 incident). Usage-based BILLING is unused for now;
                # this branch only sets OpenStack-side guards such as the global
                # Cinder ceilings gigabytes/volumes/snapshots = -1.
                backend_limits[component] = int(data["limit"] * unit_factor)

        return backend_limits, waldur_limits

    def get_resource_limits(self, resource_backend_id: str) -> dict[str, int]:
        """Get resource limits converted from backend-native to Waldur units.

        The client returns values in OpenStack-native units (e.g. RAM in MB).
        The agent's ``sync_waldur_resource_limits`` pushes this dict directly
        to Waldur, so values must be in Waldur units (e.g. RAM in GB).

        Args:
            resource_backend_id: Project name.

        Returns:
            Limits dict in Waldur units.
        """
        raw_limits = self.client.get_resource_limits(resource_backend_id)
        converted: dict[str, int] = {}
        for key, value in raw_limits.items():
            # Only sync back components this offering actually defines...
            component = self.backend_components.get(key)
            if component is None:
                continue
            # ...and only LIMIT-type ones. Usage components (operator ceilings)
            # must never enter Waldur's resource.limits, or format_limits_list()
            # raises KeyError -> 500 on set_state_done (quotas.md, 2026-06-23).
            if component.get("accounting_type") != "limit":
                continue
            unit_factor = component.get("unit_factor", 1)
            converted[key] = int(value / unit_factor) if unit_factor else value
        return converted

    def downscale_resource(self, resource_backend_id: str) -> bool:
        """Downscale resource by disabling the project.

        Args:
            resource_backend_id: Project name.

        Returns:
            True if successful.
        """
        return self.client.update_project_enabled(resource_backend_id, False)

    def pause_resource(self, resource_backend_id: str) -> bool:
        """Pause resource (same as downscale for OpenStack).

        Args:
            resource_backend_id: Project name.

        Returns:
            True if successful.
        """
        return self.downscale_resource(resource_backend_id)

    def restore_resource(self, resource_backend_id: str) -> bool:
        """Restore resource by enabling the project.

        Args:
            resource_backend_id: Project name.

        Returns:
            True if successful.
        """
        return self.client.update_project_enabled(resource_backend_id, True)

    def get_resource_metadata(self, resource_backend_id: str) -> dict:
        """Get metadata for a project.

        Args:
            resource_backend_id: Project name.

        Returns:
            Dict with project_id, name, enabled, domain. Empty dict if not found.
        """
        project = self.client._find_project(resource_backend_id)
        if project is None:
            return {}
        return {
            "project_id": project.id,
            "name": project.name,
            "enabled": project.is_enabled,
            "domain": project.domain_id,
        }

    def _pre_create_resource(
        self, waldur_resource: WaldurResource, user_context: Optional[dict] = None
    ) -> None:
        """No-op — OpenStack has flat structure, no pre-creation needed."""
        pass

    def post_create_resource(
        self,
        resource: Any,
        waldur_resource: WaldurResource,
        user_context: Optional[dict] = None,
    ) -> None:
        """Give the freshly-created tenant a human-readable description.

        The base create flow sets the OpenStack description to the resource
        *name* only and drops ``waldur_resource.description``. This hook runs
        right after creation and receives ``waldur_resource`` directly, so we
        update the description to ``"<name> — <Waldur description>"`` (falling
        back to just the name). The tenant NAME is left untouched (it stays the
        backend_id/slug used for all lookups).
        """
        raw = waldur_resource.description
        description_text = raw.strip() if isinstance(raw, str) else ""
        name = waldur_resource.name or ""
        description = f"{name} — {description_text}" if description_text else name
        if description:
            self.client.set_project_description(resource.backend_id, description)

    # ------------------------------------------------------------------
    # Overrides (concrete base methods with OpenStack-specific behavior)
    # ------------------------------------------------------------------

    def create_user_homedirs(self, usernames: set[str], umask: str = "0700") -> None:
        """Not applicable to OpenStack — no-op."""
        logger.debug("plugin.user_homedirs.skipped", count=len(usernames))

    def delete_resource(self, waldur_resource: WaldurResource, **kwargs: str) -> None:
        """Soft-delete: decommission the project instead of destroying it.

        Behaviour controlled by ``config.hard_delete``:
        - False (default): disable project, revoke roles, stop VMs, tag
        - True: permanent deletion via base class flow

        Args:
            waldur_resource: Waldur resource object (WaldurResource).
            **kwargs: Additional parameters.
        """
        resource_backend_id = waldur_resource.backend_id
        waldur_resource_uuid = (
            str(waldur_resource.uuid) if waldur_resource.uuid else None
        )
        if not resource_backend_id or not resource_backend_id.strip():
            logger.warning(
                "plugin.resource.delete_skipped",
                reason="no_backend_id",
                waldur_resource_uuid=waldur_resource_uuid,
            )
            return

        if self.config.hard_delete:
            # Delegate to base class which calls client.delete_resource
            super().delete_resource(waldur_resource, **kwargs)
        else:
            # Soft-delete: decommission
            result = self.client._decommission_project(resource_backend_id)
            logger.info(
                "plugin.resource.decommissioned",
                resource_backend_id=resource_backend_id,
                waldur_resource_uuid=waldur_resource_uuid,
                result=result,
            )

    # ------------------------------------------------------------------
    # Everything else is INHERITED from BaseBackend:
    #   create_resource, create_resource_with_id, _create_backend_resource,
    #   _get_resource_backend_id, add_users_to_resource, add_user,
    #   remove_users_from_resource, remove_user, set_resource_limits,
    #   get_resource_limits, list_resources, pull_resource, pull_resources
    # ------------------------------------------------------------------


class OpenStackUsernameManagementBackend(AbstractUsernameManagementBackend):
    """OpenStack Keystone username management backend.

    Handles username generation and lookup for OpenStack Keystone.
    """

    def __init__(
        self,
        backend_settings: dict[str, Any] | None = None,
        offering: Optional[Any] = None,
    ) -> None:
        """Initialize username management backend.

        Args:
            backend_settings: Optional configuration dictionary.
            offering: The offering configuration this backend is associated with.
        """
        super().__init__(backend_settings, offering)
        self.backend_settings = backend_settings or {}

        try:
            if self.backend_settings:
                self.config = OpenStackConfig.from_backend_settings(
                    self.backend_settings
                )
                self.client: Optional[OpenStackClient] = OpenStackClient(self.config)
            else:
                self.config = None
                self.client = None
            logger.info("plugin.username_mgmt.initialized")
        except Exception as e:
            logger.warning("plugin.username_mgmt.init_failed", error=str(e))
            self.config = None
            self.client = None

    def _log_offering_user_payload(
        self, offering_user: OfferingUser, action: str
    ) -> None:
        """Dump all non-UNSET fields of the OfferingUser Waldur sent us.

        Runs before any sanitization / branching so we can see exactly
        which fields Mastermind populated (and which are blank) when
        something in the identity-sync flow goes wrong.
        """
        try:
            payload = offering_user.to_dict()
        except Exception as e:  # pragma: no cover - defensive
            payload = {"_to_dict_failed": str(e)}
        logger.info(
            "keystone.username.offering_user_payload",
            action=action,
            user_uuid=str(getattr(offering_user, "uuid", "")),
            state=str(getattr(offering_user, "state", "")),
            offering_user=payload,
        )

    def generate_username(self, offering_user: OfferingUser) -> str:
        """Generate a Keystone user name from the user's email address.

        The full email is used so that a federated login (eduGAIN via Keycloak,
        mapped into the managed Keystone domain) resolves to the same user
        the plugin pre-creates. See :func:`sanitize_username_for_keystone`.

        Args:
            offering_user: The offering user object from Waldur.

        Returns:
            Generated Keystone user name.

        Raises:
            ValueError: If the email is missing or produces an empty name.
        """
        self._log_offering_user_payload(offering_user, action="generate")
        if not offering_user.user_email:
            raise ValueError(f"No email address provided for user {offering_user.uuid}")

        username = sanitize_username_for_keystone(offering_user.user_email)

        logger.info(
            "keystone.username.generated",
            user=username,
            user_uuid=str(offering_user.uuid),
        )
        return username

    def get_username(self, offering_user: OfferingUser) -> Optional[str]:
        """Return the Keystone user name if a user with ``name == <email>`` already exists.

        Args:
            offering_user: The offering user object from Waldur.

        Returns:
            The existing Keystone user name, or ``None`` if no such user exists
            or the client / email is unavailable.
        """
        self._log_offering_user_payload(offering_user, action="lookup")
        if not self.client or not offering_user.user_email:
            return None

        try:
            candidate = sanitize_username_for_keystone(offering_user.user_email)
        except ValueError as e:
            logger.warning(
                "keystone.username.candidate_invalid",
                user_email=offering_user.user_email,
                error=str(e),
            )
            return None

        try:
            user = self.client.find_user_by_name(candidate)
            if user is None:
                return None
            logger.info(
                "keystone.username.found",
                user=candidate,
                user_uuid=str(offering_user.uuid),
            )
            return candidate
        except Exception as e:
            logger.error(
                "keystone.username.lookup_failed",
                user_email=offering_user.user_email,
                candidate=candidate,
                error=str(e),
            )
            return None
