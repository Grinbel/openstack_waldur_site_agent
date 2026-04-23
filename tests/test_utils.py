"""
Tests for utils.py — sanitize, validate, retry, format_openstack_error.

Run with: pytest tests/test_utils.py -v
"""

import pytest

from waldur_site_agent_openstack.utils import (
    format_openstack_error,
    retry_on_exception,
    sanitize_for_openstack,
    sanitize_username_for_keystone,
    validate_backend_id,
)


class TestSanitizeForOpenstack:
    """Test sanitize_for_openstack name cleaning."""

    def test_passthrough(self):
        """Already-clean names pass through unchanged."""
        assert sanitize_for_openstack("my-project") == "my-project"

    def test_spaces_become_underscores(self):
        assert sanitize_for_openstack("my project") == "my_project"

    def test_special_chars_removed(self):
        assert sanitize_for_openstack("proj@#$ect") == "project"

    def test_leading_non_alnum_stripped(self):
        assert sanitize_for_openstack("--project") == "project"

    def test_only_digits_prefixed(self):
        """Pure numeric names get a 'project_' prefix."""
        assert sanitize_for_openstack("12345") == "project_12345"

    def test_empty_fallback(self):
        """Completely invalid input returns fallback name."""
        assert sanitize_for_openstack("@#$") == "sanitizer_default_name"


class TestSanitizeUsernameForKeystone:
    """Full email is preserved (with '@' and '.') and lowercased."""

    def test_passthrough_lowercase(self):
        assert (
            sanitize_username_for_keystone("john.doe@example.com")
            == "john.doe@example.com"
        )

    def test_lowercases(self):
        assert (
            sanitize_username_for_keystone("John.Doe@Example.COM")
            == "john.doe@example.com"
        )

    def test_strips_whitespace(self):
        assert (
            sanitize_username_for_keystone("  alice@test.org  ")
            == "alice@test.org"
        )

    def test_drops_disallowed_chars(self):
        assert (
            sanitize_username_for_keystone("al!ice+tag@ex ample.com")
            == "alicetag@example.com"
        )

    def test_empty_raises(self):
        with pytest.raises(ValueError, match="Email is required"):
            sanitize_username_for_keystone("")

    def test_all_invalid_raises(self):
        with pytest.raises(ValueError, match="empty user name"):
            sanitize_username_for_keystone("!!!???")


class TestValidateBackendId:
    """Test validate_backend_id."""

    def test_valid_id(self):
        assert validate_backend_id("abc-123") is True

    def test_empty_raises(self):
        with pytest.raises(ValueError, match="cannot be empty"):
            validate_backend_id("")

    def test_too_long_raises(self):
        with pytest.raises(ValueError, match="too long"):
            validate_backend_id("x" * 256)


class TestRetryOnException:
    """Test retry_on_exception decorator."""

    def test_succeeds_first_try(self):
        """No retries needed when function succeeds."""
        call_count = 0

        @retry_on_exception(max_attempts=3, base_delay=0.01)
        def succeed():
            nonlocal call_count
            call_count += 1
            return "ok"

        assert succeed() == "ok"
        assert call_count == 1

    def test_retries_then_succeeds(self):
        """Function that fails once then succeeds should retry."""
        call_count = 0

        @retry_on_exception(max_attempts=3, base_delay=0.01)
        def fail_once():
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                raise ConnectionError("transient")
            return "recovered"

        assert fail_once() == "recovered"
        assert call_count == 2

    def test_exhausts_retries(self):
        """After max_attempts, the original exception propagates."""

        @retry_on_exception(max_attempts=2, base_delay=0.01)
        def always_fail():
            raise ValueError("permanent")

        with pytest.raises(ValueError, match="permanent"):
            always_fail()

    def test_only_catches_specified_exceptions(self):
        """Exceptions not in the tuple propagate immediately."""

        @retry_on_exception(
            max_attempts=3, base_delay=0.01, exceptions=(ConnectionError,)
        )
        def wrong_error():
            raise TypeError("not retryable")

        with pytest.raises(TypeError):
            wrong_error()


class TestFormatOpenstackError:
    """Test format_openstack_error helper."""

    def test_plain_exception(self):
        result = format_openstack_error(ValueError("boom"))
        assert "boom" in result

    def test_with_http_status(self):
        exc = Exception("not found")
        exc.http_status = 404
        result = format_openstack_error(exc)
        assert "[HTTP 404]" in result

    def test_with_details(self):
        exc = Exception("error")
        exc.details = "extra info"
        result = format_openstack_error(exc)
        assert "extra info" in result
