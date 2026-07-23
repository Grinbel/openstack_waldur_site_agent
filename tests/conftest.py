"""
Shared pytest fixtures for waldur-site-agent-openstack tests.

These fixtures mock the openstacksdk connection so tests run fast
without any real OpenStack infrastructure.

Fixture hierarchy:
    openstack_config   -- plain dataclass, no network
    mock_connection     -- mocked openstack.connection.Connection
    openstack_client    -- OpenStackClient with mock_connection patched in
    openstack_backend   -- OpenStackBackend with patched client
"""

from unittest.mock import MagicMock, Mock, patch

import pytest

from waldur_site_agent_openstack.config import OpenStackConfig
from waldur_site_agent_openstack.openstack_client import OpenStackClient


# ---------------------------------------------------------------------------
# Config fixture — no network, just a dataclass
# ---------------------------------------------------------------------------


@pytest.fixture
def openstack_config() -> OpenStackConfig:
    """Return an OpenStackConfig with safe test values.

    Nothing in this fixture touches the network.
    """
    return OpenStackConfig(
        auth_url="https://keystone.test.local:5000/v3",
        username="test-admin",
        password="test-secret",
        project_name="admin",
        domain_name="Default",
        default_domain="eduGAIN",
        default_role="_member_",
        create_users_if_not_exist=True,
        verify_ssl=False,
    )


# ---------------------------------------------------------------------------
# Mock connection — fakes the openstacksdk proxy objects
# ---------------------------------------------------------------------------


@pytest.fixture
def mock_connection() -> MagicMock:
    """Return a mocked ``openstack.connection.Connection``.

    Sub-proxies:
    - ``identity`` — Keystone (projects, users, roles, role_assignments)
    - ``compute`` — Nova (servers, quota_set)
    - ``block_storage`` — Cinder (volumes, quota_set)
    - ``object_store`` — Swift (account metadata)

    Each proxy is a MagicMock, so any method call returns a new Mock by
    default. Tests override specific return values as needed.
    """
    conn = MagicMock()

    # Give identity proxy sensible defaults
    conn.identity.find_domain.return_value = Mock(id="domain-id-123", name="edugain")
    conn.identity.find_role.return_value = Mock(id="role-id-456", name="_member_")
    conn.identity.find_project.return_value = None  # default: project not found
    conn.identity.find_user.return_value = None  # default: user not found
    conn.identity.projects.return_value = []  # default: no projects
    conn.identity.role_assignments_filter.return_value = []  # default: no assignments

    return conn


# ---------------------------------------------------------------------------
# Client fixture — patched to use mock_connection
# ---------------------------------------------------------------------------


@pytest.fixture
def openstack_client(
    openstack_config: OpenStackConfig, mock_connection: MagicMock
) -> OpenStackClient:
    """Return an OpenStackClient wired to mock_connection.

    ``openstack.connect`` is patched so no real network call happens.
    ``_resolve_domain_id`` and ``_resolve_role_id`` are called during
    __init__ and will use mock_connection's defaults (domain-id-123,
    role-id-456).

    Quota dispatch is driven by the hardcoded ``QUOTA_SERVICE`` table in
    ``openstack_client``, so the client takes no component config.
    """
    with patch(
        "waldur_site_agent_openstack.openstack_client.openstack.connect",
        return_value=mock_connection,
    ):
        client = OpenStackClient(openstack_config)
    return client


# ---------------------------------------------------------------------------
# Backend fixture — full backend with patched client
# ---------------------------------------------------------------------------


@pytest.fixture
def openstack_backend(openstack_config: OpenStackConfig, mock_connection: MagicMock):
    """Return an OpenStackBackend with patched OpenStackClient.

    Patches both ``openstack.connect`` and ``OpenStackConfig.from_backend_settings``
    so the backend __init__ never touches the network.
    """
    from waldur_site_agent_openstack.backends import OpenStackBackend

    backend_settings = {
        "auth_url": openstack_config.auth_url,
        "username": openstack_config.username,
        "password": openstack_config.password,
        "default_domain": openstack_config.default_domain,
        "default_role": openstack_config.default_role,
    }
    backend_components = {
        "cores": {
            "accounting_type": "usage",
            "unit_factor": 1,
            "limit": 128,
            "measured_unit": "cores",
            "label": "CPU Cores",
        },
        "ram": {
            "accounting_type": "limit",
            "unit_factor": 1024,
            "measured_unit": "GB",
            "label": "RAM",
        },
        "instances": {
            "accounting_type": "limit",
            "unit_factor": 1,
            "measured_unit": "instances",
            "label": "Instances",
        },
        "gigabytes_nvme": {
            "accounting_type": "limit",
            "unit_factor": 1,
            "measured_unit": "GB",
            "label": "NVMe Storage",
        },
        "storage_cold": {
            "accounting_type": "usage",
            "unit_factor": 1073741824,
            "limit": 1000,
            "measured_unit": "GB",
            "label": "Cold Storage",
            "openstack_service": "swift",
        },
        "gpu": {
            "accounting_type": "usage",
            "unit_factor": 1,
            "limit": 4,
            "measured_unit": "GPU",
            "label": "GPU",
            "openstack_service": "none",
        },
    }

    with patch(
        "waldur_site_agent_openstack.openstack_client.openstack.connect",
        return_value=mock_connection,
    ):
        backend = OpenStackBackend(backend_settings, backend_components)

    return backend
