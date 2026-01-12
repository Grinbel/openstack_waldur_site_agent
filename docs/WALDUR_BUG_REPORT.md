## Bug: 404 Error When Updating Offering Components - Wrong UUID Parameter

### Summary
The `load_components_to_waldur` function in `waldur_site_agent/common/utils.py` fails to update existing offering components with a 404 error: `"No Offering matches the given query"`. The root cause is that the update endpoint is being called with the component UUID instead of the offering UUID.

### Environment
- waldur-site-agent: >= 0.7.8
- Python: 3.11
- Using waldur-site-agent with OpenStack plugin

### Steps to Reproduce
1. Load components into Waldur for the first time (succeeds)
2. Re-run the agent to update existing components
3. Observe 404 error when trying to update components with `accounting_type: "usage"`

### Error Log
```
[INFO] Offering component vCPU already exists, updating limit from None to None vcpu.
[ERROR] Unexpected status code: 404

Response content:
{"detail":"No Offering matches the given query."}

URL:
http://<waldur-host>/api/marketplace-provider-offerings/4db563f5-6476-48f8-8d91-328ff43aecaf/update_offering_component/

Traceback:
  File "waldur_site_agent/common/utils.py", line 494, in load_components_to_waldur
    marketplace_provider_offerings_update_offering_component.sync_detailed(
```

### Root Cause

In `waldur_site_agent/common/utils.py` around line 494-498:

```python
# BUG: Using component UUID instead of offering UUID
marketplace_provider_offerings_update_offering_component.sync_detailed(
    client=waldur_rest_client,
    uuid=existing_component.uuid,  # ❌ WRONG: component UUID
    body=component_update_body,
)
```

The API endpoint expects the **offering UUID** in the path:
```
/api/marketplace-provider-offerings/{offering_uuid}/update_offering_component/
```

However, the code passes `existing_component.uuid` (component UUID) instead of `offering_uuid`.

Compare this to the **create** component call at line 519-521, which correctly uses the offering UUID:

```python
# CORRECT: Using offering UUID
marketplace_provider_offerings_create_offering_component.sync_detailed(
    client=waldur_rest_client,
    uuid=offering_uuid,  # ✅ CORRECT: offering UUID
    body=component
)
```

### Fix

Change line 496 in `waldur_site_agent/common/utils.py`:

```python
# Before (incorrect)
uuid=existing_component.uuid,

# After (correct)
uuid=offering_uuid,
```

The component UUID is already included in the request body (line 487), so it doesn't need to be in the URL path.

### Additional Note on Sum-Type Components

I also encountered issues with components that have `accounting_type: "sum"`. These components prevented synchronization entirely. After changing them to `accounting_type: "usage"`, the synchronization worked correctly (after applying the fix above).

It would be helpful to either:
1. Add proper support for sum-type components in the update logic
2. Document which accounting types are supported for component updates
3. Log a clear warning when unsupported accounting types are encountered

### Expected Behavior

When re-running the agent with existing components:
- Components should be updated successfully when their limits change
- The agent should use the offering UUID (not component UUID) when calling the update endpoint
- Log should show: "✓ Component updated successfully"

### Current Behavior

- Agent detects existing components correctly
- Attempts to update them but uses wrong UUID parameter
- Fails with 404 error
- Components are never updated in Waldur
