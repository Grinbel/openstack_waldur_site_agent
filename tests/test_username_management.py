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
    def test_full_email_is_username(self, username_backend):
        """Keystone user name equals the full (lowercased) email."""
        offering_user = Mock()
        offering_user.uuid = "user-uuid-123"
        offering_user.user_email = "john.doe@university.fr"

        username = username_backend.generate_username(offering_user)
        assert username == "john.doe@university.fr"

    def test_lowercases_and_sanitizes(self, username_backend):
        offering_user = Mock()
        offering_user.uuid = "user-uuid-456"
        offering_user.user_email = "John+Tag@Example.COM"

        username = username_backend.generate_username(offering_user)
        assert username == "johntag@example.com"

    def test_no_email_raises(self, username_backend):
        offering_user = Mock()
        offering_user.uuid = "user-uuid-789"
        offering_user.user_email = None

        with pytest.raises(ValueError, match="No email"):
            username_backend.generate_username(offering_user)


class TestGetUsername:
    def test_found_by_name(self, username_backend, mock_connection):
        """find_user_by_name returns a user ⇒ the candidate name is returned."""
        offering_user = Mock()
        offering_user.uuid = "user-uuid-123"
        offering_user.user_email = "alice@example.com"

        fake_user = Mock()
        fake_user.name = "alice@example.com"
        mock_connection.identity.find_user.return_value = fake_user

        result = username_backend.get_username(offering_user)
        assert result == "alice@example.com"

    def test_not_found(self, username_backend, mock_connection):
        offering_user = Mock()
        offering_user.uuid = "user-uuid-456"
        offering_user.user_email = "nobody@example.com"

        mock_connection.identity.find_user.return_value = None

        result = username_backend.get_username(offering_user)
        assert result is None

    def test_lookup_uses_sanitized_email(self, username_backend, mock_connection):
        """Lookup should query with the lowercased, sanitized candidate."""
        offering_user = Mock()
        offering_user.uuid = "user-uuid-lookup"
        offering_user.user_email = "Bob@Example.COM"

        mock_connection.identity.find_user.return_value = None

        username_backend.get_username(offering_user)
        # first positional arg of find_user is the candidate name
        args, _ = mock_connection.identity.find_user.call_args
        assert args[0] == "bob@example.com"

    def test_no_client(self):
        """When client is None (no settings), returns None."""
        backend = OpenStackUsernameManagementBackend()
        offering_user = Mock()
        offering_user.user_email = "test@example.com"

        result = backend.get_username(offering_user)
        assert result is None
