# OpenStack Plugin for waldur-site-agent -- Feedback/collaboration Request

**From**: Grinbel (waldur-site-agent-openstack)
**To**: Waldur / waldur-site-agent Team

**Subject**: New OpenStack backend plugin for the agent-- minor potential issues found in agent, questions, and contribution proposal

Link to the repo: https://github.com/Grinbel/owsa_public/

---

## 1. Who am i & What i built

My name is Ahcene, i am a developer, working actually for the french federal cloud CRD (CLOUD RESEARCH & DATA), and we are interested in using waldur and the site agent at large scale, We are developing an **OpenStack plugin** for `waldur-site-agent` that synchronizes Waldur marketplace resources to **OpenStack Keystone/Nova/Cinder.** 
We find Waldur features amazing, we tried the native OpenStack plugin but we needed to have more control over the interaction with OpenStack.

The main pain point was that we needed to synchronize all users on waldur side with OpenStack, so the users can have an existence on OpenStack side inside the Tenants of the projects they belong to.

The idea is to keep people free of interacting directly with openstack if they want.
I am aware we could implement this directly into the native plugin potentially.
But since we will need the agent in a near future for more integrations we decided to spend some time exploring it.  
We have for know just a small POC and we seek your advices for the coming steps

### Plugin summary

| Item | Value |
|------|-------|
| Package | `waldur-site-agent-openstack` v0.1.0 |
| Entry point | `openstack = "waldur_site_agent_openstack.backends:OpenStackBackend"` |
| Depends on | `waldur-site-agent >= 0.7.8`, `openstacksdk` (incoming use of the sdk) |
| Implements | `BaseBackend`, `BaseClient`, `AbstractUsernameManagementBackend` |

### What works today

- **User sync** (`membership_sync_backend`): add/remove users to OpenStack projects via Keystone
- **Order processing** (`order_processing_backend`): create/delete OpenStack projects
- **Username management** (`username_management_backend`): generate usernames via Keystone
- **Event processing**: real-time STOMP event handling (tested end-to-end)
- **Component loading**: `waldur_site_load_components` loads both `usage` and `limit` type components to Waldur 

### What we're implementing next

- More affinate control on quotas for storage, network, and compute ressources and reporting of ressources consumption on openstack: 
- **Quota management**: `set_resource_limits()` / `get_resource_limits()` via Nova/Cinder APIs (using `openstacksdk`)
- **`_collect_resource_limits()`**: following the SLURM pattern at `wsa/plugins/slurm/waldur_site_agent_slurm/backend.py:157-186`
- **Usage reporting**: `_get_usage_report()`

---

## 2. Issues Found in waldur-site-agent

During our implementation we studied the agent code and found some issues that affect our plugin and likely any non-SLURM backend. We present them below with file paths and line numbers for easy verification.

---

### Issue #1: `load_components_to_waldur()` sends only 5 of 18 available fields

**File**: `wsa/waldur_site_agent/common/utils.py`

```python
component = OfferingComponentRequest(
    billing_type=BillingTypeEnum(accounting_type),
    type_=component_type,
    name=label,
    measured_unit=component_info["measured_unit"],
    limit_amount=limit_amount,
)
```

The `OfferingComponentRequest` model (from `waldur_api_client`) supports **18 fields**: Even though i am aware this fields may concern more SLURM usecases, since we are considering to adopt the agent for various usecases not only OpenStack, we would like to know how much flexibility we can have with the agent.
We are aware also that the limit-period and limit amount can be applied on frontend after component creation, but only for usage based components

| Fields of the OfferingComponentRequest

| `billing_type`
| `type`
| `name`
| `measured_unit`
| `limit_amount`
| **`unit_factor`**
| **`min_value`** 
| **`max_value`** 
| **`max_available_limit`**
| **`default_limit`**
| **`description`**
| **`limit_period`**
| **`article_code`** 
| **`is_boolean`** 
| **`is_prepaid`**
| **`overage_component`** 
| **`min_prepaid_duration`** 
| **`max_prepaid_duration`** 


**Proposal**: It would be great if the agent loads all this fields from the yaml config file and passes them to waldur, it would be event better to have more freedom on the fields we can display on the deployment page of the offering.

---

### Issue #2: Usage Based components can be updatted but Limit-type components are never updated after creation.

**File**: `wsa/waldur_site_agent/common/utils.py`, in load_components_to_waldur() lines 584-607 approx

```python
if component_type in waldur_offering_components:
    if component_info["accounting_type"] == "usage":
        # ... updates the existing component
    else:
        logger.info(
            "Offering component %s already exists, skipping creation.",
            component_type,
        )
```

When a `limit`-type component already exists in Waldur, the agent **skips it entirely**. Only `usage`-type components get updated. This means:

- If we change `limit_amount`, `min_value`, `max_value`, or `unit_factor` in the config, the change is **never propagated** to Waldur.
- The only way to update a limit component is to delete it from Waldur manually and re-run `waldur_site_load_components`.

**Proposal**: Update limit-type components the same way usage-type components are updated.

---

### Issue #3: `_process_update_order()` passes raw limits without `unit_factor` conversion

**File**: `wsa/waldur_site_agent/common/processors.py`, line 815

```python
self.resource_backend.set_resource_limits(waldur_resource_backend_id, new_limits.to_dict())
```

When a user updates limits in Waldur (UPDATE order), the `new_limits` dict comes directly from the Waldur API in **Waldur display units**. The agent passes them directly to `backend.set_resource_limits()` **without applying `unit_factor` conversion**.

The SLURM plugin works around this by overriding `set_resource_limits()` in its own backend class (`wsa/plugins/slurm/waldur_site_agent_slurm/backend.py:398-405`):

```python
def set_resource_limits(self, resource_backend_id: str, limits: dict[str, int]) -> None:
    converted_limits = {
        key: value * self.backend_components[key]["unit_factor"]
        for key, value in limits.items()
    }
    super().set_resource_limits(resource_backend_id, converted_limits)
```

**Question**: Should this conversion happen in the agent's base layer (`BaseBackend.set_resource_limits()` or in the processor) rather than requiring every plugin to re-implement it?

---

---

---

### Issue #4: Hardcoded "SLURM" string in agent code and SLURM logo by default for agents on frontend

**File**: `wsa/waldur_site_agent/common/processors.py`,

```python
logger.warning(
    "No usage for Waldur component %s is found in SLURM user usage report",
    component_type,
)
```

**File**: `wsa/waldur_site_agent/backend/utils.pu`

```python
def prettify_limits(limits: dict[str, int], slurm_tres: dict) -> str:
```

The parameter name `slurm_tres` is SLURM-specific but the function is used generically by `BaseBackend._setup_resource_limits()` (line 468 approx).

The word "SLURM" is hardcoded in some places inside the generic `OfferingUsageProcessor` class. I noticed also that the agent offering got a SLURM logo by default on frontend.

**Proposal**: Rename to generic names (e.g., `backend_components`).

---

### Issue #5: `get_usage_based_limits()` docstring mentions SLURM-specific units

**File**: `wsa/waldur_site_agent/backend/utils.py`, lines 44-54

```python
def get_usage_based_limits(resource_limits: dict) -> dict[str, int]:
    """Returns dictionary of limits for usage-based computing resources.

    The limits converted to SLURM-readable values.
    I.e. CPU-minutes, MB-minutes.
    """
```

The function itself is generic, but the docstring says "SLURM-readable values" and "CPU-minutes, MB-minutes". It would be great if it's not slurm specific.

---
---

### Issue #6: `_collect_resource_limits()` pattern requires documentation

**File**: `wsa/waldur_site_agent/backend/backends.py`, lines 82-86

```python
@abstractmethod
def _collect_resource_limits(
    self, waldur_resource: WaldurResource
) -> tuple[dict[str, int], dict[str, int]]:
    """Collect limits for backend and waldur separately."""
```

We figured out some clues about this dicts by reading the SLURM plugin. 
Better documentation on this aspects would be appreciated (relation between ressource_limits / accounting types / billing types / plans / quotas /).

---

## 3. Questions for the Waldur Team

### Q1: Is there a plan to make the agent backend-agnostic?

We found several SLURM-specific references in the generic agent code. Is there a roadmap to make the agent fully backend-agnostic? We'd be happy to contribute patches.

### Q2: Should `unit_factor` conversion happen in the agent or the plugin?

Currently the SLURM plugin handles `unit_factor` conversion in its own `set_resource_limits()` override (Issue #3). Should this be standardized in the agent's base layer so all plugins get it for free?


### Q3: Once a user is synchronized on OpenStack side, can we send back custom Logs to the user on Waldur ? 
### Q4: Are you interested in our plugin?

We're building this for a potential production deployment. We'd love to:
0. have your opinion on how a production ready plugin should look like, if this is the best way to interact with OpenStack in a custom way.
1. Contribute the plugin upstream as an official backend (alongside SLURM)
2. Contribute fixes for the generic issues listed above
3. Discuss architectural improvements for multi-backend support

---

## 4. Proposed Config Extension for Limit-Type Components

To support the missing fields (Issue #1), we propose extending the YAML component config:

```yaml
backend_components:
  vcpu:
    type: "vcpu"
    name: "Virtual CPUs"
    measured_unit: "cores"
    accounting_type: "limit"
    label: "vCPU"
    limit: 128              # existing
    unit_factor: 1           # existing
    # NEW fields below:
    min_value: 1
    max_value: 128
    default_limit: 4
    max_available_limit: 128
    description: "Number of virtual CPU cores"
    limit_period: "month"
```

The agent's `load_components_to_waldur()` would read these and pass them through `OfferingComponentRequest` to Waldur.

---

## 5. Summary Table

| # | Issue | Severity | Type |
|---|-------|----------|------|
| 1 | Only 5/18 fields sent to OfferingComponentRequest | Minor | Bug/Enhancement |
| 2 | Limit-type components never updated | Medium | Bug |
| 3 | No unit_factor conversion in UPDATE order flow | High | Bug |
| 4 | Hardcoded "SLURM" in generic code | Low | Cleanup |
| 5 | SLURM-specific docstrings in generic utils | Low | Cleanup |
| 6 | Undocumented _collect_resource_limits contract | Medium | Documentation |

---

## 6. Our Plugin Architecture (for reference)

```
waldur-site-agent (upstream, v0.7.0)
  └── waldur-site-agent-openstack (our plugin, v0.1.0)
      ├── OpenStackBackend(BaseBackend)
      │   ├── create_resource()      -> Creates OpenStack project (Keystone)
      │   ├── delete_resource()      -> Deletes OpenStack project
      │   ├── add_users_to_resource()    -> Creates user + assigns role
      │   ├── remove_users_from_resource() -> Revokes role
      │   ├── _collect_resource_limits()   -> [TODO] Nova/Cinder quotas
      │   └── _get_usage_report()          -> [TODO] Nova/Cinder metrics
      │
      ├── OpenStackClient(BaseClient)
      │   ├── Uses openstacksdk (openstack.Connection)
      │   ├── set_resource_limits()  -> [TODO] Nova/Cinder quota API
      │   └── get_resource_limits()  -> [TODO] Nova/Cinder quota API
      │
      └── OpenStackUsernameManagementBackend(AbstractUsernameManagementBackend)
          └── generate_username()    -> Generates usernames via Keystone lookup
```

---

We look forward to your feedback and are happy to discuss any of these items in detail.
