"""
Tests for OpenStackConfig — validation, factory method, connect kwargs.

Run with: pytest tests/test_config.py -v
"""

import pytest

from waldur_site_agent_openstack.config import OpenStackConfig


class TestFromBackendSettings:
    """Test OpenStackConfig.from_backend_settings factory."""

    def test_minimal_settings(self):
        """Only the 3 required fields should produce a valid config."""
        settings = {
            "auth_url": "https://keystone:5000/v3",
            "username": "admin",
            "password": "secret",
        }
        config = OpenStackConfig.from_backend_settings(settings)
        assert config.auth_url == "https://keystone:5000/v3"
        assert config.project_name == "admin"  # default
        assert config.default_domain == "edugain"  # default

    def test_missing_required_field(self):
        """Missing 'password' should raise ValueError."""
        settings = {"auth_url": "https://keystone:5000/v3", "username": "admin"}
        with pytest.raises(ValueError, match="password"):
            OpenStackConfig.from_backend_settings(settings)

    def test_unknown_fields_ignored(self):
        """Extra keys not in the dataclass are silently dropped."""
        settings = {
            "auth_url": "https://keystone:5000/v3",
            "username": "admin",
            "password": "secret",
            "unknown_field": "should be ignored",
        }
        config = OpenStackConfig.from_backend_settings(settings)
        assert not hasattr(config, "unknown_field")

    def test_override_defaults(self):
        """Explicit values override dataclass defaults."""
        settings = {
            "auth_url": "https://keystone:5000/v3",
            "username": "admin",
            "password": "secret",
            "default_domain": "custom-domain",
            "default_role": "reader",
            "hard_delete": True,
        }
        config = OpenStackConfig.from_backend_settings(settings)
        assert config.default_domain == "custom-domain"
        assert config.default_role == "reader"
        assert config.hard_delete is True


class TestValidation:
    """Test config validation rules."""

    def test_valid_config(self, openstack_config):
        """A well-formed config passes validation."""
        assert openstack_config.validate() is True

    def test_invalid_auth_url(self, openstack_config):
        """Non-HTTP URLs are rejected."""
        openstack_config.auth_url = "ftp://bad-url"
        with pytest.raises(ValueError, match="Invalid auth_url"):
            openstack_config.validate()

    def test_empty_username(self, openstack_config):
        """Empty username is rejected."""
        openstack_config.username = ""
        with pytest.raises(ValueError, match="Username and password"):
            openstack_config.validate()

    def test_invalid_interface(self, openstack_config):
        """Interface must be public/internal/admin."""
        openstack_config.interface = "external"
        with pytest.raises(ValueError, match="Invalid interface"):
            openstack_config.validate()

    def test_negative_retry_attempts(self, openstack_config):
        """Negative retry attempts are rejected."""
        openstack_config.max_retry_attempts = -1
        with pytest.raises(ValueError, match="non-negative"):
            openstack_config.validate()


class TestConnectKwargs:
    """Test get_openstack_connect_kwargs for openstacksdk."""

    def test_contains_required_keys(self, openstack_config):
        """Kwargs must include all fields needed by openstack.connect()."""
        kwargs = openstack_config.get_openstack_connect_kwargs()
        assert kwargs["auth_url"] == openstack_config.auth_url
        assert kwargs["username"] == openstack_config.username
        assert kwargs["password"] == openstack_config.password
        assert kwargs["verify"] == openstack_config.verify_ssl

    def test_does_not_contain_password_key_named_password(self, openstack_config):
        """openstack.connect uses 'password' for auth, but 'verify' not 'verify_ssl'."""
        kwargs = openstack_config.get_openstack_connect_kwargs()
        assert "verify_ssl" not in kwargs
        assert "verify" in kwargs


class TestSanitizeForLogging:
    """Test that sensitive values are masked."""

    def test_password_redacted(self, openstack_config):
        """Password must be masked in logging output."""
        safe = openstack_config.sanitize_for_logging()
        assert safe["password"] == "***REDACTED***"

    def test_includes_default_domain(self, openstack_config):
        """New default_domain field must appear in sanitized output."""
        safe = openstack_config.sanitize_for_logging()
        assert "default_domain" in safe

    def test_includes_hard_delete(self, openstack_config):
        """hard_delete field must appear in sanitized output."""
        safe = openstack_config.sanitize_for_logging()
        assert "hard_delete" in safe


class TestPostInit:
    """Test __post_init__ domain name defaults."""

    def test_none_domains_default_to_domain_name(self):
        """When user/project_domain_name is None, fall back to domain_name."""
        config = OpenStackConfig(
            auth_url="https://keystone:5000/v3",
            username="admin",
            password="secret",
            domain_name="MyDomain",
            user_domain_name=None,
            project_domain_name=None,
        )
        assert config.user_domain_name == "MyDomain"
        assert config.project_domain_name == "MyDomain"
