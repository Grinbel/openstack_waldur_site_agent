"""
Tests for OpenStackUsernameManagementBackend.

Run with: pytest tests/test_username_management.py -v
"""

from unittest.mock import Mock, patch

import pytest

from waldur_site_agent_openstack.backends import OpenStackUsernameManagementBackend


@pytest.fixture
def username_backend(mock_connection):
    """Create username management backend with mocked OpenStack."""
    settings = {
        "auth_url": "https://keystone.test:5000/v3",
        "username": "admin",
        "password": "secret",
        "default_domain": "edugain",
    }
    with patch(
        "waldur_site_agent_openstack.openstack_client.openstack.connect",
        return_value=mock_connection,
    ):
        return OpenStackUsernameManagementBackend(backend_settings=settings)


class TestInit:
    def test_accepts_offering_param(self, mock_connection):
        """Regression: __init__ must accept offering parameter."""
        settings = {
            "auth_url": "https://keystone.test:5000/v3",
            "username": "admin",
            "password": "secret",
        }
        with patch(
            "waldur_site_agent_openstack.openstack_client.openstack.connect",
            return_value=mock_connection,
        ):
            backend = OpenStackUsernameManagementBackend(
                backend_settings=settings, offering=Mock()
            )
        assert backend is not None

    def test_no_settings(self):
        """Init with no settings should not crash."""
        backend = OpenStackUsernameManagementBackend()
        assert backend.client is None


class TestGenerateUsername:
    def test_from_email(self, username_backend):
        offering_user = Mock()
        offering_user.uuid = "user-uuid-123"
        offering_user.user_email = "john.doe@university.fr"

        username = username_backend.generate_username(offering_user)
        assert username == "john.doe"

    def test_sanitizes_email(self, username_backend):
        offering_user = Mock()
        offering_user.uuid = "user-uuid-456"
        offering_user.user_email = "--invalid+chars@example.com"

        username = username_backend.generate_username(offering_user)
        # Leading non-alnum stripped, + removed
        assert username == "invalidchars"

    def test_no_email_raises(self, username_backend):
        offering_user = Mock()
        offering_user.uuid = "user-uuid-789"
        offering_user.user_email = None

        with pytest.raises(ValueError, match="No email"):
            username_backend.generate_username(offering_user)


class TestGetUsername:
    def test_found_by_email(self, username_backend, mock_connection):
        offering_user = Mock()
        offering_user.uuid = "user-uuid-123"
        offering_user.user_email = "alice@example.com"

        fake_user = Mock(name="alice", email="alice@example.com")
        fake_user.name = "alice"
        mock_connection.identity.users.return_value = [fake_user]

        result = username_backend.get_username(offering_user)
        assert result == "alice"

    def test_not_found(self, username_backend, mock_connection):
        offering_user = Mock()
        offering_user.uuid = "user-uuid-456"
        offering_user.user_email = "nobody@example.com"

        mock_connection.identity.users.return_value = []

        result = username_backend.get_username(offering_user)
        assert result is None

    def test_no_client(self):
        """When client is None (no settings), returns None."""
        backend = OpenStackUsernameManagementBackend()
        offering_user = Mock()
        offering_user.user_email = "test@example.com"

        result = backend.get_username(offering_user)
        assert result is None
