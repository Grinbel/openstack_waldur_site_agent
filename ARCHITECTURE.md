# ARCHITECTURE — `waldur-site-agent-openstack`

> **Audience.** The plugin author (and future maintainers) who want to understand *why* the system is shaped this way, not just *what* it does. Every non-obvious choice has a **Why** callout.
>
> **Status.** v1 — first authoritative reference. Replaces the older analyses under `docs/` (historical, do not trust against current code).
>
> **Verified against.**
> - `waldur-site-agent` upstream (editable install) at `/opt/waldur-agent/work/waldur-site-agent/`, version **1.0.1rc11**.
> - Plugin at `/opt/waldur-agent/work/owsa-agent/` as of commit `a5ed963`.
> - Sibling plugins in `plugins/` (slurm, opennebula, harbor, …) — same `BaseBackend` contract.

---

## 1. The system in one paragraph

Waldur is a **marketplace and identity source of truth**. This plugin is a **backend adapter** consumed by the **waldur-site-agent** — a long-running process that sits *next to* an OpenStack deployment, receives events from Waldur, and translates them into Keystone / Nova / Cinder / Swift API calls. The agent does not receive objects; it receives **announcements** (`{resource_uuid: "…"}`) and pulls the current state from Waldur's REST API before acting. State transitions are driven **by Waldur** (order state machine); the agent executes the transition on the backend and reports the result.

```
┌───────────────────────┐      ┌───────────────────────────────────────┐      ┌────────────────────┐
│    Waldur (remote)    │      │        waldur-site-agent (local)      │      │  OpenStack (local) │
│                       │      │                                       │      │                    │
│  ┌─────────────────┐  │ ◄──► │  ┌─────────────────────────────────┐  │      │  ┌──────────────┐  │
│  │   Marketplace   │  │ REST │  │  event_processing/  polling_    │  │      │  │   Keystone   │  │
│  │   Orders        │  │      │  │  (STOMP)            processing/ │  │ ◄──► │  │   Nova       │  │
│  │   Projects/Users│  │      │  └─────────────────────────────────┘  │      │  │   Cinder     │  │
│  │   Offerings     │  │      │          ▲                            │      │  │   Swift      │  │
│  └─────────────────┘  │      │          │ plugin seam (BaseBackend)  │      │  └──────────────┘  │
│  ┌─────────────────┐  │ STOMP│  ┌───────┴───────────────────────┐    │      │                    │
│  │   RabbitMQ /    │──┼──────┼►│  waldur-site-agent-openstack   │    │      │                    │
│  │   web_stomp     │  │      │  │  OpenStackBackend + Client    │────┼─────►│                    │
│  └─────────────────┘  │      │  └───────────────────────────────┘    │      │                    │
└───────────────────────┘      └───────────────────────────────────────┘      └────────────────────┘
```

Key separations:

- **Waldur** owns marketplace, order state, user↔project team, offering config. It also *emits events* and answers REST queries.
- **Site-agent** (generic) owns STOMP subscription, event dispatch, retry, reconciliation, and the plugin-discovery layer.
- **This plugin** owns OpenStack semantics: how a "resource" maps to a Keystone project, how quotas are set across Nova/Cinder/Swift, how users get Keystone accounts.

**Why the split?** Waldur must never hold OpenStack admin credentials — the blast radius is unacceptable. The site-agent runs in the OpenStack operator's own zone, holding creds locally, and talks to Waldur over mutually-authenticated REST + STOMP only.

---

## 2. Agent modes — what's actually running

The agent has **four modes**, selected at startup via `--mode`. Think of them as four different main loops that share the same plugin and the same `BaseBackend` methods, but with different scheduling strategies.

| Mode | Where | Trigger | Primary use |
|---|---|---|---|
| `event_process` | `event_processing/main.py` | STOMP frames + tick loop | **Real-time** — the one you want. Subscribes to events and reacts. |
| `order_process` | `polling_processing/agent_order_process.py` | polled interval | Fallback: polls Waldur for PENDING orders. |
| `membership_sync` | `polling_processing/agent_membership_sync.py` | polled interval | Fallback: full membership reconciliation. |
| `report` | `polling_processing/agent_report.py` | polled interval | Push usage reports to Waldur. |

`event_process` is the headline feature: you get sub-second reaction to marketplace actions. The polling modes exist as fallbacks for deployments that can't use STOMP, or as a coarser reconciliation safety net.

**Why keep polling modes at all?** Three reasons:
1. STOMP adds a deployment dependency (RabbitMQ with `rabbitmq_web_stomp`, reachable from the operator's zone). Some sites can't.
2. Reconciliation — if a STOMP frame is lost (disconnect, broker outage), polling catches the drift.
3. Report mode is inherently batch-oriented (send usage once per billing window), so tying it to events is wrong.

`event_process` itself *internally* uses a hybrid pattern that combines all three strategies — see §4.

---

## 3. The resource model — plugin's view of OpenStack

Waldur's core abstraction is a **"marketplace resource"**. In Waldur it's identified by a `resource_uuid` and lives under a project, under a customer, under an offering. Each plugin decides what a resource *means* in its backend:

| Plugin | "Resource" = |
|---|---|
| **openstack** (this) | A **Keystone project** (tenant). |
| slurm | A SLURM account. |
| opennebula | A VDC (+ optionally a VM inside it). |
| harbor | A container-registry project. |

**OpenStack is the simplest case**: one Waldur resource ↔ one Keystone project. No sub-allocations, no hierarchy. This is why the plugin doesn't override much of `BaseBackend.create_resource` — the default flow already fits.

The corollary: **quotas, users, networking, storage** are all *inside* the Keystone project, not separate Waldur resources. The plugin reaches into Nova, Cinder, and Swift from the same `OpenStackClient` to set per-project quotas (§6).

**Why flat, not hierarchical?** Because OpenStack's hierarchy (`domain → project → user`) *already* maps cleanly onto `offering → resource → user`. Forcing a Waldur-level sub-allocation layer would duplicate what Keystone provides natively.

---

## 4. The `event_process` main loop — hybrid by design

This is the most architecturally interesting part of the agent and the one worth understanding in detail.

```
              ┌──────────────────────────── startup ─────────────────────────────┐
              │                                                                  │
              │  1. init_configuration()                                         │
              │     → reads YAML + env                                           │
              │                                                                  │
              │  2. run_initial_offering_processing(offerings)                   │
              │     → bulk sync at start: process_offering() per offering        │
              │     → calls order_processor + membership_processor               │
              │                                                                  │
              │  3. start_stomp_consumers(offerings)                             │
              │     → register AgentIdentity, EventSubscription, Queue per       │
              │       (offering, object_type) — up to 7 STOMP connections        │
              │     → each connection has its own thread + reconnect loop       │
              │                                                                  │
              └──────────────────────────────────────────────────────────────────┘
                                                │
                                                ▼
              ┌──────────────────────── tick loop (every 60s) ────────────────────┐
              │                                                                  │
              │  while True:                                                     │
              │      every 30 min → send_agent_health_checks()                   │
              │      every RECONCILIATION_PERIOD →                               │
              │          run_periodic_username_reconciliation()                  │
              │      touch_heartbeat()                                           │
              │      sleep(60)                                                   │
              │                                                                  │
              │  (STOMP frames arrive on consumer threads — not shown here)      │
              │                                                                  │
              └──────────────────────────────────────────────────────────────────┘
```

So at any instant, **three concurrent mechanisms** are moving state:

### 4.1 STOMP deltas (primary)

STOMP frames arrive on the consumer threads. Each frame carries a compact message (UUIDs + a few enums). The handler parses it, dispatches to a processor, which fetches full state from Waldur REST and executes on the backend.

### 4.2 Initial bulk sync (correctness)

Called once at startup before STOMP subscription. Runs `process_offering()` on both processors: picks up anything that accumulated while the agent was down, and reconciles state that may have drifted.

### 4.3 Periodic reconciliation (safety net)

Every `RECONCILIATION_INTERVAL` (env var, default 24h), `run_periodic_username_reconciliation()` calls `backend.sync_offering_user_usernames()`. Narrower than a full bulk sync — only catches missed username-set events.

**Why all three?**

| Alone | Fails when… |
|---|---|
| STOMP only | Broker outage, transient disconnect, missed frame. |
| Bulk only | Can't react in real-time; every change waits for next poll cycle. |
| Reconciliation only | Same as bulk + narrower scope. |

Combined: real-time under normal load, self-healing on transient loss, bounded convergence time (≤ reconciliation interval) even in worst case. This is the classic **"events for latency, polls for correctness"** pattern.

---

## 5. Anatomy of a STOMP event — the "announce-then-fetch" pattern

This is the single most important architectural pattern in the agent. Understanding it reframes everything else.

### 5.1 The message is a pointer, not a payload

STOMP frames carry minimal data:

```python
# waldur_site_agent/event_processing/structures.py
class ResourceMessage(TypedDict):
    resource_uuid: str           # that's it.

class OrderMessage(TypedDict):
    order_uuid: str
    order_state: str             # one enum to allow terminal-state skip

class UserRoleMessage(TypedDict):
    user_uuid: str | None        # None = "resync the whole project"
    user_username: str | None
    project_uuid: str
    project_name: str
    role_name: str
    granted: bool | None
```

The handler deserializes the UUID(s), then makes a **fresh REST call** to Waldur to fetch the current state of the referenced object:

```python
# handlers.on_resource_message_stomp  →  processor.process_resource_by_uuid  →
waldur_resource = marketplace_provider_resources_retrieve.sync(
    uuid=resource_uuid, client=self.waldur_rest_client
)
```

**Why this design?**

1. **Event size stays small** — the broker doesn't ship full resource JSON (which can be several KB with limits, backend_metadata, plugin_options).
2. **State is always fresh at processing time** — if the event was delayed or retried, the agent still acts on the *current* state, not a snapshot from emission time. This sidesteps a whole class of stale-state bugs.
3. **Idempotent by construction** — replaying the same event just re-fetches and re-applies. If the backend is already in the target state, the operation is a no-op.
4. **Event emitter is simple** — Waldur doesn't need to serialize the object graph into the event; it just announces "something changed on X."

Trade-off: every event = at least 1 extra REST roundtrip. For this system's message volume (~orders per hour, not per second), that's fine.

### 5.2 The dispatch map

Each observable object type has one handler and one (usually) processor:

| `ObservableObjectTypeEnum` | Handler (`event_processing/handlers.py`) | Processor | Primary method |
|---|---|---|---|
| `ORDER` | `on_order_message_stomp` | `OfferingOrderProcessor` | `process_order_with_retries` |
| `USER_ROLE` | `on_user_role_message_stomp` | `OfferingMembershipProcessor` | `process_user_role_changed` / `process_project_user_sync` |
| `RESOURCE` | `on_resource_message_stomp` | `OfferingMembershipProcessor` | `process_resource_by_uuid` |
| `SERVICE_ACCOUNT` / `COURSE_ACCOUNT` | `on_account_message_stomp` | `OfferingMembershipProcessor` | `process_account_creation` / `_removal` |
| `OFFERING_USER` | `on_offering_user_message_stomp` | *(direct backend dispatch)* | `update_user_attributes` / `add_user` |
| `IMPORTABLE_RESOURCES` | `on_importable_resources_message_stomp` | `OfferingImportableResourcesProcessor` | `process_request` |
| `RESOURCE_PERIODIC_LIMITS` | `on_resource_periodic_limits_update_stomp` | *(direct backend dispatch)* | `apply_periodic_settings` |

Which of these the agent actually subscribes to depends on the offering's flags — `_determine_observable_object_types()` builds the list:

- `ORDER` ← if the offering has an `order_processing_backend`
- The whole membership cluster (`USER_ROLE`, `RESOURCE`, `SERVICE_ACCOUNT`, `COURSE_ACCOUNT`, `OFFERING_USER`) ← if `membership_sync_backend`
- `IMPORTABLE_RESOURCES` ← if `resource_import_enabled`
- `RESOURCE_PERIODIC_LIMITS` ← if backend-settings flag

This means a fully-featured offering opens **up to 7 STOMP connections**, each with its own queue and reconnect loop.

---

## 6. Flow A — "I asked Waldur for a new OpenStack tenant"

The happy path for creating a Keystone project via a marketplace order. This is the flow you exercise when you click "Order" on an OpenStack offering in Waldur's UI.

```
     Waldur                   STOMP                site-agent                    OpenStack
       │                         │                      │                            │
   1.  │  user submits order     │                      │                            │
       │  → OrderState.CREATED   │                      │                            │
       │                         │                      │                            │
   2.  │──── OrderMessage ──────►│                      │                            │
       │   {order_uuid, state}   │                      │                            │
       │                         │─────── frame ───────►│ on_order_message_stomp     │
       │                         │                      │                            │
   3.  │                         │                      │ processor = OfferingOrder- │
       │                         │                      │             Processor      │
       │                         │                      │ backend = OpenStackBackend │
       │                         │                      │                            │
   4.  │◄─ GET /marketplace-orders/{uuid} (announce-then-fetch)                      │
       │─────── OrderDetails ────────────────────────────►                            │
       │                         │                      │                            │
   5.  │                         │                      │ process_order():           │
       │                         │                      │   if PENDING_PROVIDER →    │
       │                         │                      │     evaluate_pending_order │
       │◄── approve_by_provider ─────────────────────────│     (backend hook)         │
       │   → state = EXECUTING   │                      │                            │
       │                         │                      │                            │
   6.  │                         │                      │ if type == CREATE →        │
       │                         │                      │   _process_create_order(): │
       │                         │                      │     backend.create_resource│
       │                         │                      │       ↓                    │
       │                         │                      │   OpenStackBackend:        │
       │                         │                      │   _pre_create_resource     │
       │                         │                      │   client.create_project ───┼─► keystone.create_project
       │                         │                      │   client.set_resource_     │
       │                         │                      │     limits     ────────────┼─► nova.update_quota_set
       │                         │                      │                            │  cinder.update_quota_set
       │                         │                      │                            │  swift.post_account
       │                         │                      │                            │
   7.  │◄─── PATCH /orders/{uuid}/set-state-done ─────────                             │
       │                         │                      │                            │
```

Key observations to internalize:

1. **State transitions come from Waldur**. The agent doesn't decide "the order is done" — it calls `set-state-done` and Waldur records the transition. If Waldur rejects (e.g. race with a cancel), the agent handles the unexpected status.
2. **Approval is a plugin hook**. `backend.evaluate_pending_order()` returns ACCEPT/REJECT/PENDING. Our plugin currently uses the default (auto-accept), but it's the extension point for capacity gating, quota checks, etc.
3. **Retry is application-level**. `process_order_with_retries(retry_count=10, delay=5)` wraps a single order. On `UnexpectedStatus` the order is re-fetched and re-tried. On other exceptions the order is marked ERRED.
4. **Idempotency via terminal state**. The handler skips messages where `order_state in [DONE, ERRED, PENDING_CONSUMER]` — replaying a completed order event is a no-op.

---

## 7. Flow B — user membership: delta + cascade + reconciliation

This is where it gets interesting, and where most beginners' mental models break. There isn't *one* event that "adds a user to a project" — there are several, and they interact.

### 7.1 The three user-related STOMP streams

1. **`USER_ROLE`** — fires when Waldur's project team changes (user role granted/revoked).
2. **`OFFERING_USER`** — fires when the offering-user object changes (user gets or loses a per-offering identity, gets attributes, gets a generated username).
3. **`RESOURCE`** — fires when a resource changes (re-pull membership to keep it in sync).

Plus the bulk path: `process_project_user_sync(project_uuid)` — triggered either by a `USER_ROLE` event with no `user_uuid` (Waldur says "re-sync this whole project") or by the startup bulk sync.

### 7.2 The cascade

Consider: "user Alice is added to project P." The real sequence:

```
Waldur admin grants Alice role in project P
         │
         ▼
  USER_ROLE event  {user_uuid: Alice, project_uuid: P, granted: true}
         │
         ▼
  on_user_role_message_stomp
         │
         ▼
  processor.process_user_role_changed(Alice, P, granted=True)
         │
         ├─► fetch offering_users(user=Alice, offering=this)
         │     │
         │     └─► if offering_user has no username yet:
         │           _update_offering_users()  ──► generates username via
         │                                          OpenStackUsernameManagementBackend
         │                                          (our plugin's side channel)
         │                                          │
         │                                          └─► this triggers another event:
         │                                              OFFERING_USER  {action: "username_set",
         │                                                              resource_backend_ids: [...]}
         │                                              │
         │                                              └─► handlers._add_user_to_resources(...)
         │                                                   fetches resources by backend_id,
         │                                                   calls backend.add_user for each
         │
         └─► for each resource in project P:
               pull_resources([resource])
               backend.add_user(resource, username)
                 │
                 └─► OpenStackBackend.add_user (inherits from BaseBackend.add_users_to_resource)
                     → client.add_user_to_resource
                       → keystone.create_user (if missing)
                       → keystone.role_assignments.create
```

So one admin action triggers:
- 1 `USER_ROLE` event → delta path (N resources in project P touched).
- Possibly 1 `OFFERING_USER` event → fan-out path (M resources where Alice should gain access).
- Possibly 1 `RESOURCE` event if the resource state changes as a result.

N and M can overlap, which is why every path is **idempotent**: `add_user` checks if the user exists, if the role is assigned; `create_user` catches `ConflictException` and logs `already_exists`.

**Why this many paths?**

Because Waldur's data model separates three concerns:
- **`User`** = global Waldur identity.
- **`ProjectPermission`** = user × project × role (the membership).
- **`OfferingUser`** = user × offering × username (the per-backend identity).

Backends (like ours) only care about the third — the per-offering username. But a `USER_ROLE` change might arrive *before* the offering user has a username (new user, first time being granted access to an OpenStack offering). The processor handles this by **triggering username generation synchronously**, then proceeds.

The OFFERING_USER `username_set` fan-out catches a different case: an existing user who had no username *for this offering*, now gets one, and needs to be back-filled into all resources where they should already have access.

### 7.3 The reconciliation safety net

`run_periodic_username_reconciliation()` calls `backend.sync_offering_user_usernames(offering.uuid, waldur_rest_client)`. This is narrower than a full membership sync — it only fixes username drift, which is the most common silent failure (the user was created but their offering_user.username wasn't updated due to a lost event).

Full membership drift is caught by the initial bulk sync on restart, which pulls every resource in the offering and reconciles users end-to-end.

---

## 8. The registration hierarchy on Waldur's side

When the agent starts, it doesn't just "subscribe to events" — it establishes a **five-level registration** with Waldur that lets Waldur track who's listening and what they can do.

```
  AgentIdentity           "agent-{offering.uuid}"
    ├── EventSubscription  observable_object_type = ORDER
    │     └── Queue         rabbitmq://.../agent-<uuid>-ORDER
    ├── EventSubscription  observable_object_type = USER_ROLE
    │     └── Queue         rabbitmq://.../agent-<uuid>-USER_ROLE
    │  (… one EventSubscription + Queue per object type …)
    │
    └── AgentService        mode = "event_process"
          └── AgentProcessor backend_type = "openstack"
                              backend_version = "0.2.0"
```

- **AgentIdentity** — one per offering, per site-agent instance. Acts as the stable handle Waldur uses to address this agent.
- **EventSubscription** — one per observable object type. Tells Waldur "route me events of type X."
- **Queue** — the actual RabbitMQ queue backing the subscription. Attributes (TTL, overflow) are set at creation and cannot be changed by re-subscribing — that's why the listener uses `/amq/queue/<name>` rather than `/queue/<name>` (see `event_processing/listener.py:181`: the latter would attempt to redeclare and fail with `PRECONDITION_FAILED`).
- **AgentService** — one per mode (`event_process`, `order_process`, …) — tells Waldur what the agent is currently doing.
- **AgentProcessor** — one per backend type per service — tells Waldur which plugin is handling which backend.

The 30-min `send_agent_health_checks()` call is Waldur's liveness signal — it's just a `marketplace_orders_list.sync(offering_uuid=…)`, but the server records the call as activity.

**Why five levels?** Because Waldur is multi-agent, multi-offering, multi-backend. A single Waldur can be served by dozens of site-agents running different plugins on different clouds, each handling multiple offerings, each offering routing multiple event types. The hierarchy makes "which agent is subscribed to what for which offering" queryable from Waldur's admin UI.

---

## 9. STOMP plumbing — small code, big design decisions

The listener (`event_processing/listener.py`) is 240 lines but packs several critical choices. Skim the module's docstring — it's a reference-grade piece of writing.

1. **One STOMP connection per (offering × object_type)**. No multiplexing. Gives clean isolation: one misbehaving subscription can't block another.

2. **`ack="auto"`** on subscribe. The broker ACKs as soon as the agent receives the frame — **before processing**. This means:
   - If the agent crashes mid-processing, the message is gone. No redelivery from STOMP.
   - All retry is **application-level** (the `process_order_with_retries` loop, reconciliation, bulk sync). STOMP is fire-and-forget at the transport layer.
   - **Why?** Because reliable-delivery semantics across a long-running agent + a potentially-slow backend is a nightmare of edge cases. Idempotent processing + periodic reconciliation is a cleaner design.

3. **Reconnection is application-level, not transport-level**. stomp.py's transport has its own retry loop with linear backoff. The listener disables it (`reconnect_attempts_max=1`) and runs its own loop with exponential backoff + jitter (`connect_to_stomp_server`, `_calculate_backoff`). **Why?** Two retry loops interleave unpredictably.

4. **Heartbeats set on the constructor, not the CONNECT frame**. stomp.py's `HeartbeatListener` only starts if `heartbeats=(10000, 10000)` is passed to `WSStompConnection(...)`. If set only in the CONNECT headers, the listener never starts, and RabbitMQ disconnects every ~30s. **Why flag this?** Because it's the class of bug that takes half a day to find, and the listener docstring flags it explicitly.

5. **`/amq/queue/<name>` not `/queue/<name>`**. The first subscribes to a pre-existing queue; the second attempts to declare one. If queue parameters (TTL, overflow) don't match, declaration fails with `PRECONDITION_FAILED` — so use the explicit subscribe form.

These are all "small details that turned out to matter." They're what separates a **demo** STOMP integration from a production-capable one.

---

## 10. The `BaseBackend` contract — what a plugin is

`waldur_site_agent.backend.backends.BaseBackend` is where the plugin seam lives. It's a 1000-line abstract class. Don't panic: most methods have sensible defaults and only a handful are required.

### 10.1 Required (abstract) methods

| Method | Purpose | Our plugin |
|---|---|---|
| `ping(raise_exception)` | Cheap liveness check. | `client.authorize()` |
| `diagnostics()` | Deeper check (resolvable domain, role, etc.). | 3-check flow: connectivity, domain, role |
| `list_components()` | Which resource components this backend exposes. | Keys of `backend_components` YAML |
| `_get_usage_report(ids)` | Pull usage per resource. | Empty stub (see `usage_collector.py`) |
| `downscale_resource(id)` | Reduce resource footprint. | Disable Keystone project |
| `pause_resource(id)` | Same as downscale for us. | Disable project |
| `restore_resource(id)` | Reverse of the above. | Enable project |
| `get_resource_metadata(id)` | Metadata pulled back to Waldur. | `{project_id, name, enabled, domain}` |
| `_pre_create_resource(wr, ctx)` | Hook before `_create_backend_resource`. | No-op (flat model) |
| `_collect_resource_limits(wr)` | Translate Waldur limits → backend units. | Uses `unit_factor` from `backend_components` |

### 10.2 Inherited (can be overridden) methods

The base class provides a default implementation for everything else: `create_resource`, `delete_resource`, `add_user`, `remove_user`, `pull_resources`, `list_resources`, quota sync, etc. Our plugin overrides a few for OpenStack specifics (soft-delete as decommission, `create_user_homedirs` no-op).

### 10.3 Extension hooks (opt-in)

- `setup_target_event_subscriptions(offering, ua, proxy) -> list[StompConsumer]` — lets a backend *register additional* STOMP subscriptions (e.g. Waldur-federation subscribes to a remote Waldur). Returns `[]` by default. We don't use it.
- `evaluate_pending_order(order, client) -> PendingOrderDecision` — gate on capacity/quota/whatever. We accept by default; this is where capacity admission control would live.
- `update_user_attributes(username, attrs)` — receives attribute-update events from Waldur. Our plugin doesn't implement it (we don't push attributes back into Keystone).
- `apply_periodic_settings(backend_id, settings)` — receives periodic-limits events. SLURM-specific (the enum exists for them); our plugin doesn't implement it.

### 10.4 Plugin discovery

Registered via entry points in `pyproject.toml`:

```toml
[project.entry-points."waldur_site_agent.backends"]
openstack = "waldur_site_agent_openstack.backends:OpenStackBackend"

[project.entry-points."waldur_site_agent.username_management_backends"]
openstack = "waldur_site_agent_openstack.backends:OpenStackUsernameManagementBackend"
```

The site-agent resolves these via `importlib.metadata.entry_points(...)` and instantiates on demand. This is the only glue between plugin and agent — no registration calls in code.

**Why entry points, not imports?** Because a single agent binary can host any subset of plugins. Entry points let deployers install only what they need (`pip install waldur-site-agent-openstack`) without touching the agent source.

---

## 11. Plugin internals — the two-layer structure

Our plugin has five Python modules. It follows the **backend-over-client** pattern used by every sibling plugin:

```
   ┌───────────────────────────────────────────┐
   │  OpenStackBackend        (backends.py)    │  ← waldur-site-agent calls this
   │    - implements BaseBackend contract      │
   │    - decides WHEN to act (orchestration)  │
   └───────────────────────────────────────────┘
                        │
                        ▼
   ┌───────────────────────────────────────────┐
   │  OpenStackClient       (openstack_client.py) │  ← thin SDK wrapper
   │    - wraps openstacksdk.Connection         │
   │    - decides HOW to act (one Keystone /     │
   │      Nova / Cinder call per method)         │
   └───────────────────────────────────────────┘
                        │
                        ▼
               openstacksdk.Connection → Keystone / Nova / Cinder / Swift
```

| Module | Role |
|---|---|
| `backends.py` | `OpenStackBackend` + `OpenStackUsernameManagementBackend`. The plugin's two entry-point classes. Orchestration only — delegates everything OpenStack-specific to the client. |
| `openstack_client.py` | `OpenStackClient`. Thin wrapper around `openstack.connect()`. One method per Keystone/Nova/Cinder/Swift operation. This is where all OpenStack SDK knowledge lives. |
| `config.py` | `OpenStackConfig` dataclass. Parsed from `backend_settings` YAML + env var fallback. Single source of truth for credentials and flags. |
| `usage_collector.py` | Ingests raw metrics → component-shaped usage report. Currently a direct shape; the **pluggable source** is the next feature (§13). |
| `utils.py` | `sanitize_for_openstack(name)` (project name sanitization) + `retry_on_exception` decorator. |

**Why split backend from client?** Two reasons:

1. **Testability.** The backend depends only on the client interface, not on `openstacksdk`. Unit tests mock `OpenStackClient`; they don't need a fake Keystone.
2. **Changeability.** If OpenStack ever breaks the SDK API, only `openstack_client.py` changes. The backend stays stable.

Every sibling plugin (slurm, opennebula, harbor) does the same split. It's the established pattern and we follow it.

---

## 12. The identity management backend

One subtle design point: the plugin ships **two** entry-point classes.

- `OpenStackBackend` — the main resource/membership backend.
- `OpenStackUsernameManagementBackend` — generates OpenStack usernames from Waldur user attributes, and looks up existing Keystone users.

They're separate because:

- **Lifecycle is different.** Username generation runs even before the user has a role — it's triggered by `OfferingUser.username` being blank.
- **Credentials scope is different.** Username lookup needs only Keystone read; resource management needs Nova/Cinder/Swift admin. In practice we pass the same credentials today, but the split leaves room for tighter scoping.
- **Contract is different.** `AbstractUsernameManagementBackend` has only two methods (`generate_username`, `get_username`) vs. `BaseBackend`'s thirty-odd.

The site-agent picks whichever identity backend matches the offering's username-management configuration — so a site could run OpenStack for resources and, say, LDAP for usernames, by wiring different entry points. We provide both for a self-contained setup.

---

## 13. Usage reporting — current and target

`usage_collector.py` is today a **direct ingester**: given a list of raw metrics (fed externally), map each to a Waldur component and build a usage report.

```python
# Current, simplified:
raw_metrics = [
    {"project": "p-123", "metric": "cpu_util", "value": 40.2, ...},
    ...
]
report = UsageCollector(backend_components).ingest(raw_metrics)
# → { "p-123": [{ "name": "cores", "usage": ..., "backend_id": ... }, ...] }
```

The input shape is fixed. In production, the raw metrics come from one specific source (Ceilometer/Gnocchi, Prometheus, an external billing API — TBD by site).

**Target architecture (in scope — see `project_scope.md`):**

```
  ┌────────────────────────┐
  │   MetricSource         │  abstract: fetch_period(start, end) -> list[dict]
  │   (abstract interface) │
  └────────────┬───────────┘
               │
       ┌───────┼───────────────────────────────────┐
       ▼       ▼                                   ▼
  ┌─────────┐ ┌──────────────┐              ┌──────────────┐
  │Ceilometer│ │Prometheus   │              │External API  │
  │Gnocchi  │ │scraper       │              │(billing tool)│
  └─────────┘ └──────────────┘              └──────────────┘
                     │
                     ▼
                 UsageCollector(backend_components).ingest(metrics)
                     │
                     ▼
                 report to Waldur (via OfferingReportProcessor)
```

The collector stays the same; the **source is swapped via config**. That's the "fine-grained, source-agnostic usage reporting" promise from scope.

This is Phase 4 work. For v1 of this doc, the important point is: **do not hard-code the source inside the collector**. Any code that reads metrics directly from an OpenStack API today is a candidate for the abstract seam later.

---

## 14. Configuration — where to read it

The agent's configuration flow, roughly:

1. **CLI `--config <path>` or env `WALDUR_SITE_AGENT_CONFIG_FILE`** → path to YAML.
2. **`init_configuration()`** (`waldur_site_agent/common/utils.py`) parses the YAML into `WaldurAgentConfiguration`.
3. **Each offering** has `backend_settings: dict` — this is what our `OpenStackConfig.from_backend_settings()` consumes.
4. **Env vars** are used for secrets that shouldn't be in the YAML (`OPENSTACK_PASSWORD`, `WALDUR_API_TOKEN`, `STOMP_PASSWORD`) and for process-level settings that the agent reads before YAML parsing (`WALDUR_LOG_FORMAT`).

Example (simplified) offering section of the YAML:

```yaml
offerings:
  - name: "my-openstack"
    uuid: "xxxxxxxx-xxxx-..."
    api_url: "https://waldur.example.com/api/"
    api_token: "${WALDUR_API_TOKEN}"
    stomp_enabled: true
    stomp_ws_host: "${STOMP_HOST}"
    stomp_ws_port: 443
    stomp_ws_path: "/ws"
    stomp_username: "${STOMP_USERNAME}"
    stomp_password: "${STOMP_PASSWORD}"
    order_processing_backend:
      backend_type: "openstack"
      backend_settings:
        auth_url: "${OPENSTACK_AUTH_URL}"
        username: "${OPENSTACK_USERNAME}"
        password: "${OPENSTACK_PASSWORD}"
        project_name: "admin"
        default_domain: "edugain"
        default_role: "member"
        hard_delete: false
      backend_components:
        cores: {unit: "cores", unit_factor: 1, accounting_type: "limit"}
        ram:   {unit: "MB",    unit_factor: 1024, accounting_type: "limit"}
        ...
    membership_sync_backend:
      backend_type: "openstack"
      backend_settings: *openstack_settings_anchor
```

`test-config.yaml.example` in the repo root is the worked example.

---

## 15. Logging conventions

Short version — the full memory lives at `memory/feedback_logging_conventions.md`. Summary:

- **Event name schema**: `<subsystem>.<object>.<action>`, lowercase, dot-separated. Examples: `keystone.project.created`, `stomp.message.received`, `usage.metric.skipped`.
- **Structured keys** (never bake into event string): `offering_uuid`, `resource_backend_id`, `waldur_resource_uuid`, `user`, `duration_ms`, `action`.
- **Levels**: DEBUG = payloads / bodies; INFO = lifecycle transitions only (one line per state change, *not* per loop iteration); WARNING = recoverable; ERROR = non-recoverable + `exc_info=True`.
- **No secrets**: passwords, API tokens, Keystone tokens, SSH keys never appear in logs. Use `OpenStackConfig.sanitize_for_logging()` for config dumps.
- **Renderer**: JSON in production (for aggregators), console with colors in dev. Swap via `WALDUR_LOG_FORMAT=console|json`.

The agent's own logs (upstream `waldur_site_agent/**`) still use classic `logger.info("... %s", x)` printf-style. Our plugin's logs use `structlog`'s keyword form (`logger.info("event", key=val)`) — both work through the same structlog pipeline, but the keyword form is what the event schema above targets. Upstream harmonization is tracked as a PR candidate (see `memory/project_upstream_pr_candidates.md`).

---

## 16. Known gaps & open items

As of this writing (commit `a5ed963`):

- **Two pre-existing test failures** on `master` unrelated to logging:
  - `tests/test_config.py::test_minimal_settings` — expects `default_domain="edugain"`, code default is `"Default"`.
  - `tests/test_openstack_client.py::test_resolves_user_ids` — test mocks `role_assignments_filter`, code calls `role_assignments`. One of them is wrong.
- **401 OpenStack auth error** under investigation (Phase 5). Symptom only; root cause not yet known.
- **Pluggable metric source** (Phase 4) not implemented. `usage_collector.py` takes a fixed-shape input today.
- **Upstream PR #1 (`configure_logger` with `WALDUR_LOG_FORMAT`)** is committed locally on the fork's `feature/log-format-config` branch but not yet pushed or opened as a PR. See `memory/project_upstream_pr_candidates.md` for the PR description draft.

Each is tracked in the project memory or task list, not in git issues (yet).

---

## 17. References

**Upstream agent (editable install):**
- Source: `/opt/waldur-agent/work/waldur-site-agent/waldur_site_agent/`
- Key files referenced in this doc:
  - `main.py` — mode dispatch
  - `event_processing/main.py` — event_process main loop
  - `event_processing/utils.py` — STOMP setup, initial bulk, reconciliation
  - `event_processing/handlers.py` — per-object-type handlers
  - `event_processing/listener.py` — STOMP plumbing + reconnection
  - `event_processing/structures.py` — message TypedDicts
  - `common/agent_identity_management.py` — AgentIdentity / EventSubscription / Service / Processor
  - `common/processors.py` — `OfferingOrderProcessor`, `OfferingMembershipProcessor` (the business logic)
  - `backend/backends.py` — `BaseBackend` abstract class (1074 lines, the full contract)

**Sibling plugins (patterns we followed):**
- `plugins/slurm/waldur_site_agent_slurm/` — mature two-layer backend+client
- `plugins/opennebula/waldur_site_agent_opennebula/` — closest to OpenStack (project → VDC), also two-layer

**Our memory (collaboration-layer context, not code):**
- `memory/project_scope.md` — what's in scope for this plugin
- `memory/project_upstream_fork.md` — we can modify upstream; fork → PR goal
- `memory/project_upstream_pr_candidates.md` — running PR list with rationale
- `memory/feedback_logging_conventions.md` — full logging reference
- `memory/feedback_logging_priority.md` — *why* logging is a top priority
- `memory/reference_paths.md` — canonical filesystem paths on this machine

---

## 18. How to extend this document

This file grows as understanding grows. When you learn something non-obvious about the agent, add a paragraph. When a "why" becomes clear, promote a **Why** callout into a section. Keep the rule: **if you can derive it by reading the code, don't duplicate it here** — this doc's job is the *connective tissue* between local code and global design, not a re-statement of what the code already shows.
