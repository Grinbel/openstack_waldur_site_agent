# Python Logging Guide for Waldur Site Agent Plugins

## Table of Contents
1. [Python Logging Fundamentals](#python-logging-fundamentals)
2. [Waldur Site Agent Logging System](#waldur-site-agent-logging-system)
3. [Current Plugin Approach (Custom Handlers)](#current-plugin-approach-custom-handlers)
4. [Alternative: Leveraging Waldur's Logging (Minimal Setup)](#alternative-leveraging-waldurs-logging-minimal-setup)
5. [Comparison & Recommendations](#comparison--recommendations)

---

## Python Logging Fundamentals

### The Logging Hierarchy

Python's logging system uses a **hierarchical namespace** based on logger names separated by dots (`.`).

```
root
├── waldur_site_agent
│   ├── waldur_site_agent.backend
│   ├── waldur_site_agent.common
│   │   ├── waldur_site_agent.common.utils
│   │   └── waldur_site_agent.common.pagination
│   └── waldur_site_agent.event_processing
└── waldur_site_agent_openstack
    ├── waldur_site_agent_openstack.backends
    ├── waldur_site_agent_openstack.config
    ├── waldur_site_agent_openstack.keystone_client
    └── waldur_site_agent_openstack.utils
```

**Key Point:** `waldur_site_agent` and `waldur_site_agent_openstack` are **separate trees** with no parent-child relationship!

### How Logging Works: The Chain of Responsibility

When you call `logger.info("message")`, Python performs these steps:

```
1. Check logger level     → Is INFO >= logger.level?
   ├─ NO  → Drop message
   └─ YES → Continue to step 2

2. Process handlers        → Send to all handlers attached to this logger
   └─ Each handler checks its own level and format

3. Check propagate flag    → Should we pass to parent logger?
   ├─ propagate = False → STOP
   └─ propagate = True  → Continue to step 4

4. Go to parent logger    → Repeat steps 1-4 for parent
   └─ If no parent, go to root logger
```

### The Three Critical Components

#### 1. **Logger Level** (Logger-level filtering)
```python
logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)  # Only accept INFO and above (WARNING, ERROR, CRITICAL)
```

Levels hierarchy (lowest to highest):
- `DEBUG` (10) - Detailed diagnostic information
- `INFO` (20) - General informational messages
- `WARNING` (30) - Warning messages
- `ERROR` (40) - Error messages
- `CRITICAL` (50) - Critical error messages

#### 2. **Handlers** (Where logs go)
```python
console_handler = logging.StreamHandler(sys.stdout)  # Output to console
file_handler = logging.FileHandler('app.log')       # Output to file
```

Each handler has:
- Its own **level** (additional filtering)
- Its own **formatter** (how to format the output)

#### 3. **Propagation** (Pass to parent?)
```python
logger.propagate = True   # Default: pass logs up to parent logger
logger.propagate = False  # Stop: don't pass logs to parent
```

### Visual Example: Log Message Flow

```
User Code:
  logger.info("Creating project")
         ↓
[waldur_site_agent_openstack.backends logger]
  - Level: INFO ✓ (message accepted)
  - Handlers: [ConsoleHandler(INFO, format='[%(levelname)s] [...] %(message)s')]
  - Output: "[INFO] [2025-12-03 14:30:45,123] [waldur_site_agent_openstack.backends] Creating project"
  - Propagate: False ✗ (STOP - don't pass to parent)
         ↓
      STOP (propagate=False)
```

Compare with propagation enabled:

```
User Code:
  logger.info("Creating project")
         ↓
[waldur_site_agent_openstack.backends logger]
  - Level: INFO ✓ (message accepted)
  - Handlers: [] (no handlers)
  - Propagate: True ✓ (pass to parent)
         ↓
[waldur_site_agent_openstack logger]
  - Level: WARNING (default) ✗ (message rejected - INFO < WARNING)
         ↓
      DROPPED (didn't meet parent's level)
```

---

## Waldur Site Agent Logging System

### Configuration Location

**File:** `.venv/lib/python3.11/site-packages/waldur_site_agent/backend/__init__.py`
**Lines:** 21-32

```python
console_handler = logging.StreamHandler(sys.stdout)
logger = logging.getLogger(__name__)  # Creates 'waldur_site_agent.backend' logger

formatter = logging.Formatter("[%(levelname)s] [%(asctime)s] [%(threadName)s] %(message)s")
console_handler.setFormatter(formatter)

blank_handler = logging.StreamHandler(sys.stdout)
blank_handler.setLevel(logging.INFO)
blank_handler.setFormatter(logging.Formatter(fmt=""))

logger.addHandler(console_handler)
logger.setLevel(logging.INFO)
```

### Key Characteristics

| Property | Value |
|----------|-------|
| Logger Name | `waldur_site_agent.backend` |
| Level | `INFO` |
| Handler Type | `StreamHandler(sys.stdout)` |
| Format | `[%(levelname)s] [%(asctime)s] [%(threadName)s] %(message)s` |
| Propagate | `True` (default) |

### Output Example
```
[INFO] [2025-12-03 14:01:27,149] [MainThread] Current user username: user
[INFO] [2025-12-03 14:01:27,150] [MainThread] Current user is staff: True
```

### Important Discovery

Waldur site agent configures **only its own logger** (`waldur_site_agent.backend`), not:
- ❌ The root logger
- ❌ A common parent logger
- ❌ Plugin loggers

This means **plugins cannot automatically inherit waldur's logging configuration** through the standard Python logging hierarchy.

---

## Current Plugin Approach (Custom Handlers)

### Implementation

**File:** `waldur_site_agent_openstack/utils.py`
**Lines:** 20-51

```python
def setup_plugin_logger(logger_instance: logging.Logger, level: int = logging.INFO) -> None:
    """
    Configure a logger with console handler for plugin visibility.

    This ensures plugin logs are visible even if waldur-site-agent
    hasn't configured handlers for plugin loggers.
    """
    logger_instance.setLevel(level)

    # Add console handler if not already present
    if not logger_instance.handlers:
        console_handler = logging.StreamHandler()
        console_handler.setLevel(level)

        # Match waldur-site-agent's format
        formatter = logging.Formatter(
            '[%(levelname)s] [%(asctime)s,%(msecs)03d] [%(name)s] %(message)s',
            datefmt='%Y-%m-%d %H:%M:%S'
        )
        console_handler.setFormatter(formatter)
        logger_instance.addHandler(console_handler)

    # Prevent propagation to avoid duplicate logs
    logger_instance.propagate = False


# Configure the logger for this module
setup_plugin_logger(logger)
```

### Usage in Plugin Modules

```python
# backends.py, config.py, keystone_client.py
from waldur_site_agent_openstack.utils import setup_plugin_logger

logger = logging.getLogger(__name__)
setup_plugin_logger(logger)
```

### Architecture Diagram

```
[waldur_site_agent.backend]          [waldur_site_agent_openstack.backends]
        ↓                                        ↓
    ConsoleHandler                          ConsoleHandler
        ↓                                        ↓
  StreamHandler(stdout)                   StreamHandler(stdout)
        ↓                                        ↓
  Format: [LEVEL] [TIME] [THREAD]         Format: [LEVEL] [TIME] [NAME]
        ↓                                        ↓
   propagate=True                            propagate=False (STOP)
```

### Advantages ✅

1. **Independent Control:** Plugin has full control over its logging format and level
2. **Guaranteed Output:** Logs always appear, regardless of waldur configuration
3. **Clear Module Identification:** Logger name shows which module emitted the log
4. **No Dependencies:** Works even if waldur's logging changes
5. **Easy Debugging:** Can change plugin log level independently (e.g., DEBUG for plugin, INFO for main agent)

### Disadvantages ❌

1. **Code Duplication:** Each plugin must implement similar logging setup
2. **Format Divergence:** Plugin format might drift from main agent's format over time
3. **Multiple Handlers:** Each logger has its own handler (slightly more memory)
4. **Maintenance Burden:** Need to update plugin if logging requirements change

### Output Example
```
[INFO] [2025-12-03 14:13:54,932] [waldur_site_agent_openstack.config] OpenStack configuration validated
[INFO] [2025-12-03 14:13:54,932] [waldur_site_agent_openstack.backends] OpenStackBackend initialized
```

---

## Alternative: Leveraging Waldur's Logging (Minimal Setup)

### Goal
Make plugin loggers use waldur-site-agent's logging configuration without custom handlers.

### Challenge
Since `waldur_site_agent.backend` and `waldur_site_agent_openstack` are separate logger trees, **they don't share a parent-child relationship**.

### Solution: Configure the Root Logger

The only way to make plugins inherit logging is to configure the **root logger** or use a **shared parent logger**.

#### Option 1: Minimal Plugin Logger (Rely on Root)

**Implementation:**

```python
# waldur_site_agent_openstack/backends.py
import logging

logger = logging.getLogger(__name__)
# That's it! No handler setup, no propagate=False
```

**Required: Root Logger Configuration**

This approach requires waldur-site-agent (or a plugin initializer) to configure the root logger:

```python
# In waldur-site-agent main.py or plugin __init__.py
import logging

# Configure root logger once at startup
root_logger = logging.getLogger()
root_logger.setLevel(logging.INFO)

console_handler = logging.StreamHandler()
console_handler.setLevel(logging.INFO)
formatter = logging.Formatter('[%(levelname)s] [%(asctime)s] [%(name)s] %(message)s')
console_handler.setFormatter(formatter)
root_logger.addHandler(console_handler)
```

**How it works:**

```
User Code:
  logger.info("Creating project")
         ↓
[waldur_site_agent_openstack.backends logger]
  - Level: WARNING (default) ✗ → Need to set to INFO!
  - Handlers: [] (none)
  - Propagate: True (default)
         ↓
[waldur_site_agent_openstack logger]
  - Level: WARNING (default)
  - Handlers: [] (none)
  - Propagate: True
         ↓
[root logger]
  - Level: INFO ✓ (if configured)
  - Handlers: [ConsoleHandler]
  - Output: "[INFO] [2025-12-03 14:30:45] [waldur_site_agent_openstack.backends] Creating project"
```

**Corrected Implementation:**

```python
# waldur_site_agent_openstack/backends.py
import logging

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)  # MUST set level! Default is WARNING (30)
# No handlers needed - will propagate to root
```

#### Option 2: Configure Plugin Logger Without Handler

**Implementation:**

```python
# waldur_site_agent_openstack/utils.py
def setup_plugin_logger_minimal(logger_instance: logging.Logger, level: int = logging.INFO) -> None:
    """
    Configure a logger to use parent/root logger's handlers.

    This approach:
    - Sets the logger level
    - Does NOT add custom handlers
    - Relies on parent/root logger for output
    """
    logger_instance.setLevel(level)
    # propagate is True by default, so logs will bubble up

# Usage in modules
logger = logging.getLogger(__name__)
setup_plugin_logger_minimal(logger)
```

### Architecture Diagram

```
[root logger]
     ↓
ConsoleHandler(INFO)
     ↓
Format: [LEVEL] [TIME] [NAME]
     ↑ (propagate)
     |
[waldur_site_agent_openstack.backends]
  level=INFO, handlers=[], propagate=True
```

### Advantages ✅

1. **Centralized Configuration:** All logging controlled from one place (root logger)
2. **Less Code:** No need to create handlers in each module
3. **Consistent Format:** All logs use the same format automatically
4. **Standard Python Practice:** Follows Python logging best practices
5. **Easy Global Changes:** Change root logger format and all modules update

### Disadvantages ❌

1. **Dependency on Root Configuration:** Requires root logger to be properly configured
2. **Less Control:** Cannot customize format per plugin without affecting others
3. **Potential for Silent Failures:** If root logger isn't configured, logs disappear with no error
4. **Debugging Complexity:** Harder to debug logging issues (where is the handler?)

### Output Example
```
[INFO] [2025-12-03 14:30:45,123] [waldur_site_agent_openstack.config] OpenStack configuration validated
[INFO] [2025-12-03 14:30:45,456] [waldur_site_agent.backend] Current user username: user
```

---

## Comparison & Recommendations

### Side-by-Side Comparison

| Aspect | Custom Handler (Current) | Minimal Setup (Root Logger) |
|--------|-------------------------|----------------------------|
| **Code per module** | 3 lines + utility function | 2 lines |
| **Handler creation** | Each logger has own handler | Shared root handler |
| **Propagate setting** | `False` (isolated) | `True` (bubbles up) |
| **Format customization** | Per-plugin customizable | Global only |
| **Dependencies** | None | Requires root logger setup |
| **Debugging** | Easy (self-contained) | Moderate (need to find root) |
| **Memory usage** | Higher (multiple handlers) | Lower (shared handler) |
| **Maintenance** | Per-plugin updates | One-time root setup |
| **Risk of silent failure** | Low (always outputs) | Higher (if root not configured) |

### Code Examples

#### Current Approach (Custom Handler)
```python
# waldur_site_agent_openstack/backends.py
from waldur_site_agent_openstack.utils import setup_plugin_logger

logger = logging.getLogger(__name__)
setup_plugin_logger(logger)  # Adds handler, sets propagate=False

# waldur_site_agent_openstack/utils.py
def setup_plugin_logger(logger_instance, level=logging.INFO):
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
```

**Total:** ~20 lines + 2 lines per module = **~28 lines**

#### Minimal Approach (Root Logger)
```python
# waldur_site_agent_openstack/backends.py
logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)
# That's it!

# Required ONCE in waldur-site-agent or plugin __init__.py
import logging
root = logging.getLogger()
root.setLevel(logging.INFO)
handler = logging.StreamHandler()
handler.setFormatter(logging.Formatter('[%(levelname)s] [%(asctime)s] [%(name)s] %(message)s'))
root.addHandler(handler)
```

**Total:** ~7 lines + 1 line per module = **~11 lines**

### Recommendations

#### ✅ Use Custom Handler Approach If:
- You want **guaranteed logging output** regardless of environment
- You need **plugin-specific log formats** or levels
- You're building a **standalone plugin** that might be used in different contexts
- You want **easy debugging** (self-contained logging)
- You don't trust/control the parent application's logging setup

#### ✅ Use Minimal (Root Logger) Approach If:
- You have **control over waldur-site-agent** or can configure root logger
- You want **centralized logging management**
- You prefer **standard Python practices**
- You need **consistent formatting** across all modules
- You want to **minimize code duplication**

### My Recommendation for Your Plugin

**Keep the current custom handler approach** for these reasons:

1. **Waldur-site-agent doesn't configure root logger** - it only configures its own logger
2. **Plugin independence** - your plugin works standalone without modifications to waldur
3. **Already working** - no bugs, clear output, easy to debug
4. **Clear module identification** - logger name shows exactly which module logged
5. **Future-proof** - works regardless of waldur's logging changes

However, if you want to simplify, you could:

### Hybrid Approach (Best of Both Worlds)

```python
# waldur_site_agent_openstack/utils.py
def setup_plugin_logger(logger_instance: logging.Logger, level: int = logging.INFO) -> None:
    """
    Configure plugin logger with fallback strategy:
    1. Try to use root logger if configured
    2. Fall back to custom handler if root logger not available
    """
    logger_instance.setLevel(level)

    # Check if root logger has handlers
    root_logger = logging.getLogger()
    if root_logger.handlers:
        # Root logger configured - use it
        logger_instance.propagate = True
    else:
        # Root logger not configured - use custom handler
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
```

This approach:
- ✅ Uses root logger if available (efficient, centralized)
- ✅ Falls back to custom handler if not (guaranteed output)
- ✅ Best of both worlds!

---

## Quick Reference

### Python Logging Cheat Sheet

```python
# Create logger
logger = logging.getLogger(__name__)  # Use module name

# Set logger level
logger.setLevel(logging.DEBUG)   # Accept DEBUG and above
logger.setLevel(logging.INFO)    # Accept INFO and above (default for production)
logger.setLevel(logging.WARNING) # Python default (only warnings and errors)

# Create handler
handler = logging.StreamHandler()        # Console
handler = logging.FileHandler('app.log') # File

# Set handler level
handler.setLevel(logging.INFO)

# Create formatter
formatter = logging.Formatter(
    '[%(levelname)s] [%(asctime)s] [%(name)s] %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S'
)
handler.setFormatter(formatter)

# Attach handler to logger
logger.addHandler(handler)

# Control propagation
logger.propagate = True   # Pass to parent (default)
logger.propagate = False  # Stop here (isolated)

# Log messages
logger.debug("Detailed diagnostic info")
logger.info("General information")
logger.warning("Warning message")
logger.error("Error occurred")
logger.critical("Critical error!")
logger.exception("Exception with traceback")  # Use in except block
```

### Common Pitfalls

#### ❌ Pitfall 1: Logger level too high
```python
logger = logging.getLogger(__name__)
# Default level is WARNING! INFO messages won't show
logger.info("This won't appear")  # ❌ Silent failure

# Fix: Set level explicitly
logger.setLevel(logging.INFO)
logger.info("This will appear")  # ✅ Works
```

#### ❌ Pitfall 2: No handlers attached
```python
logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)
logger.info("This won't appear")  # ❌ No handlers to output

# Fix: Add handler
handler = logging.StreamHandler()
logger.addHandler(handler)
logger.info("This will appear")  # ✅ Works
```

#### ❌ Pitfall 3: Duplicate logs
```python
# Module has its own handler AND propagate=True
logger.addHandler(handler)  # Log once here
logger.propagate = True     # Log again in parent
# Result: Each message appears twice!

# Fix: Set propagate=False
logger.propagate = False  # ✅ Only logs once
```

---

## Testing Your Logging Setup

### Test Script

```python
#!/usr/bin/env python3
"""Test logging configuration for waldur-site-agent-openstack plugin."""

import logging

# Option 1: Test current custom handler approach
from waldur_site_agent_openstack.backends import logger as backends_logger
from waldur_site_agent_openstack.config import logger as config_logger
from waldur_site_agent_openstack.keystone_client import logger as keystone_logger

print("=== Testing Custom Handler Approach ===\n")

backends_logger.debug("DEBUG from backends")
backends_logger.info("INFO from backends")
backends_logger.warning("WARNING from backends")

config_logger.info("INFO from config")
keystone_logger.info("INFO from keystone_client")

print("\n✓ All logs should appear above with format: [LEVEL] [TIME] [MODULE_NAME] MESSAGE")
print("✓ DEBUG should NOT appear (level is INFO)")

# Option 2: Test minimal approach (requires root logger setup first)
print("\n=== Testing Minimal Approach ===\n")

# Configure root logger
root = logging.getLogger()
root.setLevel(logging.INFO)
handler = logging.StreamHandler()
handler.setFormatter(logging.Formatter('[%(levelname)s] [%(name)s] %(message)s'))
root.addHandler(handler)

# Create test logger without custom handler
test_logger = logging.getLogger('waldur_site_agent_openstack.test')
test_logger.setLevel(logging.INFO)
# No handler, propagate=True (default)

test_logger.info("INFO from test logger (using root)")
test_logger.debug("DEBUG from test logger (should not appear)")

print("\n✓ Test logger message should appear using root logger's format")
```

Run with:
```bash
source .venv/bin/activate
python test_logging.py
```

---

## Summary

### Key Takeaways

1. **Python logging uses a hierarchy** - but waldur's logger and your plugin's logger are separate trees
2. **Three components matter**: Logger level, Handler level, and Propagation
3. **Your current approach works well** - custom handlers guarantee output
4. **Alternative exists** - but requires root logger configuration
5. **Both approaches are valid** - choose based on your needs

### What You Built (Current Setup)

✅ **Self-contained logging** - works independently
✅ **Clear module identification** - logger name shows source
✅ **Guaranteed output** - always visible
✅ **Flexible** - can change format/level per module
✅ **Debuggable** - easy to trace logging flow

### If You Want to Simplify

Remove the custom handler and:
1. Set `logger.setLevel(logging.INFO)` in each module
2. Keep `propagate=True` (default)
3. Configure root logger once in plugin's `__init__.py`

But honestly? **What you have is excellent.** It's a plugin best practice.

---

**Author:** Generated for understanding waldur-site-agent-openstack logging
**Date:** 2025-12-03
**Version:** 1.0
