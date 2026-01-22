# Waldur Site Agent - Event Processing Workflow

## Complete Function-by-Function Trace: From Main to Keystone API

This document traces the complete code flow when waldur-site-agent runs in `event-process` mode, from the CLI entry point to when the OpenStack plugin sends a request to the Keystone API.

---

## Table of Contents

1. [Architecture Overview](#1-architecture-overview)
2. [Entry Point: CLI Main](#2-entry-point-cli-main)
3. [Configuration Initialization](#3-configuration-initialization)
4. [Event Processing Mode Setup](#4-event-processing-mode-setup)
5. [STOMP Connection & Message Subscription](#5-stomp-connection--message-subscription)
6. [Event Message Handling](#6-event-message-handling)
7. [Backend Plugin Discovery](#7-backend-plugin-discovery)
8. [Order Processing Flow](#8-order-processing-flow)
9. [Membership Sync Flow](#9-membership-sync-flow)
10. [OpenStack Plugin Execution](#10-openstack-plugin-execution)
11. [Keystone API Calls](#11-keystone-api-calls)
12. [Retry & Error Handling](#12-retry--error-handling)

---

## 1. Architecture Overview

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                           WALDUR SITE AGENT                                 │
├─────────────────────────────────────────────────────────────────────────────┤
│                                                                             │
│  main.py              event_processing/main.py        common/utils.py      │
│  ────────             ────────────────────────        ───────────────      │
│  CLI Entry    ──────► run_event_processor()  ──────► init_configuration()  │
│                                │                                            │
│                                ▼                                            │
│                       event_processing/utils.py                             │
│                       ─────────────────────────                             │
│                       start_stomp_consumers()                               │
│                                │                                            │
│                                ▼                                            │
│                       EventSubscriptionManager                              │
│                       ────────────────────────                              │
│                       STOMP WebSocket Connection                            │
│                                │                                            │
│                                ▼                                            │
│                       event_processing/handlers.py                          │
│                       ────────────────────────────                          │
│                       on_message_callback()                                 │
│                                │                                            │
│                                ▼                                            │
│                       common/processors.py                                  │
│                       ────────────────────                                  │
│                       OfferingOrderProcessor                                │
│                       OfferingMembershipProcessor                           │
│                                │                                            │
├────────────────────────────────┼────────────────────────────────────────────┤
│                                ▼                                            │
│                    OPENSTACK PLUGIN (Your Code)                             │
├────────────────────────────────────────────────────────────────────────────┤
│                                                                             │
│  backends.py          openstack_client.py          keystone_client.py      │
│  ───────────          ───────────────────          ──────────────────      │
│  OpenStackBackend ──► OpenStackClient         ──► KeystoneClient           │
│                                                           │                 │
│                                                           ▼                 │
│                                                    keystoneclient.v3       │
│                                                    ──────────────────      │
│                                                    HTTP Request to         │
│                                                    Keystone API            │
│                                                                             │
└─────────────────────────────────────────────────────────────────────────────┘
```

---

## 2. Entry Point: CLI Main

### 2.1 `waldur_site_agent/main.py:main()` (Line 1-127)

**Purpose**: CLI entry point that parses arguments and dispatches to appropriate mode handler.

```python
def main():
    """Main entry point for waldur-site-agent CLI."""
```

**Key Logic**:
1. Creates `argparse.ArgumentParser` with mode subcommands
2. Parses `sys.argv` arguments
3. Based on mode, calls the appropriate function

**Call Chain**:
```
main()  [main.py:1]
  └──► argparse.ArgumentParser.parse_args()
  └──► if mode == "event-process":
         run_event_processor(args)  [event_processing/main.py:16]
```

**Arguments for event-process mode**:
- `--config-file`: Path to YAML configuration file
- `--dry-run`: Optional flag for testing without making changes

---

## 3. Configuration Initialization

### 3.1 `event_processing/main.py:run_event_processor()` (Line 16-68)

**Purpose**: Initialize configuration and start the event processing loop.

```python
def run_event_processor(args: Namespace) -> None:
    """Entry point for event-processing mode."""
```

**Key Logic**:
1. Calls `init_configuration()` to load YAML config
2. Sets up Sentry error tracking (if configured)
3. Starts initial offering processing
4. Starts STOMP consumers for real-time events

**Call Chain**:
```
run_event_processor(args)  [event_processing/main.py:16]
  │
  ├──► init_configuration(args)  [common/utils.py:42]
  │      │
  │      ├──► _load_config_from_file(config_file)  [common/utils.py:86]
  │      │      └──► yaml.safe_load(file)
  │      │
  │      └──► Returns: WaldurAgentConfiguration
  │             └──► waldur_offerings: List[Offering]
  │
  ├──► sentry_sdk.init(dsn=...)  [if sentry_dsn configured]
  │
  ├──► run_initial_offering_processing(configuration)  [event_processing/utils.py:45]
  │
  └──► start_stomp_consumers(configuration)  [event_processing/utils.py:87]
```

### 3.2 `common/utils.py:init_configuration()` (Line 42-84)

**Purpose**: Load and parse configuration from YAML file into typed dataclasses.

```python
def init_configuration(args: Namespace) -> WaldurAgentConfiguration:
    """Initialize agent configuration from file and arguments."""
```

**Key Logic**:
1. Reads YAML configuration file
2. Iterates over `offerings` list
3. Creates `Offering` dataclass for each offering
4. Returns `WaldurAgentConfiguration` with all offerings

**Call Chain**:
```
init_configuration(args)  [common/utils.py:42]
  │
  ├──► _load_config_from_file(args.config_file)  [common/utils.py:86]
  │      └──► Returns: dict from YAML
  │
  ├──► for offering_config in config["offerings"]:
  │      └──► Offering(**offering_config)  [common/structures.py:17]
  │             └──► Offering dataclass with:
  │                   - api_url, api_token, uuid
  │                   - backend_settings: dict
  │                   - order_processing_backend: str
  │                   - membership_sync_backend: str
  │                   - stomp_enabled: bool
  │
  └──► Returns: WaldurAgentConfiguration
         └──► waldur_offerings: List[Offering]
```

### 3.3 `common/structures.py:Offering` (Line 17-61)

**Purpose**: Dataclass representing a single offering configuration.

```python
@dataclass
class Offering:
    """Configuration structure for a Waldur marketplace offering."""
    name: str = ""
    api_url: str = ""
    api_token: str = ""
    uuid: str = ""
    backend_type: str = ""
    backend_settings: dict = field(default_factory=dict)
    backend_components: dict = field(default_factory=dict)
    stomp_enabled: bool = False
    order_processing_backend: Optional[str] = ""
    membership_sync_backend: Optional[str] = ""
    # ... more fields
```

**Important Fields for Plugin Loading**:
- `backend_settings`: Passed to plugin's `__init__()`
- `backend_components`: Resource component definitions
- `order_processing_backend`: Backend name for orders (e.g., "openstack")
- `membership_sync_backend`: Backend name for membership sync (e.g., "openstack")

---

## 4. Event Processing Mode Setup

### 4.1 `event_processing/utils.py:run_initial_offering_processing()` (Line 45-85)

**Purpose**: Process any pending orders/membership changes before starting event loop.

```python
def run_initial_offering_processing(configuration: WaldurAgentConfiguration) -> None:
    """Process offerings initially to sync state."""
```

**Key Logic**:
1. Iterates over all configured offerings
2. For each offering, creates processors
3. Runs initial sync for orders and memberships

**Call Chain**:
```
run_initial_offering_processing(configuration)  [event_processing/utils.py:45]
  │
  ├──► for offering in configuration.waldur_offerings:
  │      │
  │      ├──► get_backend_for_offering(offering, "order_processing")
  │      │      └──► Returns: BaseBackend (e.g., OpenStackBackend)
  │      │
  │      ├──► OfferingOrderProcessor(offering, backend)
  │      │      └──► processor.process_orders()  [common/processors.py:89]
  │      │
  │      ├──► get_backend_for_offering(offering, "membership_sync")
  │      │      └──► Returns: BaseBackend
  │      │
  │      └──► OfferingMembershipProcessor(offering, backend)
  │             └──► processor.sync_memberships()  [common/processors.py:156]
```

---

## 5. STOMP Connection & Message Subscription

### 5.1 `event_processing/utils.py:start_stomp_consumers()` (Line 87-140)

**Purpose**: Create STOMP WebSocket connections for each offering.

```python
def start_stomp_consumers(configuration: WaldurAgentConfiguration) -> None:
    """Start STOMP consumers for all offerings with stomp_enabled."""
```

**Key Logic**:
1. Filters offerings where `stomp_enabled=True`
2. Creates `EventSubscriptionManager` for each offering
3. Starts subscription in separate thread

**Call Chain**:
```
start_stomp_consumers(configuration)  [event_processing/utils.py:87]
  │
  ├──► for offering in configuration.waldur_offerings:
  │      │
  │      ├──► if not offering.stomp_enabled:
  │      │      continue
  │      │
  │      └──► EventSubscriptionManager(offering, configuration)
  │             │
  │             └──► manager.start()  [event_processing/event_subscription_manager.py:42]
  │
  └──► while True:
         time.sleep(60)  # Keep main thread alive
```

### 5.2 `event_processing/event_subscription_manager.py:EventSubscriptionManager` (Line 15-150)

**Purpose**: Manage STOMP WebSocket connection and message routing.

```python
class EventSubscriptionManager:
    """Manages STOMP WebSocket subscriptions for an offering."""

    def __init__(self, offering: Offering, configuration: WaldurAgentConfiguration):
        self.offering = offering
        self.configuration = configuration
        self.stomp_connection = None
```

### 5.3 `EventSubscriptionManager.start()` (Line 42-90)

**Purpose**: Establish STOMP connection and subscribe to event topics.

```python
def start(self) -> None:
    """Start STOMP connection and subscribe to topics."""
```

**Key Logic**:
1. Constructs WebSocket URL from offering config
2. Creates `stomp.Connection` with WebSocket transport
3. Sets up listener with `on_message` callback
4. Subscribes to offering-specific topics

**Call Chain**:
```
EventSubscriptionManager.start()  [event_subscription_manager.py:42]
  │
  ├──► ws_url = self._build_websocket_url()
  │      └──► Returns: "wss://{host}:{port}{path}"
  │
  ├──► self.stomp_connection = stomp.Connection([(ws_url, port)])
  │
  ├──► self.stomp_connection.set_listener('waldur', self)
  │      └──► self = EventSubscriptionManager (implements on_message)
  │
  ├──► self.stomp_connection.connect(...)
  │      └──► WebSocket handshake + STOMP CONNECT frame
  │
  └──► self.stomp_connection.subscribe(
         destination=f"/topic/offering.{self.offering.uuid}",
         id=subscription_id
       )
```

### 5.4 Connection Details

**WebSocket URL Construction**:
```python
def _build_websocket_url(self) -> str:
    host = self.offering.stomp_ws_host or urlparse(self.offering.api_url).hostname
    port = self.offering.stomp_ws_port or 443
    path = self.offering.stomp_ws_path or "/ws/stomp/"
    scheme = "wss" if self.offering.websocket_use_tls else "ws"
    return f"{scheme}://{host}:{port}{path}"
```

**STOMP Topics Subscribed**:
- `/topic/offering.{offering_uuid}` - All events for this offering
- Events include: `order_created`, `order_updated`, `resource_updated`, `offering_user_added`, etc.

---

## 6. Event Message Handling

### 6.1 `EventSubscriptionManager.on_message()` (Line 95-130)

**Purpose**: Callback invoked when STOMP message arrives.

```python
def on_message(self, frame) -> None:
    """Handle incoming STOMP message."""
```

**Key Logic**:
1. Parses JSON body from STOMP frame
2. Extracts event type and payload
3. Dispatches to appropriate handler

**Call Chain**:
```
on_message(frame)  [event_subscription_manager.py:95]
  │
  ├──► body = json.loads(frame.body)
  │      └──► Returns: {"event_type": "...", "payload": {...}}
  │
  ├──► event_type = body.get("event_type")
  │
  └──► on_message_callback(
         event_type=event_type,
         payload=body.get("payload", {}),
         offering=self.offering,
         configuration=self.configuration
       )  [event_processing/handlers.py:25]
```

### 6.2 `event_processing/handlers.py:on_message_callback()` (Line 25-180)

**Purpose**: Central dispatcher that routes events to appropriate processors.

```python
def on_message_callback(
    event_type: str,
    payload: dict,
    offering: Offering,
    configuration: WaldurAgentConfiguration
) -> None:
    """Handle incoming event message."""
```

**Key Logic**:
1. Logs incoming event
2. Based on event_type, calls appropriate handler function
3. Creates backend instance via plugin discovery
4. Invokes processor with backend

**Call Chain (for order events)**:
```
on_message_callback(event_type, payload, offering, configuration)  [handlers.py:25]
  │
  ├──► logger.info(f"Received event: {event_type}")
  │
  ├──► if event_type in ["order_created", "order_updated"]:
  │      │
  │      └──► handle_order_event(payload, offering, configuration)
  │             │                              [handlers.py:85]
  │             │
  │             ├──► backend = get_backend_for_offering(
  │             │      offering, "order_processing"
  │             │    )  [common/utils.py:140]
  │             │
  │             └──► processor = OfferingOrderProcessor(offering, backend)
  │                    └──► processor.process_single_order(payload)
  │                                               [common/processors.py:120]
```

**Call Chain (for membership events)**:
```
on_message_callback(event_type, payload, offering, configuration)  [handlers.py:25]
  │
  └──► if event_type in ["offering_user_added", "offering_user_removed", ...]:
         │
         └──► handle_membership_event(payload, offering, configuration)
                │                              [handlers.py:130]
                │
                ├──► backend = get_backend_for_offering(
                │      offering, "membership_sync"
                │    )  [common/utils.py:140]
                │
                └──► processor = OfferingMembershipProcessor(offering, backend)
                       └──► processor.sync_single_user(payload)
                                              [common/processors.py:190]
```

### 6.3 Event Types and Their Handlers

| Event Type | Handler Function | Processor |
|------------|------------------|-----------|
| `order_created` | `handle_order_event()` | `OfferingOrderProcessor` |
| `order_updated` | `handle_order_event()` | `OfferingOrderProcessor` |
| `resource_updated` | `handle_resource_event()` | `OfferingOrderProcessor` |
| `resource_terminated` | `handle_resource_event()` | `OfferingOrderProcessor` |
| `offering_user_added` | `handle_membership_event()` | `OfferingMembershipProcessor` |
| `offering_user_removed` | `handle_membership_event()` | `OfferingMembershipProcessor` |
| `offering_user_updated` | `handle_membership_event()` | `OfferingMembershipProcessor` |

---

## 7. Backend Plugin Discovery

### 7.1 `common/utils.py:get_backend_for_offering()` (Line 140-200)

**Purpose**: Load backend plugin via Python entry points system.

```python
def get_backend_for_offering(
    offering: Offering,
    backend_purpose: str
) -> BaseBackend:
    """Get backend instance for the specified purpose."""
```

**Key Logic**:
1. Determines backend name from offering config
2. Loads backend class via `importlib.metadata.entry_points()`
3. Instantiates backend with `backend_settings` and `backend_components`

**Call Chain**:
```
get_backend_for_offering(offering, "order_processing")  [common/utils.py:140]
  │
  ├──► backend_name = offering.order_processing_backend  # e.g., "openstack"
  │
  ├──► entry_points = importlib.metadata.entry_points(
  │      group="waldur_site_agent.backends"
  │    )
  │      └──► Returns: EntryPoints including:
  │             - "openstack" → waldur_site_agent_openstack.backends:OpenStackBackend
  │             - "slurm" → waldur_site_agent.backend.slurm:SlurmBackend
  │
  ├──► backend_ep = entry_points[backend_name]
  │      └──► e.g., entry_points["openstack"]
  │
  ├──► BackendClass = backend_ep.load()
  │      └──► Returns: OpenStackBackend class
  │
  └──► backend = BackendClass(
         backend_settings=offering.backend_settings,
         backend_components=offering.backend_components
       )
         └──► OpenStackBackend.__init__(backend_settings, backend_components)
                                        [backends.py:42]
```

### 7.2 Entry Point Registration (pyproject.toml)

**Location**: `waldur_site_agent_openstack/pyproject.toml` (Line 30-34)

```toml
[project.entry-points."waldur_site_agent.backends"]
openstack = "waldur_site_agent_openstack.backends:OpenStackBackend"

[project.entry-points."waldur_site_agent.username_management_backends"]
openstack_keystone = "waldur_site_agent_openstack.backends:OpenStackUsernameManagementBackend"
```

**How Entry Points Work**:
1. When `pip install waldur-site-agent-openstack` runs
2. pip registers entry points in package metadata
3. `importlib.metadata.entry_points()` can discover them
4. `entry_point.load()` imports the class

---

## 8. Order Processing Flow

### 8.1 `common/processors.py:OfferingOrderProcessor` (Line 45-145)

**Purpose**: Process marketplace orders (create/update/delete resources).

```python
class OfferingOrderProcessor:
    """Processes orders for an offering."""

    def __init__(self, offering: Offering, backend: BaseBackend):
        self.offering = offering
        self.backend = backend
        self.waldur_client = WaldurClient(...)
```

### 8.2 `OfferingOrderProcessor.process_single_order()` (Line 120-145)

**Purpose**: Handle a single order event.

```python
def process_single_order(self, order_data: dict) -> None:
    """Process a single order from event payload."""
```

**Key Logic**:
1. Determines order type (create/update/terminate)
2. Fetches full resource data from Waldur API
3. Calls appropriate backend method

**Call Chain (CREATE order)**:
```
process_single_order(order_data)  [common/processors.py:120]
  │
  ├──► order_type = order_data.get("type")  # "Create"
  │
  ├──► resource_uuid = order_data.get("resource_uuid")
  │
  ├──► waldur_resource = self.waldur_client.get_resource(resource_uuid)
  │      └──► HTTP GET to Waldur API → Returns WaldurResource
  │
  ├──► if order_type == "Create":
  │      │
  │      └──► self._create_resource(waldur_resource)
  │             │
  │             ├──► user_context = self._build_user_context(waldur_resource)
  │             │
  │             └──► backend_info = self.backend.create_resource(
  │                    waldur_resource, user_context
  │                  )  [BaseBackend method]
  │                    │
  │                    └──► Calls OpenStackBackend.create_resource()
  │                                               [backends.py:213]
```

**Call Chain (TERMINATE order)**:
```
process_single_order(order_data)  [common/processors.py:120]
  │
  └──► if order_type == "Terminate":
         │
         └──► self.backend.delete_resource(waldur_resource)
                │
                └──► Calls OpenStackBackend.delete_resource()
                                          [backends.py:403]
```

---

## 9. Membership Sync Flow

### 9.1 `common/processors.py:OfferingMembershipProcessor` (Line 150-250)

**Purpose**: Synchronize user memberships between Waldur and backend.

```python
class OfferingMembershipProcessor:
    """Processes membership changes for an offering."""

    def __init__(self, offering: Offering, backend: BaseBackend):
        self.offering = offering
        self.backend = backend
```

### 9.2 `OfferingMembershipProcessor.sync_single_user()` (Line 190-230)

**Purpose**: Handle a single membership event.

```python
def sync_single_user(self, event_payload: dict) -> None:
    """Sync a single user based on event."""
```

**Key Logic**:
1. Extracts user info from event
2. Determines resource backend_id
3. Calls backend add/remove methods

**Call Chain (user added)**:
```
sync_single_user(event_payload)  [common/processors.py:190]
  │
  ├──► username = event_payload.get("username")
  │
  ├──► resource_backend_id = event_payload.get("resource_backend_id")
  │
  ├──► event_type = "add" or "remove"
  │
  └──► if event_type == "add":
         │
         └──► self.backend.add_users_to_resource(
                resource_backend_id,
                {username}
              )  [BaseBackend method]
                │
                └──► Calls OpenStackBackend.add_users_to_resource()
                                          [backends.py:455]
```

---

## 10. OpenStack Plugin Execution

### 10.1 `waldur_site_agent_openstack/backends.py:OpenStackBackend.__init__()` (Line 42-79)

**Purpose**: Initialize OpenStack backend with configuration.

```python
def __init__(self, backend_settings: Dict[str, Any], backend_components: Dict[str, Dict]):
    """Initialize OpenStack backend."""
```

**Key Logic**:
1. Calls parent `BaseBackend.__init__()`
2. Creates `OpenStackConfig` from `backend_settings`
3. Initializes `KeystoneClient`
4. Wraps in `OpenStackClient` (BaseClient implementation)

**Call Chain**:
```
OpenStackBackend.__init__(backend_settings, backend_components)  [backends.py:42]
  │
  ├──► super().__init__(backend_settings, backend_components)
  │      └──► BaseBackend.__init__()  [backend/backends.py:19]
  │
  ├──► self.config = OpenStackConfig.from_backend_settings(backend_settings)
  │      │                                    [config.py:76]
  │      │
  │      └──► Returns: OpenStackConfig with:
  │             - auth_url, username, password
  │             - domain_name, project_name
  │             - default_role, create_users_if_not_exist
  │
  ├──► self.config.validate()  [config.py:110]
  │
  ├──► self.keystone_client = KeystoneClient(self.config)
  │      │                              [keystone_client.py:41]
  │      │
  │      └──► KeystoneClient._initialize_session()
  │                                    [keystone_client.py:63]
  │
  └──► self.client = OpenStackClient(self.keystone_client)
         │                              [openstack_client.py:39]
         │
         └──► OpenStackClient provides BaseClient interface
```

### 10.2 `OpenStackBackend.create_resource()` (inherited from BaseBackend)

**Note**: `create_resource()` is defined in `BaseBackend` at `backend/backends.py:213`. OpenStackBackend overrides `_create_resource_in_backend()`.

**Call Chain**:
```
OpenStackBackend.create_resource(waldur_resource, user_context)
  │  [Inherited from BaseBackend at backend/backends.py:213]
  │
  ├──► self._pre_create_resource(waldur_resource, user_context)
  │      └──► OpenStackBackend._pre_create_resource()  [backends.py:264]
  │             └──► No-op for OpenStack (Slurm-specific)
  │
  ├──► backend_resource_id = self._create_resource_in_backend(waldur_resource)
  │      │
  │      └──► OpenStackBackend._create_resource_in_backend()  [backends.py:288]
  │             │
  │             ├──► backend_id = str(waldur_resource.uuid)
  │             │
  │             ├──► project_name = sanitize_for_openstack(backend_id)
  │             │                              [utils.py:130]
  │             │
  │             ├──► existing_project = self.client.get_project(project_name)
  │             │      │
  │             │      └──► OpenStackClient.get_project()  [openstack_client.py:251]
  │             │             └──► KeystoneClient.get_project()  [keystone_client.py:137]
  │             │                    └──► self.keystone.projects.list(name=...)
  │             │                           └──► HTTP GET to Keystone API ◄──── FIRST KEYSTONE CALL
  │             │
  │             └──► if not existing_project:
  │                    project = self.client.create_project(project_name, description)
  │                    │
  │                    └──► OpenStackClient.create_project()  [openstack_client.py:273]
  │                           └──► KeystoneClient.create_project()  [keystone_client.py:186]
  │                                  └──► @retry_on_exception(max_attempts=3)
  │                                  └──► self.keystone.projects.create(...)
  │                                         └──► HTTP POST to Keystone API
  │
  ├──► waldur_limits = self._setup_resource_limits(...)
  │      └──► OpenStackBackend._collect_resource_limits()  [backends.py:381]
  │             └──► Returns ({}, {})  # Keystone doesn't manage quotas
  │
  └──► self.post_create_resource(backend_resource_info, waldur_resource, user_context)
         └──► No-op in base implementation
```

### 10.3 `OpenStackBackend.add_users_to_resource()` (Line 455-527)

**Purpose**: Add users to OpenStack project (role assignment).

```python
def add_users_to_resource(
    self, resource_backend_id: str, user_ids: set[str], **kwargs: dict
) -> set[str]:
    """Add users to OpenStack project."""
```

**Call Chain**:
```
OpenStackBackend.add_users_to_resource(resource_backend_id, user_ids)  [backends.py:455]
  │
  ├──► validate_backend_id(resource_backend_id, "waldur_managed_project")
  │                              [utils.py:167]
  │
  ├──► project_name = sanitize_for_openstack(resource_backend_id)
  │                              [utils.py:130]
  │
  ├──► existing_resource = self.client.get_resource(project_name)
  │      │
  │      └──► OpenStackClient.get_resource()  [openstack_client.py:151]
  │             └──► KeystoneClient.get_project()  [keystone_client.py:137]
  │                    └──► HTTP GET to Keystone API
  │
  └──► for user_id in user_ids:
         │
         └──► result = self.client.create_association(
                username=username,
                resource_id=project_name
              )
                │
                └──► OpenStackClient.create_association()  [openstack_client.py:503]
                       │
                       ├──► project = self.keystone.get_project(resource_id)
                       │      └──► HTTP GET to Keystone API
                       │
                       ├──► user = self.keystone.ensure_user(username)
                       │      │
                       │      └──► KeystoneClient.ensure_user()  [keystone_client.py:257]
                       │             │
                       │             ├──► user = self.get_user(username)
                       │             │      └──► HTTP GET to Keystone API
                       │             │
                       │             └──► if not user:
                       │                    self.keystone.users.create(...)
                       │                    └──► HTTP POST to Keystone API
                       │
                       └──► self.keystone.assign_role(user, project, role_name)
                              │
                              └──► KeystoneClient.assign_role()  [keystone_client.py:326]
                                     │
                                     ├──► @retry_on_exception(max_attempts=3)
                                     │
                                     ├──► role = self.ensure_role(role_name)
                                     │      └──► HTTP GET/POST to Keystone API
                                     │
                                     └──► self.keystone.roles.grant(...)
                                            └──► HTTP PUT to Keystone API
```

---

## 11. Keystone API Calls

### 11.1 `keystone_client.py:KeystoneClient._initialize_session()` (Line 63-79)

**Purpose**: Create authenticated Keystone session.

```python
def _initialize_session(self):
    """Initialize Keystone session and client."""
```

**Call Chain**:
```
KeystoneClient._initialize_session()  [keystone_client.py:63]
  │
  ├──► auth = v3.Password(
  │      auth_url=self.config.auth_url,
  │      username=self.config.username,
  │      password=self.config.password,
  │      project_name=self.config.project_name,
  │      user_domain_name=self.config.user_domain_name,
  │      project_domain_name=self.config.project_domain_name
  │    )
  │      └──► keystoneclient.auth.identity.v3.Password
  │
  ├──► self._session = session.Session(auth=auth, verify=self.config.verify_ssl)
  │      └──► keystoneclient.session.Session
  │
  └──► self._keystone = keystone_client.Client(
         session=self._session,
         interface=self.config.interface,
         region_name=self.config.region_name
       )
         └──► keystoneclient.v3.client.Client
```

### 11.2 Actual HTTP Requests to Keystone

**Authentication Flow** (happens on first API call):
```
Session.get_token()
  │
  └──► HTTP POST to {auth_url}/auth/tokens
         │
         ├──► Request Body:
         │    {
         │      "auth": {
         │        "identity": {
         │          "methods": ["password"],
         │          "password": {
         │            "user": {
         │              "name": "admin",
         │              "domain": {"name": "Default"},
         │              "password": "***"
         │            }
         │          }
         │        },
         │        "scope": {
         │          "project": {
         │            "name": "admin",
         │            "domain": {"name": "Default"}
         │          }
         │        }
         │      }
         │    }
         │
         └──► Response:
              - Header: X-Subject-Token (the auth token)
              - Body: Service catalog, user info
```

**Project Operations**:
```
# List projects
HTTP GET {auth_url}/projects?name={project_name}&domain_id={domain_id}
Headers: X-Auth-Token: {token}

# Create project
HTTP POST {auth_url}/projects
Headers: X-Auth-Token: {token}
Body: {"project": {"name": "...", "domain_id": "...", "enabled": true}}

# Delete project
HTTP DELETE {auth_url}/projects/{project_id}
Headers: X-Auth-Token: {token}
```

**User Operations**:
```
# List users
HTTP GET {auth_url}/users?name={username}&domain_id={domain_id}
Headers: X-Auth-Token: {token}

# Create user
HTTP POST {auth_url}/users
Headers: X-Auth-Token: {token}
Body: {"user": {"name": "...", "email": "...", "domain_id": "...", "enabled": true}}
```

**Role Assignment**:
```
# Grant role to user on project
HTTP PUT {auth_url}/projects/{project_id}/users/{user_id}/roles/{role_id}
Headers: X-Auth-Token: {token}

# Revoke role
HTTP DELETE {auth_url}/projects/{project_id}/users/{user_id}/roles/{role_id}
Headers: X-Auth-Token: {token}
```

---

## 12. Retry & Error Handling

### 12.1 `waldur_site_agent_openstack/utils.py:retry_on_exception()` (Line 68-127)

**Purpose**: Decorator for automatic retry with exponential backoff.

```python
def retry_on_exception(
    max_attempts: int = 3,
    base_delay: float = 1.0,
    max_delay: float = 60.0,
    exponential_base: float = 2.0,
    exceptions: tuple = (Exception,),
) -> Callable:
    """Decorator to retry a function on exception with exponential backoff."""
```

**Exponential Backoff Logic**:
```python
# Inside the decorator wrapper:
for attempt in range(1, max_attempts + 1):
    try:
        return func(*args, **kwargs)
    except exceptions as e:
        if attempt == max_attempts:
            logger.error(f"Failed after {max_attempts} attempts: {e}")
            raise

        # Calculate delay: base_delay * (exponential_base ^ (attempt-1))
        # Attempt 1: 1.0 * (2^0) = 1.0 seconds
        # Attempt 2: 1.0 * (2^1) = 2.0 seconds
        # Attempt 3: 1.0 * (2^2) = 4.0 seconds
        delay = min(base_delay * (exponential_base ** (attempt - 1)), max_delay)

        logger.warning(f"Attempt {attempt}/{max_attempts} failed: {e}. Retrying in {delay}s...")
        time.sleep(delay)
```

### 12.2 Methods Using @retry_on_exception

| Method | Location | max_attempts | base_delay |
|--------|----------|--------------|------------|
| `get_token()` | keystone_client.py:93 | 3 | 1.0s |
| `create_project()` | keystone_client.py:186 | 3 | 1.0s |
| `ensure_user()` | keystone_client.py:257 | 3 | 1.0s |
| `assign_role()` | keystone_client.py:326 | 3 | 1.0s |

### 12.3 Error Propagation Chain

```
Keystone API Error (HTTP 4xx/5xx)
  │
  └──► keystoneclient raises exception
         │
         └──► KeystoneClient method catches and wraps
                │
                └──► Raises KeystoneClientError
                       │
                       └──► OpenStackClient catches and wraps
                              │
                              └──► Raises KeystoneClientError
                                     │
                                     └──► OpenStackBackend catches and wraps
                                            │
                                            └──► Raises BackendError
                                                   │
                                                   └──► Processor catches
                                                          │
                                                          └──► Logs error
                                                          └──► Reports to Waldur API
```

### 12.4 `format_openstack_error()` (utils.py:193-216)

**Purpose**: Format OpenStack exceptions for logging.

```python
def format_openstack_error(exception: Exception) -> str:
    """Format an OpenStack exception for logging."""
    error_msg = str(exception)

    # Extract HTTP status code if present
    if hasattr(exception, 'http_status'):
        status_code = getattr(exception, 'http_status')
        error_msg = f"[HTTP {status_code}] {error_msg}"

    # Extract details if present
    if hasattr(exception, 'details'):
        details = getattr(exception, 'details')
        if details:
            error_msg = f"\nERROR MESSAGE{error_msg}\nDETAILS: {details}"

    return error_msg
```

---

## Complete Flow Example: User Added Event

Here's the complete flow when a user is added to an offering:

```
1. STOMP MESSAGE RECEIVED
   └──► EventSubscriptionManager.on_message(frame)
          frame.body = {"event_type": "offering_user_added", "payload": {...}}

2. EVENT DISPATCH
   └──► on_message_callback("offering_user_added", payload, offering, config)
          └──► handle_membership_event(payload, offering, config)

3. BACKEND LOADING
   └──► get_backend_for_offering(offering, "membership_sync")
          └──► entry_points["openstack"].load()
                 └──► OpenStackBackend(backend_settings, backend_components)
                        └──► KeystoneClient(config)
                               └──► _initialize_session()
                                      └──► HTTP POST /auth/tokens (authentication)

4. PROCESSOR CREATION
   └──► OfferingMembershipProcessor(offering, backend)

5. USER SYNC
   └──► processor.sync_single_user(payload)
          └──► backend.add_users_to_resource(resource_backend_id, {username})

6. OPENSTACK OPERATIONS
   └──► OpenStackBackend.add_users_to_resource()
          │
          ├──► self.client.get_resource(project_name)
          │      └──► HTTP GET /projects?name=...
          │
          └──► self.client.create_association(username, project_name)
                 │
                 ├──► self.keystone.ensure_user(username)
                 │      ├──► HTTP GET /users?name=...
                 │      └──► HTTP POST /users (if not exists)
                 │
                 └──► self.keystone.assign_role(user, project, "_member_")
                        ├──► HTTP GET /roles?name=_member_
                        └──► HTTP PUT /projects/{id}/users/{id}/roles/{id}

7. RESULT
   └──► Returns set of successfully added usernames
```

---

## File Reference Summary

| File | Purpose |
|------|---------|
| `waldur_site_agent/main.py` | CLI entry point |
| `waldur_site_agent/event_processing/main.py` | Event processor initialization |
| `waldur_site_agent/event_processing/utils.py` | STOMP consumer setup |
| `waldur_site_agent/event_processing/event_subscription_manager.py` | WebSocket/STOMP management |
| `waldur_site_agent/event_processing/handlers.py` | Event dispatch and handling |
| `waldur_site_agent/common/utils.py` | Configuration and backend loading |
| `waldur_site_agent/common/structures.py` | Data classes (Offering, etc.) |
| `waldur_site_agent/common/processors.py` | Order and membership processors |
| `waldur_site_agent/backend/backends.py` | BaseBackend abstract class |
| `waldur_site_agent/backend/clients.py` | BaseClient abstract class |
| `waldur_site_agent_openstack/backends.py` | OpenStackBackend implementation |
| `waldur_site_agent_openstack/openstack_client.py` | OpenStackClient (BaseClient impl) |
| `waldur_site_agent_openstack/keystone_client.py` | KeystoneClient (Keystone API wrapper) |
| `waldur_site_agent_openstack/config.py` | OpenStackConfig dataclass |
| `waldur_site_agent_openstack/utils.py` | Retry decorator, sanitization |

---

## Appendix: Key Classes Hierarchy

```
BaseBackend (abstract)                    BaseClient (abstract)
├── backend_settings: dict                ├── list_resources()
├── backend_components: dict              ├── get_resource()
├── client: BaseClient                    ├── create_resource()
│                                         ├── delete_resource()
├── ping()                                ├── get_association()
├── diagnostics()                         ├── create_association()
├── create_resource()                     └── delete_association()
├── delete_resource()                           │
├── add_users_to_resource()                     │
├── remove_users_from_resource()                │
└── _create_resource_in_backend() (abstract)    │
        │                                       │
        ▼                                       ▼
OpenStackBackend                         OpenStackClient
├── config: OpenStackConfig              ├── keystone: KeystoneClient
├── keystone_client: KeystoneClient      │
├── client: OpenStackClient              ├── ping()
│                                        ├── get_resource()
├── _create_resource_in_backend()        ├── create_project()
├── add_users_to_resource()              ├── create_association()
└── remove_users_from_resource()         └── delete_association()
                                                │
                                                ▼
                                         KeystoneClient
                                         ├── config: OpenStackConfig
                                         ├── _keystone: keystoneclient.v3.Client
                                         ├── _session: keystoneclient.Session
                                         │
                                         ├── get_token()
                                         ├── get_project()
                                         ├── create_project()
                                         ├── ensure_user()
                                         ├── assign_role()
                                         └── revoke_role()
                                                │
                                                ▼
                                         keystoneclient.v3.client.Client
                                         (Official OpenStack SDK)
                                                │
                                                ▼
                                         HTTP Requests to Keystone API
```
