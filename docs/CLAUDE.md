# Project Context: Waldur + Site Agent + OpenStack Plugin

## Overview

This workspace contains a 3-layer integration stack for cloud resource management:

```
OpenStack Keystone  <──  OpenStack Plugin  <──  waldur-site-agent  <──  Waldur Mastermind
(Identity API v3)       (our code)              (upstream daemon)       (cloud marketplace)
```

**Goal**: When users/resources change in Waldur (web UI/API), those changes are automatically synchronized to OpenStack Keystone (projects, users, roles) in real time via STOMP events.

---

## Directory Layout

```
/home/debian/
├── apps_deployments/waldur-helm/    # Waldur Mastermind Helm deployment
│   ├── waldur/                      # Helm chart (Chart v7.9.8, App v7.9.8)
│   │   ├── Chart.yaml
│   │   ├── values.yaml              # Default values (reference)
│   │   └── templates/               # K8s manifests (deployments, ingress, configs)
│   ├── waldur-complete-custom-values.yaml  # ACTIVE custom values for this deployment
│   ├── upgrade-waldur.sh            # Upgrade script (--local/--remote/--enforce)
│   └── patches/                     # Local template patches (SSL redirect fixes)
│
├── openstack_waldur_site_agent/     # OpenStack plugin for waldur-site-agent
│   ├── pyproject.toml               # Package: waldur-site-agent-openstack v0.1.0
│   ├── Dockerfile                   # Builds agent + plugin into single image
│   ├── waldur_site_agent_openstack/ # Plugin Python package
│   │   ├── backends.py              # OpenStackBackend (main entry point)
│   │   ├── config.py                # OpenStackConfig dataclass
│   │   ├── openstack_client.py      # OpenStackClient (BaseClient impl)
│   │   ├── keystone_client.py       # KeystoneClient (Keystone API wrapper)
│   │   └── utils.py                 # retry_on_exception, sanitization helpers
│   ├── kubernetes/                  # K8s manifests for agent deployment
│   │   ├── deployment.yaml          # Agent Deployment (ns: waldur-agent)
│   │   ├── configmap.yaml           # Agent config (offerings, backend_settings)
│   │   ├── secret.yaml              # Credentials (WALDUR_API_TOKEN, OPENSTACK_PASSWORD, STOMP_PASSWORD)
│   │   └── setup-job.yaml           # One-time Job: waldur_site_load_components
│   ├── tests/                       # Unit + integration tests
│   ├── owsa_workflow.md             # Detailed code flow trace (entry point to Keystone API)
│   └── docs/                        # Dev docs (refactoring, bugfixes, architecture)
│
└── wsa/                             # Upstream waldur-site-agent source (reference)
    ├── pyproject.toml               # Package: waldur-site-agent v0.7.0
    ├── waldur_site_agent/           # Core agent code
    │   ├── main.py                  # CLI entry point
    │   ├── event_processing/        # STOMP event listener + handlers
    │   ├── common/                  # Processors, config, structures
    │   └── backend/                 # BaseBackend + BaseClient abstracts
    └── plugins/                     # Workspace for plugins (uv workspace)
```

---

## Layer 1: Waldur Mastermind (apps_deployments/waldur-helm/)

Waldur is an open-source cloud marketplace platform by OpenNode.

### Deployed Services (namespace: `waldur-namespace`, release: `waldur-release`)

| Service | Image | Purpose |
|---------|-------|---------|
| `waldur-mastermind-api` | opennode/waldur-mastermind | Django REST API (port 8080) |
| `waldur-mastermind-worker` | opennode/waldur-mastermind | Celery async workers |
| `waldur-mastermind-beat` | opennode/waldur-mastermind | Celery scheduler (1 replica only) |
| `waldur-homeport` | opennode/waldur-homeport | React frontend UI |
| `postgresql` | bitnami/postgresql | Database (user: waldur, db: waldur) |
| `rabbitmq` | bitnami/rabbitmq | Message broker (AMQP + STOMP + MQTT) |

### Key Configuration

- **Hostname**: `waldur.cloud-esr.fr` (API + Homeport on same host)
- **TLS**: Let's Encrypt via cert-manager (currently staging ACME)
- **Ingress**: NGINX ingress controller
- **STOMP enabled**: `waldur.rabbitmqEvents.stompEnabled: true` (required for site-agent)
- **RabbitMQ STOMP WebSocket**: port 15674, exposed via ingress path `/rmqws-stomp`

### RabbitMQ Ports (critical for site-agent connectivity)

| Port | Protocol | Purpose |
|------|----------|---------|
| 5672 | AMQP | Celery task queue |
| 61613 | STOMP | Native STOMP |
| 15674 | STOMP-WS | STOMP over WebSocket (site-agent connects here) |
| 15675 | MQTT-WS | MQTT over WebSocket |

### Deployment Commands

```bash
cd /home/debian/apps_deployments/waldur-helm

# Upgrade with local chart
./upgrade-waldur.sh 7.9.8 waldur-complete-custom-values.yaml

# Upgrade from remote repo + apply patches
./upgrade-waldur.sh --remote 7.9.8 waldur-complete-custom-values.yaml

# Force reapply templates (same version)
./upgrade-waldur.sh --enforce 7.9.8 waldur-complete-custom-values.yaml
```

---

## Layer 2: waldur-site-agent (wsa/)

The upstream agent daemon that bridges Waldur with infrastructure backends. Written by OpenNode, lives at https://github.com/waldur/waldur-site-agent.

### Plugin Discovery Mechanism

The agent discovers backends via Python entry points:

```toml
# Entry point group
[project.entry-points."waldur_site_agent.backends"]
openstack = "waldur_site_agent_openstack.backends:OpenStackBackend"
```

At runtime: `importlib.metadata.entry_points(group="waldur_site_agent.backends")` finds and loads registered plugins.

### Operating Modes

| Mode | Purpose | How |
|------|---------|-----|
| `event-process` | Real-time sync via STOMP events | Long-running, listens to RabbitMQ |
| `membership-sync` | Periodic full user sync (polling) | Batch, runs then exits |
| `order-process` | Process pending orders | Batch |
| `report` | Usage reporting | Batch |

### Event Processing Flow (primary mode)

```
Waldur API ──publish──► RabbitMQ ──STOMP──► waldur-site-agent ──► Plugin Backend
                        (topic: /topic/offering.{uuid})
```

1. **STOMP Connection**: Agent connects via WebSocket to RabbitMQ
2. **Subscribe**: To `/topic/offering.{offering_uuid}` for each configured offering
3. **Event received**: `on_message_callback()` dispatches by event type
4. **Plugin loaded**: `get_backend_for_offering()` loads backend via entry points
5. **Action executed**: Backend method called (create_resource, add_users, etc.)

### Event Types Handled

| Event | Handler | Backend Method |
|-------|---------|----------------|
| `order_created/updated` | OfferingOrderProcessor | `create_resource()` / `delete_resource()` |
| `offering_user_added` | OfferingMembershipProcessor | `add_users_to_resource()` |
| `offering_user_removed` | OfferingMembershipProcessor | `remove_users_from_resource()` |

### Key Classes (in wsa/waldur_site_agent/)

- `main.py:main()` - CLI entry point
- `event_processing/main.py:run_event_processor()` - Initializes config, starts STOMP
- `event_processing/event_subscription_manager.py:EventSubscriptionManager` - STOMP connection management
- `event_processing/handlers.py:on_message_callback()` - Event dispatcher
- `common/processors.py:OfferingOrderProcessor` - Order processing logic
- `common/processors.py:OfferingMembershipProcessor` - Membership sync logic
- `common/utils.py:get_backend_for_offering()` - Plugin loader via entry points
- `common/structures.py:Offering` - Dataclass for offering configuration
- `backend/backends.py:BaseBackend` - Abstract class plugins must implement
- `backend/clients.py:BaseClient` - Abstract client interface

### Configuration File Structure (config.yaml)

```yaml
offerings:
  - waldur_api_url: "https://waldur.cloud-esr.fr/api"
    waldur_api_token: "${WALDUR_API_TOKEN}"
    waldur_offering_uuid: "<offering-uuid>"
    backend_type: "openstack"
    backend_settings:
      auth_url: "https://keystone:5000/v3"
      username: "admin"
      password: "${OPENSTACK_PASSWORD}"
      # ... more OpenStack settings
    order_processing_backend: "openstack"
    membership_sync_backend: "openstack"
    stomp_enabled: true
    stomp_host: "waldur.cloud-esr.fr"
    stomp_port: 61613
```

---

## Layer 3: OpenStack Plugin (openstack_waldur_site_agent/)

Our custom plugin implementing `BaseBackend` for OpenStack Keystone integration.

### Package Info

- **Name**: waldur-site-agent-openstack
- **Version**: 0.1.0
- **Dependencies**: waldur-site-agent >= 0.7.8, python-keystoneclient >= 5.0.0
- **Build**: hatchling

### Class Hierarchy

```
BaseBackend (abstract, from waldur-site-agent)
└── OpenStackBackend (our implementation)
    ├── config: OpenStackConfig
    ├── client: OpenStackClient
    │   └── keystone: KeystoneClient
    │       └── _keystone: keystoneclient.v3.Client (official SDK)
    └── Methods:
        ├── create_resource()    → Creates OpenStack project
        ├── delete_resource()    → Deletes OpenStack project
        ├── add_users_to_resource()    → Creates user + assigns role on project
        └── remove_users_from_resource() → Revokes role from project
```

### Module Details

| File | Purpose |
|------|---------|
| `backends.py` | `OpenStackBackend` - main plugin class, implements BaseBackend interface |
| `config.py` | `OpenStackConfig` - dataclass for auth_url, credentials, domain, role settings |
| `openstack_client.py` | `OpenStackClient` - implements BaseClient, wraps KeystoneClient |
| `keystone_client.py` | `KeystoneClient` - direct Keystone API calls (projects, users, roles) |
| `utils.py` | `retry_on_exception` decorator (exponential backoff), `sanitize_for_openstack()` |

### What the Plugin Does (Keystone Operations)

**On user added to offering**:
1. Get or create OpenStack project (named after resource backend_id)
2. Get or create user in Keystone (matched by username)
3. Assign role (default: `_member_`) to user on project

**On resource created (order)**:
1. Create OpenStack project
2. Set up initial permissions

**On resource terminated**:
1. Delete OpenStack project

### Error Handling

All Keystone API calls use `@retry_on_exception(max_attempts=3)` with exponential backoff (1s, 2s, 4s). Errors propagate as: `KeystoneClientError → BackendError → logged + reported to Waldur API`.

### Kubernetes Deployment (namespace: `waldur-agent`)

```bash
# 1. Create secrets
kubectl create secret generic waldur-agent-secrets \
  --from-literal=WALDUR_API_TOKEN='...' \
  --from-literal=OPENSTACK_PASSWORD='...' \
  --from-literal=STOMP_PASSWORD='...' \
  -n waldur-agent

# 2. Apply config
kubectl apply -f kubernetes/configmap.yaml

# 3. One-time setup (load components into Waldur)
kubectl apply -f kubernetes/setup-job.yaml

# 4. Deploy agent
kubectl apply -f kubernetes/deployment.yaml

# 5. Check logs
kubectl logs -f deployment/waldur-site-agent-openstack -n waldur-agent
```

### Docker Image Build

```bash
cd /home/debian/openstack_waldur_site_agent
docker build -t waldur-site-agent-openstack:0.1.0 .
```

The Dockerfile installs waldur-site-agent from git, then installs the plugin. The plugin is auto-discovered via entry points. A verification step confirms the `openstack` backend is registered.

---

## End-to-End Data Flow

```
User action in Waldur UI (e.g., add user to project)
    │
    ▼
Waldur API (Django) processes the request
    │
    ▼
Waldur publishes STOMP event to RabbitMQ
    (topic: /topic/offering.{uuid}, event: offering_user_added)
    │
    ▼
RabbitMQ delivers via STOMP WebSocket (port 15674)
    │
    ▼
waldur-site-agent receives event
    │
    ├── EventSubscriptionManager.on_message()
    ├── on_message_callback() dispatches event
    ├── get_backend_for_offering() loads OpenStackBackend via entry points
    └── OfferingMembershipProcessor calls backend.add_users_to_resource()
        │
        ▼
OpenStackBackend (our plugin)
    │
    ├── OpenStackClient.get_resource() → GET /projects?name=...
    ├── KeystoneClient.ensure_user()   → GET/POST /users
    └── KeystoneClient.assign_role()   → PUT /projects/{id}/users/{id}/roles/{id}
        │
        ▼
OpenStack Keystone API (HTTP)
    → User now has access to the OpenStack project
```

---

## Key Relationships Between Components

### Waldur → Agent Communication
- **Protocol**: STOMP over WebSocket
- **Broker**: RabbitMQ (deployed alongside Waldur)
- **Path**: Agent connects to `wss://waldur.cloud-esr.fr/rmqws-stomp/`
- **Auth**: STOMP username/password (RabbitMQ credentials)
- **Topics**: `/topic/offering.{offering_uuid}`

### Agent → Waldur API Communication
- **Protocol**: HTTPS REST API
- **Auth**: API token (staff/service account token from Waldur)
- **Used for**: Fetching resource details, reporting back status/errors

### Agent → OpenStack Communication
- **Protocol**: HTTPS (Keystone API v3)
- **Auth**: Admin credentials (username/password → token)
- **SDK**: python-keystoneclient
- **Operations**: Project CRUD, user CRUD, role assignments

---

## Development Workflow

### Testing the Plugin Locally

```bash
cd /home/debian/openstack_waldur_site_agent

# Install in dev mode
pip install -e .

# Run tests
pytest tests/

# Verify entry point registration
python -c "from importlib.metadata import entry_points; eps = list(entry_points(group='waldur_site_agent.backends')); print([ep.name for ep in eps])"
```

### Running the Agent Locally

```bash
# With a config file
waldur-site-agent run --mode event-process --config test-config.yaml

# Or for one-time sync
waldur-site-agent run --mode membership-sync --config test-config.yaml
```

### Key Reference Documents

| Document | Location | Content |
|----------|----------|---------|
| Workflow trace | `openstack_waldur_site_agent/owsa_workflow.md` | Complete function-by-function code trace |
| Plugin README | `openstack_waldur_site_agent/README.md` | Architecture, installation, usage |
| Waldur chart docs | `apps_deployments/waldur-helm/docs/` | Helm deployment guides |
| Agent upstream | `wsa/` | Full waldur-site-agent source for reference |
| Test configs | `openstack_waldur_site_agent/test-config*.yaml` | Example agent configurations |

---

## Common Operations

### Check if STOMP is working (Waldur side)
```bash
kubectl get pods -n waldur-namespace | grep rabbitmq
kubectl logs <rabbitmq-pod> -n waldur-namespace | grep stomp
```

### Check agent status
```bash
kubectl get pods -n waldur-agent
kubectl logs -f deployment/waldur-site-agent-openstack -n waldur-agent
```

### Restart agent after config change
```bash
kubectl rollout restart deployment waldur-site-agent-openstack -n waldur-agent
```

### Upgrade Waldur
```bash
cd /home/debian/apps_deployments/waldur-helm
./upgrade-waldur.sh <version> waldur-complete-custom-values.yaml
```
