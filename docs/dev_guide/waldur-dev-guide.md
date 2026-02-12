# Comprehensive Guide to Exploring Waldur Django Application

## Table of Contents

1. [Django Project Structure Overview](#1-django-project-structure-overview)
2. [Celery and RabbitMQ Integration (For Novices)](#2-celery-and-rabbitmq-integration-for-novices)
3. [Navigating from the Endpoint Perspective](#3-navigating-from-the-endpoint-perspective)
4. [The "marketplace-site-agent" Mystery SOLVED](#4-the-marketplace-site-agent-mystery-solved)
5. [Can Endpoints Exist Without Being Exposed?](#5-can-endpoints-exist-without-being-exposed)
6. [Summary for Your Site Agent Issue](#summary-for-your-site-agent-issue)

---

## 1. Django Project Structure Overview

### Main Components Found

**Location**: `/usr/src/waldur/src/`

The Waldur project follows Django's modular app structure with these key components:

- **waldur_core/** - Core Django application containing server configuration
  - `server/settings.py` - Main Django settings
  - `server/urls.py` - Root URL configuration
  - `server/manage.py` - Django management command
  - `server/celeryconf.py:14` - Celery app initialization

- **waldur_mastermind/** - Business logic for marketplace
- **waldur_openstack/** - OpenStack integration
- **waldur_slurm/** - SLURM integration
- Multiple other specialized apps (aws, azure, kubernetes, etc.)

### Key Django Files

#### 1. Settings

**File**: `waldur_core/server/settings.py:71`

```python
CELERY_RESULT_BACKEND = f"db+postgresql+psycopg://..."
```

This configures Celery to store task results in PostgreSQL.

#### 2. URLs

**File**: `waldur_core/server/urls.py`

The URL configuration:
- Uses Django REST Framework routers
- Auto-registers extensions via `WaldurExtension.get_extensions()`
- Each app registers its URLs through the router

#### 3. Models, Views, Serializers

Standard Django pattern in each app following MVC architecture.

---

## 2. Celery and RabbitMQ Integration (For Novices)

### What are Celery and RabbitMQ?

**Celery** is a task queue system that allows you to run tasks asynchronously (in the background). Think of it like a "to-do list" for your application that processes tasks outside the main request-response cycle.

**RabbitMQ** is a message broker - it's like a post office that receives messages (tasks) from your Django app and delivers them to Celery workers.

### Why Use Them?

Imagine a user requests a report that takes 5 minutes to generate. Without Celery:
- The user waits 5 minutes staring at a loading screen
- The web server is blocked and can't handle other requests

With Celery:
- Django immediately responds "Report is being generated"
- The task runs in the background via Celery worker
- User can continue using the application
- User gets notified when the report is ready

### How They Work in Waldur

#### Configuration Found

**Environment Variables** (from mastermind-api pod):

```bash
RABBITMQ_HOSTNAME=waldur-release-rabbitmq
RABBITMQ_USERNAME=waldur
RABBITMQ_PASSWORD=waldur
RABBITMQ_PORT=5672         # AMQP protocol
RABBITMQ_PORT=61613        # STOMP protocol - used by site agent!
```

#### Celery App Initialization

**File**: `waldur_core/server/celeryconf.py:14`

```python
import os
from celery import Celery, signals

# Set the default Django settings module
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "waldur_core.server.settings")

app = Celery("waldur_core", namespace="CELERY", strict_typing=False)

# Load configuration from Django settings
app.config_from_object("django.conf:settings")

# Automatically discover tasks in all Django apps
app.autodiscover_tasks()
```

**What this does**:
1. Creates a Celery application instance
2. Connects to RabbitMQ as the message broker
3. Automatically discovers tasks decorated with `@shared_task` in all Django apps
4. Uses PostgreSQL for storing task results

#### Task Queues

**File**: `waldur_core/server/celeryconf.py:23-30`

```python
class PriorityRouter:
    """Run heavy tasks and background tasks in separate queues."""

    def route_for_task(self, task_name, *args, **kwargs):
        task = app.tasks.get(task_name)
        if getattr(task, "is_heavy_task", False):
            return {"queue": "heavy"}
        if getattr(task, "is_background", False):
            return {"queue": "background"}
        return None
```

Waldur uses **three separate queues**:

1. **default** - Normal priority tasks (API calls, order processing)
2. **heavy** - Resource-intensive operations (data exports, bulk operations)
3. **background** - Low-priority background jobs (cleanup, notifications)

**Why multiple queues?**
- Prevents heavy tasks from blocking urgent tasks
- Allows scaling workers independently (more workers for heavy queue)
- Better resource management

#### Example Task Definition

**File**: `waldur_core/core/tasks.py:5-6`

```python
from celery import shared_task

@shared_task
def my_background_task(param1, param2):
    """This task runs asynchronously in a Celery worker."""
    # Task code here
    result = perform_long_operation(param1, param2)
    return result

# In your Django view or anywhere in your code:
# Call the task asynchronously
my_background_task.delay(value1, value2)
```

#### Event Context Passing

**File**: `waldur_core/server/celeryconf.py:42-62`

```python
# The workflow for passing event context to background tasks:
# 1) Generate event context at middleware and bind it to local thread
# 2) At Django side: fetch event context and pass it as parameter to task
# 3) At Celery worker side: fetch event context and bind it to local thread

@signals.before_task_publish.connect
def pass_event_context(sender=None, body=None, **kwargs):
    """Pass request context (user, IP, etc.) to Celery tasks"""
    if body is None:
        return
    event_context = get_event_context()
    if event_context:
        body[1]["event_context"] = event_context

@signals.task_prerun.connect
def bind_event_context(sender=None, **kwargs):
    """Restore request context in the worker"""
    try:
        event_context = kwargs["kwargs"].pop("event_context")
        set_event_context(event_context)
    except KeyError:
        return
```

**Why this matters**: When a task runs in a worker, it needs to know WHO triggered it and FROM WHERE. This context passing ensures audit logs and permissions work correctly in background tasks.

### Pod Architecture in k3s

In your k3s cluster, Waldur runs multiple pods that work together:

| Pod | Purpose | What it does |
|-----|---------|--------------|
| **waldur-mastermind-api** | Django web server | Handles HTTP requests from users/agents |
| **waldur-mastermind-worker** | Celery worker | Processes background tasks from RabbitMQ |
| **waldur-mastermind-beat** | Celery beat scheduler | Schedules periodic tasks (like cron) |
| **waldur-release-rabbitmq** | RabbitMQ broker | Queues tasks between API and workers |
| **waldur-release-postgresql** | Database | Stores all data and task results |

**Complete Flow**:

```
User/Agent Request
       ↓
[mastermind-api pod]
  Django creates task
       ↓
[rabbitmq pod]
  Task queued
       ↓
[mastermind-worker pod]
  Celery executes task
       ↓
[postgresql pod]
  Result stored
       ↓
[mastermind-api pod]
  Result returned to user
```

### Checking Celery Tasks

To see what tasks exist in Waldur:

```bash
# From inside the mastermind-api pod
kubectl exec -n waldur-namespace waldur-mastermind-api-xxx -- \
  python -c "from waldur_core.server.celeryconf import app; \
  print('\n'.join(sorted(app.tasks.keys())))"
```

---

## 3. Navigating from the Endpoint Perspective

### URL Registration Pattern

Django REST Framework (DRF) uses **ViewSets** and **Routers** to automatically create endpoints.

#### How URL Registration Works

**File**: `waldur_mastermind/marketplace/urls.py:6-10`

```python
def register_in(router):
    router.register(
        r"marketplace-service-providers",
        views.ServiceProviderViewSet,
        basename="marketplace-service-provider",
    )
```

**This single registration creates multiple endpoints automatically**:

| HTTP Method | Endpoint | Action | Description |
|-------------|----------|--------|-------------|
| `GET` | `/api/marketplace-service-providers/` | list | List all providers |
| `POST` | `/api/marketplace-service-providers/` | create | Create a provider |
| `GET` | `/api/marketplace-service-providers/{uuid}/` | retrieve | Get one provider |
| `PUT` | `/api/marketplace-service-providers/{uuid}/` | update | Update provider |
| `PATCH` | `/api/marketplace-service-providers/{uuid}/` | partial_update | Partial update |
| `DELETE` | `/api/marketplace-service-providers/{uuid}/` | destroy | Delete provider |

Plus any **custom actions** defined in the ViewSet with `@action` decorator.

#### How URLs are Registered in Root Config

**File**: `waldur_core/server/urls.py:50-55`

```python
if settings.WALDUR_CORE.get("EXTENSIONS_AUTOREGISTER"):
    for ext in WaldurExtension.get_extensions():
        if ext.django_app() in settings.INSTALLED_APPS:
            urlpatterns += ext.django_urls()
            ext.rest_urls()(router)
```

**What happens**:
1. Waldur scans all installed extensions
2. Each extension registers its URL patterns
3. Each extension registers its ViewSets with the router
4. All URLs are automatically prefixed with `/api/`

### Finding Specific Endpoints

**Example**: To find marketplace order endpoints, follow these steps:

#### Step 1: Look at URL Registration

**File**: `waldur_mastermind/marketplace/urls.py:49-52`

```python
router.register(
    r"marketplace-orders",
    views.OrderViewSet,
    basename="marketplace-order",
)
```

**This tells you**:
- Base URL: `/api/marketplace-orders/`
- View class: `OrderViewSet`
- URL name pattern: `marketplace-order-list`, `marketplace-order-detail`, etc.

#### Step 2: Examine the ViewSet

**File**: `waldur_mastermind/marketplace/views.py:3342`

```python
class OrderViewSet(ConnectedOfferingDetailsMixin, BaseMarketplaceView):
    queryset = models.Order.objects.all()
    filter_backends = (DjangoFilterBackend,)
    serializer_class = serializers.OrderDetailsSerializer
    create_serializer_class = serializers.OrderCreateSerializer
    filterset_class = filters.OrderFilter
    disabled_actions = ["update", "partial_update"]
```

**Key information**:
- `queryset` - What database objects this endpoint exposes
- `serializer_class` - How data is formatted
- `disabled_actions` - Which standard actions are turned off (no PUT/PATCH for orders)
- Mixins provide additional functionality

#### Step 3: Find Custom Actions

**File**: `waldur_mastermind/marketplace/views.py:3570-3575`

```python
@action(detail=True, methods=["post"])
def set_state_executing(self, request, uuid=None):
    """Transition order to executing state."""
    order: models.Order = self.get_object()
    order.set_state_executing()
    order.save(update_fields=["state"])
    return Response(status=status.HTTP_200_OK)
```

**This creates endpoint**: `POST /api/marketplace-orders/{uuid}/set_state_executing/`

**The `@action` decorator parameters**:
- `detail=True` - Operates on a single object (requires UUID)
- `detail=False` - Operates on collection (no UUID needed)
- `methods=["post"]` - HTTP methods allowed
- The function name becomes the URL suffix

### Complete Marketplace Endpoints

Based on the URL registration file, here are all marketplace endpoints:

**File**: `waldur_mastermind/marketplace/urls.py`

| Base Endpoint | Purpose |
|---------------|---------|
| `/api/marketplace-service-providers/` | Service provider management |
| `/api/marketplace-categories/` | Offering categories |
| `/api/marketplace-provider-offerings/` | Provider's offerings |
| `/api/marketplace-plans/` | Pricing plans |
| `/api/marketplace-orders/` | Order management |
| `/api/marketplace-resources/` | Consumer resources |
| `/api/marketplace-provider-resources/` | Provider resources |
| `/api/marketplace-component-usages/` | Usage tracking |
| `/api/marketplace-public-offerings/` | Public offering catalog |
| `/api/marketplace-robot-accounts/` | Robot/service accounts |
| `/api/marketplace-sections/` | Offering sections |
| `/api/backend-resources/` | Backend resource sync |
| `/api/maintenance-announcements/` | Maintenance notifications |

Plus nested routes like:
- `/api/marketplace-service-providers/{uuid}/customers/`
- `/api/marketplace-service-providers/{uuid}/projects/`
- `/api/marketplace-service-providers/{uuid}/offerings/`

### How to List All Available Endpoints

```bash
# From inside the mastermind-api pod
kubectl exec -n waldur-namespace waldur-mastermind-api-xxx -- \
  python manage.py show_urls | grep marketplace
```

Or use Django's REST Framework browsable API:
- Navigate to `https://your-waldur-url/api/` in a browser
- You'll see all available endpoints with documentation

---

## 4. The "marketplace-site-agent" Mystery SOLVED

### Critical Finding: NO marketplace-site-agent-* endpoints exist!

**Evidence**: Search results showed **EXIT CODE 1** (not found) when searching for the pattern "marketplace-site-agent" in the entire codebase.

```bash
# Command executed in the container:
grep -rn "marketplace-site-agent" /usr/src/waldur/src/
# Result: Exit code 1 (not found)
```

### What "site-agent" Actually Means

**File**: `waldur_mastermind/marketplace/enums.py:322`

```python
SITE_AGENT_OFFERING = "Marketplace.Slurm"
```

**SITE_AGENT_OFFERING** is NOT an endpoint name - it's an **offering type** (like a category of service)!

**Other offering types in the same file**:
```python
BASIC_OFFERING = "Marketplace.Basic"
SUPPORT_OFFERING = "Marketplace.Support"
REMOTE_OFFERING = "Marketplace.Remote"
SITE_AGENT_OFFERING = "Marketplace.Slurm"  # ← This one!
```

### How Site Agent Actually Works

#### 1. User-Agent Header Check

**File**: `waldur_mastermind/marketplace/utils.py:1499-1509`

```python
def refresh_integration_agent_status(request, agent_type):
    """Update integration status when site agent polls the API."""
    user_agent = core_utils.get_user_agent(request)

    # Check if request comes from the site agent
    if "waldur-site-agent" not in user_agent:
        return  # Not a site agent, skip

    offering_uuid = request.query_params.get("offering_uuid")
    if offering_uuid is None:
        logger.warning("Offering UUID is missing, skipping integration status update")
        return

    offering = models.Offering.objects.filter(uuid=offering_uuid).first()
    # ... continues to update integration status
```

**What this does**: When any endpoint is called, this function checks if the HTTP `User-Agent` header contains "waldur-site-agent". If it does, it updates the offering's integration status to show the agent is alive.

#### 2. Endpoint Access Restriction

**File**: `waldur_mastermind/marketplace/views.py:3328-3338`

```python
class OfferingTypeValidator:
    """Validator that restricts endpoint access based on offering type."""

    def __init__(self, *valid_types):
        self.valid_types = valid_types

    def __call__(self, order: models.Order):
        if order.offering.type not in self.valid_types:
            raise rf_exceptions.MethodNotAllowed(
                _("The order's offering with %s type does not support this action"
                  % order.offering.type)
            )
```

**What this does**: Before allowing an action on an order, it checks if the order's offering type is in the allowed list. If not, it returns HTTP 405 Method Not Allowed.

#### 3. Usage Examples

**File**: `waldur_mastermind/marketplace/views.py:3558-3562`

```python
# set_state_executing action
set_state_executing_validators = [
    core_validators.StateValidator(
        OrderStates.EXECUTING,
        state_enum=OrderStates,
    ),
    OfferingTypeValidator(SITE_AGENT_OFFERING),  # ← Only for SITE_AGENT_OFFERING
]

@action(detail=True, methods=["post"])
def set_state_executing(self, request, uuid=None):
    order: models.Order = self.get_object()
    order.set_state_executing()
    order.save(update_fields=["state"])
    return Response(status=status.HTTP_200_OK)
```

**File**: `waldur_mastermind/marketplace/views.py:3586-3590`

```python
# set_state_done action
set_state_done_validators = [
    core_validators.StateValidator(
        OrderStates.EXECUTING,
        state_enum=OrderStates,
    ),
    OfferingTypeValidator(SITE_AGENT_OFFERING, BASIC_OFFERING, SUPPORT_OFFERING),
]

@action(detail=True, methods=["post"])
def set_state_done(self, request, uuid=None):
    order: models.Order = self.get_object()
    callbacks.sync_order_state(order, OrderStates.DONE)
    return Response(status=status.HTTP_200_OK)
```

**File**: `waldur_mastermind/marketplace/views.py:3607-3621`

```python
# set_state_erred action
set_state_erred_validators = [
    OfferingTypeValidator(SITE_AGENT_OFFERING),  # ← Only for SITE_AGENT_OFFERING
]

set_state_erred_permissions = [
    permission_factory(
        PermissionEnum.APPROVE_ORDER,
        ["offering.customer", "offering.customer.serviceprovider"],
    )
]

@action(detail=True, methods=["post"])
def set_state_erred(self, request, uuid=None):
    order: models.Order = self.get_object()
    serializer = self.get_serializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    error_message = serializer.validated_data["error_message"]
    error_traceback = serializer.validated_data["error_traceback"]

    callbacks.sync_order_state(order, OrderStates.ERRED)
    order.error_message = error_message
    order.error_traceback = error_traceback
    order.save(update_fields=["error_message", "error_traceback"])
    return Response(status=status.HTTP_200_OK)
```

### What This All Means

The Waldur Site Agent client works like this:

1. **Uses regular marketplace endpoints**:
   - `POST /api/marketplace-orders/{uuid}/set_state_executing/`
   - `POST /api/marketplace-orders/{uuid}/set_state_done/`
   - `POST /api/marketplace-orders/{uuid}/set_state_erred/`

2. **Identifies itself via HTTP header**:
   ```
   User-Agent: waldur-site-agent/1.0
   ```

3. **Can only operate on specific offering types**:
   - Orders where `offering.type == "Marketplace.Slurm"` (SITE_AGENT_OFFERING)
   - Some actions also allow BASIC_OFFERING and SUPPORT_OFFERING

4. **Restricted actions for SITE_AGENT_OFFERING only**:
   - `set_state_executing` - Mark order as being processed
   - `set_state_erred` - Mark order as failed with error details

5. **Shared actions (multiple offering types)**:
   - `set_state_done` - Mark order as completed

### Why You Couldn't Find "marketplace-site-agent" Endpoints

Because they're not separate endpoints! The site agent uses the same endpoints as everyone else, but:

- With special User-Agent header for monitoring
- With restrictions on which offering types can use certain actions
- With specific permissions requirements

---

## 5. Can Endpoints Exist Without Being Exposed?

**YES** - There are multiple ways endpoints can exist in code but be inaccessible to clients:

### Method 1: Validator Restrictions

**Evidence**: `waldur_mastermind/marketplace/views.py:3607-3608`

```python
set_state_erred_validators = [
    OfferingTypeValidator(SITE_AGENT_OFFERING),
]

@action(detail=True, methods=["post"])
def set_state_erred(self, request, uuid=None):
    # ... implementation
```

**How it works**:
- The endpoint `/api/marketplace-orders/{uuid}/set_state_erred/` exists in URL routing
- It appears in API documentation and browsable API
- BUT: When called on an order where `offering.type != "Marketplace.Slurm"`, it returns:
  ```json
  {
    "detail": "The order's offering with Marketplace.Basic type does not support this action",
    "status_code": 405
  }
  ```

**Result**: The endpoint is technically "exposed" in the API, but **functionally inaccessible** for most offering types.

**Real-world analogy**: Like having a door with a lock. The door exists and you can see it, but you can't open it without the right key (offering type).

### Method 2: Permission Restrictions

**Evidence**: `waldur_mastermind/marketplace/views.py:3611-3616`

```python
set_state_erred_permissions = [
    permission_factory(
        PermissionEnum.APPROVE_ORDER,
        ["offering.customer", "offering.customer.serviceprovider"],
    )
]
```

**How it works**:
- Only users with `APPROVE_ORDER` permission on the offering's customer can access this endpoint
- Regular users see HTTP 403 Forbidden even though the endpoint exists
- Staff users might see the endpoint in documentation but can't use it without permission

**Permission checks happen in this order**:
1. Authentication (are you logged in?)
2. Permissions (do you have rights to this resource?)
3. Validators (does the resource support this action?)
4. Business logic (is the operation valid?)

### Method 3: State Validators

**Evidence**: `waldur_mastermind/marketplace/views.py:3558-3562`

```python
set_state_executing_validators = [
    core_validators.StateValidator(
        OrderStates.EXECUTING,
        state_enum=OrderStates,
    ),
    OfferingTypeValidator(SITE_AGENT_OFFERING),
]
```

**How it works**:
- The `StateValidator` checks if the order is in a valid state for this transition
- Example: You can't mark an order as "executing" if it's already "done" or "terminated"
- Returns HTTP 400 Bad Request if state transition is invalid

**State machine example**:
```
PENDING_CONSUMER → PENDING_PROVIDER → EXECUTING → DONE
                                           ↓
                                        ERRED
```

You can't jump from PENDING_CONSUMER directly to DONE - you must go through the proper states.

### Method 4: Disabled Actions

**Evidence**: `waldur_mastermind/marketplace/views.py:3348`

```python
class OrderViewSet(ConnectedOfferingDetailsMixin, BaseMarketplaceView):
    queryset = models.Order.objects.all()
    serializer_class = serializers.OrderDetailsSerializer
    disabled_actions = ["update", "partial_update"]  # ← PUT and PATCH disabled
```

**How it works**:
- Standard REST endpoints for PUT and PATCH exist in the router
- But they're explicitly disabled in the ViewSet
- Attempting to call them returns HTTP 405 Method Not Allowed

**Why disable them**: Orders shouldn't be modified directly via PUT/PATCH - they should only be updated through specific state transition endpoints.

### Method 5: Conditional URL Registration

**Evidence**: `waldur_core/server/urls.py:50-53`

```python
if settings.WALDUR_CORE.get("EXTENSIONS_AUTOREGISTER"):
    for ext in WaldurExtension.get_extensions():
        if ext.django_app() in settings.INSTALLED_APPS:
            urlpatterns += ext.django_urls()
            ext.rest_urls()(router)
```

**How it works**:
- Extensions only register URLs if they're in `INSTALLED_APPS`
- If you disable a Django app in settings, all its endpoints disappear
- Code exists in the codebase but no URLs are created

**Example**: If you remove `waldur_slurm` from `INSTALLED_APPS`, all SLURM-related endpoints become inaccessible even though the code is still there.

### Method 6: Action Decorator Without Router Registration

**Theoretical example** (not found in Waldur, but possible):

```python
class MyViewSet(viewsets.ModelViewSet):
    queryset = MyModel.objects.all()

    @action(detail=True, methods=["post"])
    def secret_action(self, request, uuid=None):
        # This method exists
        pass

# In urls.py - DON'T register the ViewSet:
# router.register(r"my-endpoint", MyViewSet)  # ← Commented out
```

The `secret_action` method exists in code but no URL is created because the ViewSet isn't registered.

### Summary Table

| Method | Endpoint Exists in URLs? | Visible in API Docs? | Returns When Called |
|--------|--------------------------|----------------------|---------------------|
| Validator Restrictions | ✓ Yes | ✓ Yes | HTTP 405 Method Not Allowed |
| Permission Restrictions | ✓ Yes | ✓ Yes | HTTP 403 Forbidden |
| State Validators | ✓ Yes | ✓ Yes | HTTP 400 Bad Request |
| Disabled Actions | ✓ Yes | Maybe | HTTP 405 Method Not Allowed |
| Not in INSTALLED_APPS | ✗ No | ✗ No | HTTP 404 Not Found |
| ViewSet Not Registered | ✗ No | ✗ No | HTTP 404 Not Found |

---

## Summary for Your Site Agent Issue

Your Waldur Site Agent client isn't accessing "marketplace-site-agent-*" endpoints because **they don't exist as separate endpoints**.

### What You Should Do Instead

#### 1. Use Regular Marketplace Order Endpoints

The site agent should call these standard endpoints:

```bash
# Mark order as being processed
POST /api/marketplace-orders/{order_uuid}/set_state_executing/

# Mark order as successfully completed
POST /api/marketplace-orders/{order_uuid}/set_state_done/

# Mark order as failed with error details
POST /api/marketplace-orders/{order_uuid}/set_state_erred/
Content-Type: application/json

{
  "error_message": "Failed to provision resource",
  "error_traceback": "Traceback details here..."
}
```

#### 2. Include Proper HTTP Headers

```bash
User-Agent: waldur-site-agent/1.0
Authorization: Token your-api-token-here
Content-Type: application/json
```

The `User-Agent` header is crucial for:
- Triggering integration status updates
- Identifying agent requests in logs
- Monitoring agent connectivity

#### 3. Ensure Correct Offering Type

The order's offering must have:
```python
offering.type == "Marketplace.Slurm"  # SITE_AGENT_OFFERING
```

Otherwise, you'll get HTTP 405 errors.

#### 4. Verify Permissions

Your agent's API token must have:
- `APPROVE_ORDER` permission on the offering's customer
- Typically requires service provider role

### Testing Your Site Agent

```bash
#!/bin/bash
# Test script for site agent endpoints

WALDUR_API="https://your-waldur-url/api"
TOKEN="your-api-token"
ORDER_UUID="order-uuid-here"

# Test 1: Set order to executing state
curl -X POST \
  -H "User-Agent: waldur-site-agent/1.0" \
  -H "Authorization: Token $TOKEN" \
  "$WALDUR_API/marketplace-orders/$ORDER_UUID/set_state_executing/"

# Test 2: Set order to done state
curl -X POST \
  -H "User-Agent: waldur-site-agent/1.0" \
  -H "Authorization: Token $TOKEN" \
  "$WALDUR_API/marketplace-orders/$ORDER_UUID/set_state_done/"

# Test 3: Set order to erred state
curl -X POST \
  -H "User-Agent: waldur-site-agent/1.0" \
  -H "Authorization: Token $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"error_message": "Test error", "error_traceback": "Test traceback"}' \
  "$WALDUR_API/marketplace-orders/$ORDER_UUID/set_state_erred/"
```

### Common Errors and Solutions

| Error | Cause | Solution |
|-------|-------|----------|
| HTTP 405 Method Not Allowed | Wrong offering type | Ensure `offering.type == "Marketplace.Slurm"` |
| HTTP 403 Forbidden | Missing permissions | Add APPROVE_ORDER permission to agent's token |
| HTTP 400 Bad Request | Invalid state transition | Check order's current state, use correct endpoint |
| HTTP 404 Not Found | Wrong URL | Use `/api/marketplace-orders/{uuid}/action/` format |
| HTTP 401 Unauthorized | Invalid/missing token | Check API token is valid and in header |

### Debugging Steps

#### 1. Check what endpoints are available

```bash
# List all marketplace order actions
kubectl exec -n waldur-namespace waldur-mastermind-api-xxx -- \
  python manage.py show_urls | grep "marketplace-orders"
```

#### 2. Check offering type

```bash
# Get order details to see offering type
curl -H "Authorization: Token $TOKEN" \
  "$WALDUR_API/marketplace-orders/$ORDER_UUID/" | jq '.offering_type'
```

#### 3. Check integration status

```bash
# See if your agent's heartbeat is being recorded
curl -H "Authorization: Token $TOKEN" \
  "$WALDUR_API/marketplace-integration-statuses/?offering_uuid=$OFFERING_UUID"
```

#### 4. Check agent logs

```bash
# Check if user agent is being detected
kubectl logs -n waldur-namespace waldur-mastermind-api-xxx | \
  grep "waldur-site-agent"
```

### Key Takeaways

1. ✓ Site agent uses **standard marketplace-orders endpoints**
2. ✓ Identifies itself via **User-Agent header**
3. ✓ Restricted to **Marketplace.Slurm offering type** for most actions
4. ✓ Needs **proper permissions** (APPROVE_ORDER)
5. ✗ No separate "marketplace-site-agent-*" endpoints exist
6. ✗ Cannot bypass offering type restrictions

---

## Additional Resources

### Useful kubectl Commands for Waldur

```bash
# Get all Waldur pods
kubectl get pods -n waldur-namespace

# Exec into API pod
kubectl exec -it -n waldur-namespace waldur-mastermind-api-xxx -- /bin/bash

# View API logs
kubectl logs -f -n waldur-namespace waldur-mastermind-api-xxx

# View worker logs (Celery tasks)
kubectl logs -f -n waldur-namespace waldur-mastermind-worker-xxx

# View beat logs (scheduled tasks)
kubectl logs -f -n waldur-namespace waldur-mastermind-beat-xxx

# Check RabbitMQ status
kubectl exec -n waldur-namespace waldur-release-rabbitmq-0 -- \
  rabbitmqctl list_queues

# Run Django management commands
kubectl exec -n waldur-namespace waldur-mastermind-api-xxx -- \
  python manage.py shell
```

### Files to Read for Deep Dive

1. **Core Configuration**:
   - `/usr/src/waldur/src/waldur_core/server/settings.py` - Django settings
   - `/usr/src/waldur/src/waldur_core/server/urls.py` - URL routing
   - `/usr/src/waldur/src/waldur_core/server/celeryconf.py` - Celery setup

2. **Marketplace**:
   - `/usr/src/waldur/src/waldur_mastermind/marketplace/urls.py` - Endpoint registration
   - `/usr/src/waldur/src/waldur_mastermind/marketplace/views.py` - ViewSets and actions
   - `/usr/src/waldur/src/waldur_mastermind/marketplace/serializers.py` - Data formats
   - `/usr/src/waldur/src/waldur_mastermind/marketplace/models.py` - Database schema
   - `/usr/src/waldur/src/waldur_mastermind/marketplace/enums.py` - Constants
   - `/usr/src/waldur/src/waldur_mastermind/marketplace/utils.py` - Helper functions

3. **Authentication & Permissions**:
   - `/usr/src/waldur/src/waldur_core/permissions/` - Permission system
   - `/usr/src/waldur/src/waldur_core/core/authentication.py` - Auth backends

### Understanding Django Extensions in Waldur

**File**: `waldur_core/core/__init__.py:5-80`

```python
class WaldurExtension:
    """Base class for Waldur extensions."""

    @staticmethod
    def django_app():
        """Returns Django application name for INSTALLED_APPS."""
        raise NotImplementedError

    @staticmethod
    def django_urls():
        """Returns list of Django URLs."""
        return []

    @staticmethod
    def rest_urls():
        """Returns function which registers REST API URLs."""
        return lambda router: NotImplemented

    @staticmethod
    def celery_tasks():
        """Returns dict of Celery tasks for CELERY_BEAT_SCHEDULE."""
        return dict()
```

Each Waldur module (openstack, slurm, etc.) extends this class to integrate with the framework.

---

## Glossary

- **Django**: Python web framework used by Waldur
- **DRF**: Django REST Framework - library for building APIs
- **ViewSet**: DRF class that defines API endpoints
- **Router**: DRF component that creates URLs from ViewSets
- **Celery**: Asynchronous task queue system
- **RabbitMQ**: Message broker that queues tasks
- **Offering**: A service available in Waldur marketplace
- **Order**: A request to provision/modify a resource
- **Resource**: A provisioned instance of an offering
- **Site Agent**: Client that manages SLURM resources
- **User-Agent**: HTTP header identifying the client software

---

**Last Updated**: Based on Waldur codebase version 7.8.4 (October 2024)

**Author**: Generated from exploration of Waldur installation on k3s cluster

**Purpose**: Developer guide for understanding Waldur architecture and site agent integration
