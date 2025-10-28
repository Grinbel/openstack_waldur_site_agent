"""
Waldur Site Agent OpenStack Plugin

This plugin provides real-time synchronization of Waldur users to OpenStack Keystone.
It supports event-based processing for immediate updates via STOMP messaging.

Features:
- Real-time user synchronization (membership_sync_backend)
- Project creation and deletion (order_processing_backend)
- Automatic user and role management
- Production-ready with retry logic and error handling

Usage:
    1. Install: pip install waldur-site-agent-openstack
    2. Configure in waldur-site-agent-config.yaml
    3. Run: waldur-site-agent run --mode event-process
"""

__version__ = "0.1.0"
__author__ = "Ahcene"

from waldur_site_agent_openstack.backends import OpenStackBackend

__all__ = [
    "OpenStackBackend",
]
