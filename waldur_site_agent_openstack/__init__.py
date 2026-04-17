"""
Waldur Site Agent — OpenStack Plugin

Provides real-time synchronization of Waldur users and projects to OpenStack
via openstacksdk. Supports event-based processing via STOMP messaging.

Features:
- Automatic user and role synchronization (membership_sync_backend)
- Project creation and deletion (order_processing_backend)
- Quota management (Nova + Cinder + Swift)
- Soft-delete with decommission workflow

Usage:
    1. Install: pip install waldur-site-agent-openstack
    2. Configure in waldur-site-agent-config.yaml
    3. Run: waldur-site-agent run --mode [MODE]
"""

__version__ = "0.2.0"
__author__ = "Grinbel"

from waldur_site_agent_openstack.backends import (
    OpenStackBackend,
    OpenStackUsernameManagementBackend,
)

__all__ = [
    "OpenStackBackend",
    "OpenStackUsernameManagementBackend",
]
