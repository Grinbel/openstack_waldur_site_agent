# Ticket: OpenStack Plugin for waldur-site-agent -- Collaboration Request

**From**: OpenStack Plugin Team (waldur-site-agent-openstack)
**To**: Waldur / waldur-site-agent Team
**Date**: 2026-02-12
**Subject**: New OpenStack backend plugin -- issues found in agent, questions, and collaboration proposal

---

## 1. Who We Are & What We Built

We are developing an **OpenStack backend plugin** for `waldur-site-agent` that synchronizes Waldur marketplace resources to **OpenStack Keystone/Nova/Cinder**.

### Plugin summary

| Item | Value |
|------|-------|
| Package | `waldur-site-agent-openstack` v0.1.0 |
| Entry point | `openstack = "waldur_site_agent_openstack.backends:OpenStackBackend"` |
| Depends on | `waldur-site-agent >= 0.7.8`, `openstacksdk` |
| Implements | `BaseBackend`, `BaseClient`, `AbstractUsernameManagementBackend` |
| Source | `pyproject.toml` lines 1-34 |

### What works today

- **User sync** (`membership_sync_backend`): add/remove users to OpenStack projects via Keystone
- **Order processing** (`order_processing_backend`): create/delete OpenStack projects
- **Username management** (`username_management_backend`): generate usernames via Keystone
- **Event processing**: real-time STOMP event handling (tested end-to-end)
- **Component loading**: `waldur_site_load_components` loads both `usage` and `limit` type components to Waldur

### What we're implementing next

- **Quota management**: `set_resource_limits()` / `get_resource_limits()` via Nova/Cinder APIs (using `openstacksdk`)
- **`_collect_resource_limits()`**: following the SLURM pattern at `wsa/plugins/slurm/waldur_site_agent_slurm/backend.py:157-186`
- **Usage reporting**: `_get_usage_report()` with `TOTAL_ACCOUNT_USAGE` structure

---

## 2. Issues Found in waldur-site-agent

During our implementation we studied the agent code in depth (v0.7.0) and found several issues that affect our plugin and likely any non-SLURM backend. We present them below with file paths and line numbers for easy verification.

---

### Issue #1: `load_components_to_waldur()` sends only 5 of 18 available fields

**File**: `wsa/waldur_site_agent/common/utils.py`, lines 512-518

```python
component = OfferingComponentRequest(
    billing_type=BillingTypeEnum(accounting_type),
    type_=component_type,
    name=label,
    measured_unit=component_info["measured_unit"],
    limit_amount=limit_amount,
)
```

The `OfferingComponentRequest` model (from `waldur_api_client`) supports **18 fields**:

| Field | Sent? | Impact when missing |
|-------|-------|---------------------|
| `billing_type` | Yes | -- |
| `type_` | Yes | -- |
| `name` | Yes | -- |
| `measured_unit` | Yes | -- |
| `limit_amount` | Yes | -- |
| **`unit_factor`** | **No** | Waldur cannot convert between display units and backend units |
| **`min_value`** | **No** | Frontend order form has no lower bound for user input |
| **`max_value`** | **No** | Frontend order form has no upper bound for user input |
| **`max_available_limit`** | **No** | Frontend cannot show available capacity |
| **`default_limit`** | **No** | Frontend cannot pre-fill a default value for limit components |
| **`description`** | **No** | No description shown to end users |
| **`limit_period`** | **No** | No billing period context (month/annual/total) |
| **`article_code`** | **No** | -- |
| **`is_boolean`** | **No** | -- |
| **`is_prepaid`** | **No** | -- |
| **`overage_component`** | **No** | -- |
| **`min_prepaid_duration`** | **No** | -- |
| **`max_prepaid_duration`** | **No** | -- |

**Impact**: For `billing_type="limit"` components (where users choose their own quotas), the missing fields `min_value`, `max_value`, `default_limit`, and `max_available_limit` are critical for the Waldur frontend to render a usable order form. Without them, the frontend likely shows either an unconstrained input field or fails to render the component at all.

**Proposal**: The agent's `load_components_to_waldur()` should read these fields from the YAML config and pass them through. The YAML config already supports arbitrary keys per component -- the agent just needs to map them.

---

### Issue #2: Limit-type components are never updated after creation

**File**: `wsa/waldur_site_agent/common/utils.py`, lines 476-503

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

**Proposal**: Update limit-type components the same way usage-type components are updated (lines 486-498).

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

### Issue #4: `_post_process_order()` adds users AFTER marking order as DONE

**File**: `wsa/waldur_site_agent/common/processors.py`, lines 540-544 and 849-867

```python
# Line 540-544: order is marked DONE first
if order_is_done:
    logger.info("Marking order as done")
    marketplace_orders_set_state_done.sync_detailed(...)

# Line 549-556: then _post_process_order runs
order = marketplace_orders_retrieve.sync(...)
self._post_process_order(order)
```

In `_post_process_order` (line 849-867), users are added to the resource **after** the order is already marked DONE. If user creation fails (e.g., OpenStack Keystone is temporarily unavailable), the order is already DONE and the user addition is silently lost.

**Question**: Should user addition happen before `set_state_done`, or should there be a retry/error-reporting mechanism?

---

### Issue #5: `_check_usage_anomaly()` blocks legitimate usage decreases

**File**: `wsa/waldur_site_agent/common/processors.py`, lines 1591-1627

```python
if current_usage < existing_usage:
    logger.error(
        "Usage anomaly detected for component %s: "
        "Current usage %s is lower than existing usage %s",
        component_type, current_usage, existing_usage,
    )
    return True  # blocks the usage report
```

This function **blocks** any usage report where current usage is lower than previously reported usage. For OpenStack, this is a legitimate scenario:

- User deletes VMs -> CPU/RAM usage decreases
- User deletes volumes -> storage usage decreases
- Admin resizes instances -> resource counts change

The function raises `UsageAnomalyError` which also **blocks all per-user usage reporting** for that resource (line 1766-1768).

**Question**: Can this behavior be made configurable per backend? For OpenStack, usage decrease is normal. Perhaps an option like `allow_usage_decrease: true` in the offering config?

---

### Issue #6: `usages.pop("TOTAL_ACCOUNT_USAGE")` crashes if key is missing

**File**: `wsa/waldur_site_agent/common/processors.py`, line 1759

```python
total_usage = usages.pop("TOTAL_ACCOUNT_USAGE")
```

Hard `.pop()` without a default value. If the backend's `_get_usage_report()` returns a dict without the `"TOTAL_ACCOUNT_USAGE"` key, this crashes with `KeyError`.

**Proposal**: Use `usages.pop("TOTAL_ACCOUNT_USAGE", {})` or raise a clear error message.

---

### Issue #7: Usage submission silently drops components with mismatched type keys

**File**: `wsa/waldur_site_agent/common/processors.py`, lines 1654-1667

```python
usage_objects = [
    ComponentUsageItemRequest(type_=component, amount=str(amount))
    for component, amount in total_usage.items()
    if component in component_types  # <-- silent filter
]
```

If the backend reports usage with component type keys that don't exactly match the Waldur component types (case mismatch, key naming difference), those components are **silently dropped**. There's a warning log (line 1644-1647) but no error -- usage is simply lost.

**Impact**: For OpenStack, Nova/Cinder use different naming conventions than what might be in the YAML config (e.g., `cores` vs `vCPU`, `ram` vs `RAM`). This requires careful key mapping in the plugin, and any mismatch is invisible.

---

### Issue #8: Hardcoded "SLURM" string in agent code

**File**: `wsa/waldur_site_agent/common/processors.py`, line 1711

```python
logger.warning(
    "No usage for Waldur component %s is found in SLURM user usage report",
    component_type,
)
```

The word "SLURM" is hardcoded in a log message inside the generic `OfferingUsageProcessor` class. This is confusing for non-SLURM backends.

**File**: `wsa/waldur_site_agent/backend/utils.py`, line 57

```python
def prettify_limits(limits: dict[str, int], slurm_tres: dict) -> str:
```

The parameter name `slurm_tres` is SLURM-specific but the function is used generically by `BaseBackend._setup_resource_limits()` (line 300).

**Proposal**: Rename to generic names (e.g., `backend_components`).

---

### Issue #9: `get_usage_based_limits()` docstring mentions SLURM-specific units

**File**: `wsa/waldur_site_agent/backend/utils.py`, lines 44-54

```python
def get_usage_based_limits(resource_limits: dict) -> dict[str, int]:
    """Returns dictionary of limits for usage-based computing resources.

    The limits converted to SLURM-readable values.
    I.e. CPU-minutes, MB-minutes.
    """
```

The function itself is generic, but the docstring says "SLURM-readable values" and "CPU-minutes, MB-minutes". This is misleading for OpenStack where limits are cores, MB, GB.

---

### Issue #10: TODO comment about SLURM-specific order processing

**File**: `wsa/waldur_site_agent/common/processors.py`, line 539

```python
# TODO: no need for update of orders for marketplace SLURM offerings
```

This TODO suggests the UPDATE order flow may be SLURM-specific or incomplete. We need clarification on whether UPDATE orders are fully supported for generic backends.

---

### Issue #11: `unit_factor` is not passed back to Waldur during `extend_backend_components()`

**File**: `wsa/waldur_site_agent/common/utils.py`, lines 430-439

```python
component_info = {
    "limit": remote_component_info.limit_amount,
    "measured_unit": remote_component_info.measured_unit,
    "unit_factor": remote_component_info.unit_factor or 1,
    "accounting_type": remote_component_info.billing_type,
    "label": remote_component_info.name,
}
```

This function syncs Waldur -> local config. It reads `unit_factor` from Waldur correctly. But the reverse direction (`load_components_to_waldur()`, Issue #1) does **not** send `unit_factor` to Waldur. So there's a one-way gap:

- If a plugin defines `unit_factor` in its config, it never reaches Waldur.
- If an admin sets `unit_factor` in Waldur's UI, it gets pulled back to the plugin correctly.

This creates a confusing asymmetry.

---

### Issue #12: `_collect_resource_limits()` pattern requires documentation

**File**: `wsa/waldur_site_agent/backend/backends.py`, lines 82-86

```python
@abstractmethod
def _collect_resource_limits(
    self, waldur_resource: WaldurResource
) -> tuple[dict[str, int], dict[str, int]]:
    """Collect limits for backend and waldur separately."""
```

The docstring is one line. The return type `tuple[dict, dict]` is not documented:
- What is the first dict? (Answer from SLURM: backend-native limits to apply via `set_resource_limits()`)
- What is the second dict? (Answer from SLURM: limits to report back to Waldur via `set_limits` API)
- When should they differ? (Answer: for `usage`-type components, backend gets `limit * unit_factor`, Waldur gets raw `limit`)

We figured this out by reading the SLURM plugin. Better documentation would help plugin developers.

---

## 3. Questions for the Waldur Team

### Q1: Limit-type components in the frontend order form

When the agent creates a component with `billing_type="limit"` but **without** `min_value`, `max_value`, `default_limit`, `max_available_limit`:

1. Does the Waldur frontend render an order form input for this component?
2. If yes, what constraints apply? (Is the input unbounded? Does it accept 0?)
3. What is the expected user experience?

We believe these fields are **critical** for limit-type components to work properly in the frontend. Can you confirm?

### Q2: Is there a plan to make the agent backend-agnostic?

We found several SLURM-specific references in the generic agent code (Issues #8, #9, #10). Is there a roadmap to make the agent fully backend-agnostic? We'd be happy to contribute patches.

### Q3: Should `unit_factor` conversion happen in the agent or the plugin?

Currently the SLURM plugin handles `unit_factor` conversion in its own `set_resource_limits()` override (Issue #3). Should this be standardized in the agent's base layer so all plugins get it for free?

### Q4: Can `_check_usage_anomaly()` be configurable?

For OpenStack, usage decreases are normal (VMs get deleted). Can we add a per-offering or per-backend flag to disable the anomaly check? (Issue #5)

### Q5: What is the recommended way to handle the `TOTAL_ACCOUNT_USAGE` key?

The agent hard-pops `TOTAL_ACCOUNT_USAGE` from the usage dict (Issue #6). Is this the only required key? Are there other expected keys? What structure should `_get_usage_report()` return for non-SLURM backends?

### Q6: Are you interested in our plugin?

We're building this for a production deployment (OpenStack + Waldur at cloud-esr.fr). We'd love to:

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

The agent's `load_components_to_waldur()` would read these and pass them to `OfferingComponentRequest`. This is backward-compatible -- existing configs without these fields continue to work.

---

## 5. Summary Table

| # | Issue | Severity | Type |
|---|-------|----------|------|
| 1 | Only 5/18 fields sent to OfferingComponentRequest | High | Bug/Enhancement |
| 2 | Limit-type components never updated | Medium | Bug |
| 3 | No unit_factor conversion in UPDATE order flow | High | Bug |
| 4 | Users added after order marked DONE | Medium | Race condition |
| 5 | Usage anomaly check blocks legitimate decreases | High | Design issue |
| 6 | Hard pop of TOTAL_ACCOUNT_USAGE | Low | Bug |
| 7 | Silent drop of mismatched component types | Medium | Design issue |
| 8 | Hardcoded "SLURM" in generic code | Low | Cleanup |
| 9 | SLURM-specific docstrings in generic utils | Low | Cleanup |
| 10 | TODO about SLURM-specific order processing | Low | Clarification needed |
| 11 | unit_factor not passed to Waldur (one-way gap) | Medium | Bug |
| 12 | Undocumented _collect_resource_limits contract | Medium | Documentation |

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

### Entry points (pyproject.toml)

```toml
[project.entry-points."waldur_site_agent.backends"]
openstack = "waldur_site_agent_openstack.backends:OpenStackBackend"

[project.entry-points."waldur_site_agent.username_management_backends"]
openstack_keystone = "waldur_site_agent_openstack.backends:OpenStackUsernameManagementBackend"
```

---

## 7. Next Steps

1. **Short term**: We will work around agent issues in our plugin where possible (unit_factor conversion, TOTAL_ACCOUNT_USAGE key handling).
2. **Medium term**: We'd like to submit PRs for the generic fixes (Issues #1, #2, #3, #6, #8, #9, #11).
3. **Long term**: We'd like to contribute the OpenStack plugin as an official backend alongside SLURM.

We look forward to your feedback and are happy to discuss any of these items in detail.
