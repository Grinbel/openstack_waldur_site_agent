"""
Configuration management for OpenStack backend.

This module handles backend_settings dictionary passed by waldur-site-agent.
The backend receives its configuration from the agent's YAML config file.

Configuration Flow:
    waldur-site-agent-config.yaml (provided file test-config.yaml)
    └── offerings[].backend_settings  # Dict passed to __init__
        └── OpenStackConfig.from_dict(backend_settings)
"""

from dataclasses import dataclass
from typing import Any, Optional

import structlog

logger = structlog.get_logger()


@dataclass
class OpenStackConfig:
    """Configuration for OpenStack backend.

    This configuration is extracted from backend_settings in the
    waldur-site-agent configuration file.

    Example in waldur-site-agent-config.yaml:
        offerings:
          - backend_type: "openstack"
            backend_settings:
              auth_url: "https://keystone.example.com:5000/v3"
              username: "admin"
              password: "secret"
              project_name: "admin"
              domain_name: "Default"
              default_domain: "eduGAIN"
              default_role: "_member_"
              create_users_if_not_exist: true
    """

    # Required Keystone authentication settings
    auth_url: str
    username: str
    password: str

    # Optional authentication settings (with defaults)
    project_name: str = "admin"
    domain_name: str = "Default"
    user_domain_name: Optional[str] = "Default"
    project_domain_name: Optional[str] = "Default"
    region_name: Optional[str] = None
    interface: str = "public"
    verify_ssl: bool = True

    # Domain where tenant projects and users are created
    # (separate from domain_name which is used for admin authentication)
    default_domain: str = "eduGAIN"

    # User management settings
    default_role: str = "_member_"
    create_users_if_not_exist: bool = True
    sync_user_emails: bool = True
    user_enabled_by_default: bool = True

    # Soft-delete: if False, delete_resource decommissions instead of destroying
    hard_delete: bool = False

    # Usage reporting master switch. When False, _get_usage_report returns {}.
    reporting_enabled: bool = False

    # Where usage comes from when reporting is enabled:
    #   "nova_cinder" (default) -> point-in-time in_use read from Nova + Cinder
    #       quota sets (get_quota_set(usage=True)). This is what the Waldur
    #       "aggregate usage and limits" table expects ("X of Y used"), and it
    #       covers every limit component (cores/ram/instances/storage).
    #   "cloudkitty" -> time-integrated consumption via the rating service,
    #       grouped by flavor (cores/ram only). Parked; kept for usage-based billing.
    usage_source: str = "nova_cinder"

    # --- CloudKitty (the OpenStack 'rating' service) settings; used only when
    # usage_source == "cloudkitty". ---
    cloudkitty_api_version: str = "v2"
    # CloudKitty groupby field(s) identifying the flavor (e.g. ["flavor_id"]).
    # If your CloudKitty also exposes vcpus/memory as groupby metadata, list them
    # (e.g. ["flavor_id", "vcpus", "memory"]) to skip Nova flavor lookups.
    # None falls back to UsageCollector.DEFAULT_FLAVOR_GROUPBY (["flavor_id"]).
    cloudkitty_flavor_groupby: Optional[list[str]] = None
    # CloudKitty memory unit (MB) per Waldur RAM unit (GB): RAM is divided by
    # this before reporting (1024 = MB -> GB).
    cloudkitty_memory_divisor: float = 1024.0

    # Retry settings
    max_retry_attempts: int = 2
    retry_delay_seconds: int = 5

    def __post_init__(self) -> None:
        """Set default domain names if not provided."""
        if self.user_domain_name is None:
            self.user_domain_name = self.domain_name
        if self.project_domain_name is None:
            self.project_domain_name = self.domain_name

    @classmethod
    def from_backend_settings(
        cls, backend_settings: dict[str, Any]
    ) -> "OpenStackConfig":
        """Create configuration from backend_settings dictionary.

        This is the main initialization method called by the backend.

        Args:
            backend_settings: Dictionary "backend_settings" entry from
                waldur-site-agent config file.

        Returns:
            OpenStackConfig instance.

        Raises:
            ValueError: If required settings are missing.
        """
        required_fields = ["auth_url", "username", "password"]
        missing_fields = [
            field for field in required_fields if field not in backend_settings
        ]

        if missing_fields:
            raise ValueError(
                f"Missing required OpenStack configuration fields in backend_settings: "
                f"{', '.join(missing_fields)}"
            )

        valid_fields = cls.__dataclass_fields__.keys()
        filtered_settings = {
            key: value for key, value in backend_settings.items() if key in valid_fields
        }

        return cls(**filtered_settings)

    def validate(self) -> bool:
        """Validate configuration parameters.

        Returns:
            True if configuration is valid.

        Raises:
            ValueError: If configuration is invalid.
        """
        if not self.auth_url.startswith(("http://", "https://")):
            raise ValueError(
                f"Invalid auth_url format: {self.auth_url}. "
                f"Must start with http:// or https://"
            )

        if not self.username or not self.password:
            raise ValueError("Username and password cannot be empty")

        valid_interfaces = ["public", "internal", "admin"]
        if self.interface not in valid_interfaces:
            raise ValueError(
                f"Invalid interface '{self.interface}'. "
                f"Must be one of: {', '.join(valid_interfaces)}"
            )

        if self.max_retry_attempts < 0:
            raise ValueError("max_retry_attempts must be non-negative")

        if self.retry_delay_seconds < 0:
            raise ValueError("retry_delay_seconds must be non-negative")

        logger.info("config.openstack.validated")
        return True

    def get_openstack_connect_kwargs(self) -> dict[str, Any]:
        """Get keyword arguments for ``openstack.connect(**kwargs)``.

        Returns:
            Dictionary suitable for passing to ``openstack.connect()``.
        """
        return {
            "auth_url": self.auth_url,
            "username": self.username,
            "password": self.password,
            "project_name": self.project_name,
            "user_domain_name": self.user_domain_name,
            "project_domain_name": self.project_domain_name,
            "region_name": self.region_name,
            "interface": self.interface,
            "verify": self.verify_ssl,
        }

    def sanitize_for_logging(self) -> dict[str, Any]:
        """Get configuration dict with sensitive values masked for logging.

        Returns:
            Dictionary with masked sensitive values.
        """
        return {
            "auth_url": self.auth_url,
            "username": self.username,
            "password": "***REDACTED***",
            "project_name": self.project_name,
            "domain_name": self.domain_name,
            "default_domain": self.default_domain,
            "user_domain_name": self.user_domain_name,
            "project_domain_name": self.project_domain_name,
            "region_name": self.region_name,
            "interface": self.interface,
            "verify_ssl": self.verify_ssl,
            "max_retry_attempts": self.max_retry_attempts,
            "retry_delay_seconds": self.retry_delay_seconds,
            "default_role": self.default_role,
            "create_users_if_not_exist": self.create_users_if_not_exist,
            "sync_user_emails": self.sync_user_emails,
            "user_enabled_by_default": self.user_enabled_by_default,
            "hard_delete": self.hard_delete,
            "reporting_enabled": self.reporting_enabled,
            "usage_source": self.usage_source,
            "cloudkitty_api_version": self.cloudkitty_api_version,
        }
