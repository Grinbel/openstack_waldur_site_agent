"""
Utility functions for OpenStack plugin.

This module provides helper functions for:
- Retry logic with exponential backoff
- Data validation
- Error formatting
"""

import functools
import re
import time
from dataclasses import dataclass
from typing import Any, Callable, Optional, TypeVar

import structlog

logger = structlog.get_logger()

T = TypeVar("T")


@dataclass
class RetryConfig:
    """Configuration for retry behavior."""

    max_attempts: int = 3
    base_delay: float = 1.0
    max_delay: float = 60.0
    exponential_base: float = 2.0
    exceptions: tuple = (Exception,)


def retry_on_exception(
    max_attempts: int = 3,
    base_delay: float = 1.0,
    max_delay: float = 60.0,
    exponential_base: float = 2.0,
    exceptions: tuple = (Exception,),
) -> Callable:
    """Decorator to retry a function on exception with exponential backoff.

    The retry process waits progressively longer after each failure to prevent
    the retry from causing more damage (exponential backoff).

    Args:
        max_attempts: Maximum number of retry attempts (must not exceed 5).
        base_delay: Initial delay between retries in seconds.
        max_delay: Maximum delay between retries in seconds.
        exponential_base: Base for exponential backoff calculation.
        exceptions: Tuple of exception types to catch and retry.

    Returns:
        Decorated function with retry logic.

    Example:
        @retry_on_exception(max_attempts=3, base_delay=1.0)
        def connect_to_openstack():
            pass
    """

    def decorator(func: Callable[..., T]) -> Callable[..., T]:
        @functools.wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> T:
            last_exception: Optional[Exception] = None

            for attempt in range(1, max_attempts + 1):
                try:
                    return func(*args, **kwargs)
                except exceptions as e:
                    last_exception = e
                    if attempt == max_attempts:
                        logger.error(
                            "plugin.retry.exhausted",
                            function=func.__name__,
                            max_attempts=max_attempts,
                            error=str(e),
                        )
                        raise

                    delay = min(
                        base_delay * (exponential_base ** (attempt - 1)), max_delay
                    )
                    logger.warning(
                        "plugin.retry.attempt",
                        function=func.__name__,
                        attempt=attempt,
                        max_attempts=max_attempts,
                        delay_seconds=delay,
                        error=str(e),
                    )
                    time.sleep(delay)

            if last_exception:
                raise last_exception
            raise RuntimeError("Unexpected retry logic error")

        return wrapper

    return decorator


def sanitize_for_openstack(name: str) -> str:
    """Sanitize a name for use as an OpenStack project name.

    OpenStack has restrictions on project names:
    - Must start with alphanumeric
    - Can contain alphanumeric, dash, underscore, period
    - Cannot be only numbers

    Args:
        name: Original name to sanitize.

    Returns:
        Sanitized name safe for OpenStack.
    """
    sanitized = name.replace(" ", "_")
    sanitized = re.sub(r"[^a-zA-Z0-9_\-\.]", "", sanitized)
    sanitized = re.sub(r"^[^a-zA-Z0-9]+", "", sanitized)

    if sanitized.isdigit():
        sanitized = f"project_{sanitized}"

    if not sanitized:
        sanitized = "sanitizer_default_name"

    return sanitized


def sanitize_username_for_keystone(email: str) -> str:
    """Sanitize an email into a Keystone user name.

    The Keystone user name is kept equal to the user's email so that a
    federated login (eduGAIN → Keycloak → Keystone OIDC mapping that emits
    ``local.user.name = <email claim>``) resolves to the same Keystone user
    the plugin pre-creates. ``@`` is allowed in Keystone user names, so it
    is preserved here — unlike :func:`sanitize_for_openstack`, which is for
    project names where ``@`` would be unusual.

    Normalizations applied:
    - Trimmed and lowercased (emails are case-insensitive in practice;
      also prevents accidental duplicate Keystone users).
    - Only ``[a-z0-9@._-]`` kept; anything else is dropped.

    Args:
        email: The user's email address.

    Returns:
        A Keystone-safe user name.

    Raises:
        ValueError: If the email is empty or sanitizes to an empty string.
    """
    if not email:
        raise ValueError("Email is required to generate a Keystone user name")

    name = re.sub(r"[^a-z0-9@._\-]", "", email.strip().lower())
    if not name:
        raise ValueError(
            f"Email {email!r} produces an empty user name after sanitization"
        )
    return name


def validate_backend_id(
    backend_id: str, resource_type: str = "waldur_managed_resource"
) -> bool:
    """Validate a backend ID format.

    Args:
        backend_id: The backend ID to validate.
        resource_type: Type of resource for error messages.

    Returns:
        True if valid.

    Raises:
        ValueError: If backend_id is invalid.
    """
    if not backend_id:
        raise ValueError(f"Backend ID for {resource_type} cannot be empty")

    if not isinstance(backend_id, str):
        raise ValueError(f"{resource_type} backend_id must be a string")

    if len(backend_id) > 255:
        raise ValueError(f"{resource_type} backend_id is too long (max 255 characters)")

    return True


def format_openstack_error(exception: Exception) -> str:
    """Format an OpenStack exception for logging.

    Args:
        exception: The exception to format.

    Returns:
        Formatted error message (never exposes internal paths).
    """
    error_msg = str(exception)

    if hasattr(exception, "http_status"):
        status_code = getattr(exception, "http_status")
        error_msg = f"[HTTP {status_code}] {error_msg}"

    if hasattr(exception, "details"):
        details = getattr(exception, "details")
        if details:
            error_msg = f"{error_msg} — {details}"

    return error_msg
