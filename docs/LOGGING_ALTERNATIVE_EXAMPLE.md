# Alternative Logging Setup (Without Custom Handlers)

This document shows exactly how to modify your plugin to use waldur-site-agent's logging infrastructure without adding custom handlers.

## Current Setup vs. Alternative

### Current Setup (What You Have Now)

```python
# waldur_site_agent_openstack/utils.py
logger = logging.getLogger(__name__)

def setup_plugin_logger(logger_instance: logging.Logger, level: int = logging.INFO) -> None:
    """Configure a logger with console handler for plugin visibility."""
    logger_instance.setLevel(level)

    if not logger_instance.handlers:
        console_handler = logging.StreamHandler()
        console_handler.setLevel(level)
        formatter = logging.Formatter(
            '[%(levelname)s] [%(asctime)s,%(msecs)03d] [%(name)s] %(message)s',
            datefmt='%Y-%m-%d %H:%M:%S'
        )
        console_handler.setFormatter(formatter)
        logger_instance.addHandler(console_handler)

    logger_instance.propagate = False

setup_plugin_logger(logger)
```

```python
# waldur_site_agent_openstack/backends.py
from waldur_site_agent_openstack.utils import setup_plugin_logger

logger = logging.getLogger(__name__)
setup_plugin_logger(logger)
```

**Result:** Each module has its own handler, logs are isolated (propagate=False)

---

### Alternative Setup (Minimal - Uses Root Logger)

#### Step 1: Remove Custom Handler Setup

```python
# waldur_site_agent_openstack/utils.py
import logging

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)  # CRITICAL: Must set level! Default is WARNING

# Remove all the setup_plugin_logger() code
# Remove the setup_plugin_logger(logger) call
```

#### Step 2: Simplify All Module Loggers

```python
# waldur_site_agent_openstack/backends.py
import logging

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)  # CRITICAL: Must set level!
# That's it! No imports from utils, no setup_plugin_logger()
```

```python
# waldur_site_agent_openstack/config.py
import logging

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)
```

```python
# waldur_site_agent_openstack/keystone_client.py
import logging

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)
```

#### Step 3: Configure Root Logger (REQUIRED)

You need to configure the root logger ONCE at plugin initialization. Add this to your plugin's `__init__.py`:

```python
# waldur_site_agent_openstack/__init__.py
import logging
import sys

def _configure_plugin_logging():
    """
    Configure root logger for plugin if not already configured.

    This ensures plugin logs are visible when using minimal logger setup.
    Only configures if root logger has no handlers (doesn't interfere with
    existing logging configuration).
    """
    root_logger = logging.getLogger()

    # Only configure if root logger isn't already set up
    if not root_logger.handlers:
        root_logger.setLevel(logging.INFO)

        console_handler = logging.StreamHandler(sys.stdout)
        console_handler.setLevel(logging.INFO)

        # Match waldur-site-agent's format
        formatter = logging.Formatter(
            '[%(levelname)s] [%(asctime)s] [%(name)s] %(message)s'
        )
        console_handler.setFormatter(formatter)

        root_logger.addHandler(console_handler)

# Configure logging when plugin is imported
_configure_plugin_logging()
```

---

## Complete File Changes

### File: `waldur_site_agent_openstack/utils.py`

**REMOVE:**
```python
# REMOVE THESE LINES:
def setup_plugin_logger(logger_instance: logging.Logger, level: int = logging.INFO) -> None:
    """Configure a logger with console handler for plugin visibility."""
    # ... entire function ...

# REMOVE THIS LINE:
setup_plugin_logger(logger)
```

**KEEP:**
```python
import logging

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)  # ADD THIS LINE

# Keep all other utility functions (retry_on_exception, format_openstack_error, etc.)
```

---

### File: `waldur_site_agent_openstack/backends.py`

**BEFORE:**
```python
from waldur_site_agent_openstack.utils import (
    sanitize_for_openstack,
    validate_backend_id,
    setup_plugin_logger,  # ← REMOVE THIS
)

logger = logging.getLogger(__name__)
setup_plugin_logger(logger)  # ← REMOVE THIS
```

**AFTER:**
```python
from waldur_site_agent_openstack.utils import (
    sanitize_for_openstack,
    validate_backend_id,
)

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)  # ← ADD THIS
```

---

### File: `waldur_site_agent_openstack/config.py`

**BEFORE:**
```python
from waldur_site_agent_openstack.utils import setup_plugin_logger  # ← REMOVE

logger = logging.getLogger(__name__)
setup_plugin_logger(logger)  # ← REMOVE
```

**AFTER:**
```python
logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)  # ← ADD THIS
```

---

### File: `waldur_site_agent_openstack/keystone_client.py`

**BEFORE:**
```python
from waldur_site_agent_openstack.utils import retry_on_exception, format_openstack_error, setup_plugin_logger  # ← REMOVE setup_plugin_logger

logger = logging.getLogger(__name__)
setup_plugin_logger(logger)  # ← REMOVE
```

**AFTER:**
```python
from waldur_site_agent_openstack.utils import retry_on_exception, format_openstack_error

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)  # ← ADD THIS
```

---

### File: `waldur_site_agent_openstack/__init__.py` (CREATE THIS FILE)

```python
"""
OpenStack backend plugin for waldur-site-agent.

This plugin provides OpenStack Keystone integration for user and project
synchronization with Waldur.
"""
import logging
import sys

__version__ = "0.1.0"


def _configure_plugin_logging():
    """
    Configure root logger for plugin logging.

    This ensures plugin logs are visible when using minimal logger setup
    (loggers without custom handlers that rely on propagation to root).

    Only configures if root logger has no handlers, so it doesn't interfere
    with existing logging configuration from waldur-site-agent or other sources.
    """
    root_logger = logging.getLogger()

    # Only configure if root logger isn't already set up
    if not root_logger.handlers:
        root_logger.setLevel(logging.INFO)

        console_handler = logging.StreamHandler(sys.stdout)
        console_handler.setLevel(logging.INFO)

        # Use format similar to waldur-site-agent
        formatter = logging.Formatter(
            '[%(levelname)s] [%(asctime)s] [%(name)s] %(message)s'
        )
        console_handler.setFormatter(formatter)

        root_logger.addHandler(console_handler)


# Configure logging when plugin module is imported
_configure_plugin_logging()


# Import main classes for easier access
from waldur_site_agent_openstack.backends import OpenStackBackend, OpenStackUsernameManagementBackend

__all__ = ['OpenStackBackend', 'OpenStackUsernameManagementBackend', '__version__']
```

---

## How It Works

### Log Flow with Alternative Setup

```
1. Your code calls:
   logger.info("Creating project")

2. waldur_site_agent_openstack.backends logger:
   - Level: INFO ✓ (explicitly set to INFO)
   - Handlers: [] (none)
   - Propagate: True (default)
   ↓ Pass to parent

3. waldur_site_agent_openstack logger:
   - Level: WARNING (default) ✗
   ⚠️ PROBLEM: Message gets dropped here because INFO < WARNING!

   FIX: Set level in each module with logger.setLevel(logging.INFO)

4. With fix, continues to root logger:
   - Level: INFO ✓ (configured by __init__.py)
   - Handlers: [ConsoleHandler] ✓
   - Output: "[INFO] [2025-12-03 14:30:45] [waldur_site_agent_openstack.backends] Creating project"
```

### Key Points

1. **Must set `logger.setLevel(logging.INFO)` in EVERY module** - Default is WARNING (30), which blocks INFO (20)
2. **Root logger must be configured** - Done once in `__init__.py`
3. **Propagation must be True** - This is the default, so don't set it to False
4. **No custom handlers needed** - Messages bubble up to root logger's handler

---

## Testing the Alternative Setup

Create this test script:

```python
# test_minimal_logging.py
"""Test minimal logging setup."""

import logging
import sys

# Import plugin (triggers __init__.py configuration)
from waldur_site_agent_openstack import backends, config, keystone_client

print("=== Testing Minimal Logging Setup ===\n")
print("Root logger handlers:", logging.getLogger().handlers)
print("Root logger level:", logging.getLogger().level)
print()

# Test each module's logger
print("Testing backends logger:")
backends.logger.info("INFO from backends")
backends.logger.debug("DEBUG from backends (should not appear)")

print("\nTesting config logger:")
config.logger.info("INFO from config")

print("\nTesting keystone_client logger:")
keystone_client.logger.info("INFO from keystone_client")

print("\n✓ Expected: All INFO messages should appear")
print("✓ Expected: DEBUG message should NOT appear (level is INFO)")
print("✓ Expected: Format: [INFO] [TIMESTAMP] [MODULE.NAME] MESSAGE")
```

Run with:
```bash
source .venv/bin/activate
python test_minimal_logging.py
```

---

## Comparison Table

| Aspect | Custom Handler (Current) | Minimal Setup (Alternative) |
|--------|-------------------------|----------------------------|
| **Lines of code** | ~50 lines | ~35 lines (including __init__.py) |
| **Handler per module** | Yes (each logger has one) | No (shared root handler) |
| **propagate setting** | False | True |
| **Dependency** | None | Requires root logger config |
| **Setup location** | utils.py + each module | __init__.py + each module |
| **Risk of failure** | Very low | Moderate (if __init__ doesn't run) |
| **Customization** | Easy per-module | Global only |
| **Memory usage** | ~4 handlers | 1 handler |
| **Typical use case** | Plugins, standalone packages | Applications with central logging |

---

## Advantages of Alternative Approach

✅ **Less code** - No `setup_plugin_logger()` function
✅ **Standard Python practice** - Uses logging propagation as designed
✅ **Centralized control** - One place to change format/level
✅ **Less memory** - Single shared handler instead of multiple
✅ **Consistent format** - All logs use same format automatically

## Disadvantages of Alternative Approach

❌ **Requires root logger setup** - Must configure in `__init__.py`
❌ **Less flexible** - Can't easily customize format per module
❌ **Harder to debug** - Logging flow less obvious
❌ **Potential silent failures** - If `__init__.py` doesn't run, no logs appear
❌ **Module level requirement** - MUST set `logger.setLevel(logging.INFO)` in every module

---

## Recommendation

**Keep your current custom handler approach** unless you have a specific reason to change.

Your current setup is:
- ✅ **Working perfectly**
- ✅ **Self-contained and reliable**
- ✅ **Easy to debug**
- ✅ **Follows plugin best practices**

The alternative is:
- ⚠️ **Slightly less code** (marginal benefit)
- ⚠️ **More failure points** (root logger config dependency)
- ⚠️ **Harder to customize per-module**

**When to use alternative:**
- You control the entire application (not just a plugin)
- You need centralized logging management across 10+ modules
- Memory is extremely constrained
- You want to enforce consistent format across all modules

**When to keep current (recommended for your case):**
- ✅ Building a plugin (you are!)
- ✅ Want guaranteed logging output
- ✅ Need per-module customization flexibility
- ✅ Value simplicity and reliability

---

## Bottom Line

Your current logging setup is **excellent for a plugin**. The alternative exists and works, but offers minimal practical benefit while adding complexity and failure points.

If you do switch to the alternative, the most critical requirement is:

```python
# In EVERY module file:
logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)  # ← DON'T FORGET THIS!
```

Without setting the level, INFO messages will be silently dropped (default is WARNING).
