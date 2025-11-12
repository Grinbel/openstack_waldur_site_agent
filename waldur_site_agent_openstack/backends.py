"""
OpenStack Backend for waldur-site-agent.

This module implements the BaseBackend interface for OpenStack Keystone,
providing real-time synchronization of users and projects between
Waldur and OpenStack.
"""

import logging
from typing import Dict, Any, Optional, Set

from waldur_site_agent.backend.backends import BaseBackend
from waldur_site_agent.backend.exceptions import BackendError

from waldur_site_agent_openstack.config import OpenStackConfig
from waldur_site_agent_openstack.keystone_client import KeystoneClient, KeystoneClientError
from waldur_site_agent_openstack.utils import (
    sanitize_for_openstack,
    validate_backend_id,
)

logger = logging.getLogger(__name__)


class OpenStackBackend(BaseBackend):
    """
    OpenStack Keystone backend for waldur-site-agent.

    This backend handles:
    - User synchronization (membership_sync_backend)
    - Project creation/deletion (order_processing_backend)
    - Health checks and diagnostics

    Architecture:
        waldur-site-agent → OpenStackBackend → KeystoneClient → OpenStack Keystone API
    """

    def __init__(self, backend_settings: Dict[str, Any], backend_components: Dict[str, Dict]):
        """
        Initialize OpenStack backend.

        Args:
            backend_settings: Configuration dict from waldur-site-agent config
            backend_components: Resource components definition

        Raises:
            BackendError: If initialization fails
        """
        super().__init__(backend_settings, backend_components)

        try:
            # Parse and validate configuration
            self.config = OpenStackConfig.from_backend_settings(backend_settings)
            self.config.validate()

            # Initialize Keystone client
            self.client = KeystoneClient(self.config)

            # Set backend type
            self.backend_type = "openstack"

            logger.info(
                f"OpenStackBackend initialized successfully "
                f"(auth_url={self.config.auth_url}, domain={self.config.domain_name})"
            )
            logger.debug(f"Configuration: {self.config.sanitize_for_logging()}")

        except Exception as e:
            error_msg = f"Failed to initialize OpenStack backend: {e}"
            logger.error(error_msg, exc_info=True)
            raise BackendError(error_msg) from e

    # ========================================================================
    # HEALTH CHECKS
    # ========================================================================

    def ping(self, raise_exception: bool = False) -> bool:
        """
        Check if OpenStack Keystone is accessible.

        Args:
            raise_exception: If True, raise exception on failure

        Returns:
            True if backend is accessible, False otherwise
        """
        try:
            # Try to get authentication token
            token = self.client.get_token()
            if token:
                logger.debug("✓ Keystone ping successful, token obtained youpi")
                return True
            return False
        except Exception as err:
            logger.error(f"Keystone ping failed: {err} Ooups!")
            if raise_exception:
                raise BackendError(f"Cannot connect to Keystone: {err}") from err
            return False

    def diagnostics(self) -> bool:
        """
        Run comprehensive diagnostics on OpenStack backend.

        Returns:
            True if all checks pass, False otherwise
        """
        logger.info("=" * 60)
        logger.info("OpenStack Backend Diagnostics")
        logger.info("=" * 60)

        all_checks_passed = True

        # Check 1: Keystone connectivity
        logger.info("Check 1: Keystone connectivity")
        try:
            if self.ping(raise_exception=True):
                logger.info("  ✓ Keystone is reachable and authentication works")
            else:
                logger.error("  ✗ Keystone ping failed")
                all_checks_passed = False
        except Exception as e:
            logger.error(f"  ✗ Keystone connectivity failed: {e}")
            all_checks_passed = False

        # Check 2: Domain access
        logger.info(f"Check 2: Domain '{self.config.domain_name}' access")
        try:
            domain = self.client.get_domain(self.config.domain_name)
            if domain:
                logger.info(f"  ✓ Domain '{self.config.domain_name}' accessible")
            else:
                logger.warning(f"  ⚠ Domain '{self.config.domain_name}' not found (will be created)")
        except Exception as e:
            logger.error(f"  ✗ Domain access failed: {e}")
            all_checks_passed = False

        # Check 3: Default role exists
        logger.info(f"Check 3: Default role '{self.config.default_role}' availability")
        try:
            role = self.client.get_role(self.config.default_role)
            if role:
                logger.info(f"  ✓ Role '{self.config.default_role}' exists")
            else:
                logger.warning(f"  ⚠ Role '{self.config.default_role}' not found (will be created)")
        except Exception as e:
            logger.error(f"  ✗ Role check failed: {e}")

        # Check 4: Configuration validation
        logger.info("Check 4: Configuration validation")
        try:
            self.config.validate()
            logger.info("  ✓ Configuration is valid")
        except Exception as e:
            logger.error(f"  ✗ Configuration validation failed: {e}")
            all_checks_passed = False

        # Summary
        logger.info("=" * 60)
        if all_checks_passed:
            logger.info("✓ All diagnostic checks passed")
        else:
            logger.warning("⚠ Some diagnostic checks failed")
        logger.info("=" * 60)

        return all_checks_passed

    def list_components(self) -> list[str]:
        """
        List available resource components.

        We don't track usage components.
        If integrating with Nova/Cinder, this would return ["vcpu", "ram", "storage"].

        Returns:
            List of component names
        """
        # Keystone doesn't track resource usage
        # Return empty list or components from backend_components config
        components = list(self.backend_components.keys()) if self.backend_components else []
        logger.debug(f"Available components: {components}")
        return components

    # ==================================================`======================
    # ORDER PROCESSING (Resource lifecycle)
    # ========================================================================

    def _pre_create_resource(self, waldur_resource, user_context: Optional[Dict] = None) -> None:
        """
        Pre-creation hook: Create OpenStack project before Waldur tracks it.

        This is called by waldur-site-agent when a resource order is placed.

        Args:
            waldur_resource: Waldur resource object
            user_context: Optional user context

        Raises:
            BackendError: If project creation fails
        """
        try:
            project_backend_id = self._get_resource_backend_id(waldur_resource)
            validate_backend_id(project_backend_id, "project")

            # Sanitize project name for OpenStack
            project_name = sanitize_for_openstack(project_backend_id)

            logger.info(f"Creating OpenStack project: {project_name}")

            # Check if project already exists
            existing_project = self.client.get_project(project_name)
            if existing_project:
                logger.info(f"Project {project_name} already exists, skipping creation")
                return

            # Create project
            project = self.client.create_project(
                project_name=project_name,
                description=f"Waldur managed project for {waldur_resource.name}",
            )

            logger.info(f"✓ Created OpenStack project: {project_name} (id={project.id})")

        except Exception as e:
            error_msg = f"Failed to create OpenStack project: {e}"
            logger.error(error_msg, exc_info=True)
            raise BackendError(error_msg) from e

    def _collect_resource_limits(self, waldur_resource) -> tuple[dict, dict]:
        """
        Collect resource limits.

        Keystone doesn't manage quotas directly (Nova/Cinder do).
        Return empty dicts for now.

        Args:
            waldur_resource: Waldur resource object

        Returns:
            Tuple of (backend_limits, waldur_limits)
        """
        return {}, {}

    def delete_resource(self, resource_backend_id: str) -> bool:
        """
        Delete OpenStack project.

        Args:
            resource_backend_id: Project identifier

        Returns:
            True if deletion successful
        """
        try:
            validate_backend_id(resource_backend_id, "project")
            project_name = sanitize_for_openstack(resource_backend_id)

            logger.info(f"Deleting OpenStack project: {project_name}")

            success = self.client.delete_project(project_name)
            if success:
                logger.info(f"✓ Deleted OpenStack project: {project_name}")
            else:
                logger.warning(f"Project {project_name} not found or already deleted")

            return success

        except Exception as e:
            logger.error(f"Error deleting project: {e}", exc_info=True)
            return False

    # ========================================================================
    # MEMBERSHIP SYNC (User synchronization)
    # ========================================================================

    def add_users_to_resource(
        self, resource_backend_id: str, user_ids: Set[str], **kwargs: Dict
    ) -> Set[str]:
        """
        Add users to OpenStack project.

        This is the MAIN method for real-time user synchronization.
        Called when waldur-site-agent receives an "offering_user_added" event.

        Args:
            resource_backend_id: Project identifier
            user_ids: Set of user identifiers (usernames)
            **kwargs: Additional parameters (email, role, etc.)

        Returns:
            Set of successfully added user IDs
        """
        try:
            validate_backend_id(resource_backend_id, "project")
            project_name = sanitize_for_openstack(resource_backend_id)

            logger.info(f"Adding {len(user_ids)} user(s) to project: {project_name}")

            # Get or create project
            project = self.client.get_project(project_name)
            if not project:
                logger.warning(f"Project {project_name} not found, creating it")
                project = self.client.create_project(project_name)

            added_users = set()

            for user_id in user_ids:
                try:
                    # Extract user details
                    username = user_id
                    email = kwargs.get("email") # j'aime pas ca c'est nawak 
                    role = kwargs.get("role", self.config.default_role) # Bug potentiel à voir coté waldur

                    logger.info(f"  → Adding user '{username}' with role '{role}'")

                    # Create or get user
                    user = self.client.ensure_user(username=username, email=email)

                    # Assign role to user in project
                    success = self.client.assign_role(
                        user=user, project=project, role_name=role
                    )

                    if success:
                        added_users.add(user_id)
                        logger.info(f"  ✓ User '{username}' added to project '{project_name}'")
                    else:
                        logger.error(f"  ✗ Failed to assign role to user '{username}'")

                except Exception as e:
                    logger.error(f"  ✗ Failed to add user '{user_id}': {e}", exc_info=True)

            logger.info(f"✓ Added {len(added_users)}/{len(user_ids)} users to {project_name}")
            return added_users

        except Exception as e:
            error_msg = f"Error adding users to project: {e}"
            logger.error(error_msg, exc_info=True)
            raise BackendError(error_msg) from e

    def remove_users_from_resource(
        self, resource_backend_id: str, user_ids: Set[str], **kwargs: Dict
    ) -> Set[str]:
        """
        Remove users from OpenStack project.

        Called when waldur-site-agent receives an "offering_user_removed" event.

        Args:
            resource_backend_id: Project identifier
            user_ids: Set of user identifiers (usernames)
            **kwargs: Additional parameters

        Returns:
            Set of successfully removed user IDs
        """
        try:
            validate_backend_id(resource_backend_id, "project")
            project_name = sanitize_for_openstack(resource_backend_id)

            logger.info(f"Removing {len(user_ids)} user(s) from project: {project_name}")

            # Get project
            project = self.client.get_project(project_name)
            if not project:
                logger.warning(f"Project {project_name} not found, nothing to remove")
                return set()

            removed_users = set()

            for user_id in user_ids:
                try:
                    username = user_id

                    logger.info(f"  → Removing user '{username}'")

                    # Get user
                    user = self.client.get_user(username)
                    if not user:
                        logger.warning(f"  ⚠ User '{username}' not found in Keystone")
                        removed_users.add(user_id)  # Consider as removed
                        continue

                    # Revoke all roles from project
                    success = self.client.revoke_all_project_roles(user=user, project=project)

                    if success:
                        removed_users.add(user_id)
                        logger.info(f"  ✓ User '{username}' removed from project '{project_name}'")
                    else:
                        logger.error(f"  ✗ Failed to remove user '{username}'")

                except Exception as e:
                    logger.error(f"  ✗ Failed to remove user '{user_id}': {e}", exc_info=True)

            logger.info(
                f"✓ Removed {len(removed_users)}/{len(user_ids)} users from {project_name}"
            )
            return removed_users

        except Exception as e:
            error_msg = f"Error removing users from project: {e}"
            logger.error(error_msg, exc_info=True)
            raise BackendError(error_msg) from e

    # ========================================================================
    # RESOURCE STATE MANAGEMENT
    # ========================================================================

    def downscale_resource(self, resource_backend_id: str) -> bool:
        """
        Downscale resource (disable project).

        Args:
            resource_backend_id: Project identifier

        Returns:
            True if successful
        """
        try:
            project_name = sanitize_for_openstack(resource_backend_id)
            logger.info(f"Downscaling project: {project_name} (disabling)")

            self.client.disable_project(project_name)
            return True
        except Exception as e:
            logger.error(f"Error downscaling project: {e}")
            return False

    def pause_resource(self, resource_backend_id: str) -> bool:
        """
        Pause resource (same as downscale for OpenStack).

        Args:
            resource_backend_id: Project identifier

        Returns:
            True if successful
        """
        return self.downscale_resource(resource_backend_id)

    def restore_resource(self, resource_backend_id: str) -> bool:
        """
        Restore resource (enable project).

        Args:
            resource_backend_id: Project identifier

        Returns:
            True if successful
        """
        try:
            project_name = sanitize_for_openstack(resource_backend_id)
            logger.info(f"Restoring project: {project_name} (enabling)")

            self.client.enable_project(project_name)
            return True
        except Exception as e:
            logger.error(f"Error restoring project: {e}")
            return False

    # ========================================================================
    # REPORTING
    # ========================================================================

    def _get_usage_report(self, resource_backend_ids: list[str]) -> dict:
        """
        Get usage report for resources.

        Keystone doesn't track usage directly. This would require
        integration with Nova (compute), Cinder (storage), Neutron (network).

        Args:
            resource_backend_ids: List of project identifiers

        Returns:
            Usage report dict (empty for Keystone-only)
        """
        logger.debug(f"Usage report requested for {len(resource_backend_ids)} projects")

        # TODO: Integrate with Nova/Cinder/Neutron for actual usage
        # For now, return empty report
        report = {}
        for backend_id in resource_backend_ids:
            report[backend_id] = {
                "users": {},
                "total": {},
                "components": {},
            }

        return report

    def get_resource_metadata(self, resource_backend_id: str) -> dict:
        """
        Get metadata for a resource.

        Args:
            resource_backend_id: Project identifier

        Returns:
            Metadata dict
        """
        try:
            project_name = sanitize_for_openstack(resource_backend_id)
            project = self.client.get_project(project_name)

            if not project:
                return {}

            return {
                "project_id": project.id,
                "project_name": project.name,
                "domain": project.domain_id,
                "enabled": project.enabled,
                "description": getattr(project, "description", ""),
            }
        except Exception as e:
            logger.error(f"Error getting project metadata: {e}")
            return {}
