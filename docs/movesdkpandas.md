# Plan: Full Migration to openstacksdk + Quota/Limits Implementation

## Context

The OpenStack plugin for waldur-site-agent currently only integrates with Keystone (identity) via `python-keystoneclient`. Three critical methods are stubs that return empty data:
- `_collect_resource_limits()` in backends.py:381 - returns `{}, {}`
- `set_resource_limits()` / `get_resource_limits()` in openstack_client.py:373/396 - log warnings
- `_get_usage_report()` in backends.py:669 - returns empty dict

The goal is to:
1. **Migrate entirely to `openstacksdk`** (unified OpenStack SDK) replacing `python-keystoneclient`
2. **Implement quota management** for Nova (compute: cores, ram, instances) and Cinder (storage: gigabytes, volumes, snapshots)
3. **Implement `_collect_resource_limits()`** with clean dual-mode handling (accounting_type "limit" vs "usage")
4. **Prepare `_get_usage_report()`** with proper structure + zero/stub values (another team provides real consumption later)

---

## Architecture After Migration

```
OpenStackBackend (backends.py)
  |-- config: OpenStackConfig (config.py)
  |-- client: OpenStackClient (openstack_client.py) - implements BaseClient
        |-- _conn: openstack.Connection (lazy-initialized, shared for all services)
        |-- conn.identity -> Keystone (projects, users, roles, domains)
        |-- conn.compute -> Nova (quota set/get)
        |-- conn.block_storage -> Cinder (quota set/get)
```

**Removed**: `keystone_client.py` (entirely replaced by openstacksdk calls in OpenStackClient)

---

## Implementation Steps

### Step 1: Create `exceptions.py` (new file)

**File**: `waldur_site_agent_openstack/exceptions.py`

Replace `KeystoneClientError` from the deleted `keystone_client.py`:
```python
class OpenStackClientError(Exception):
    """Error in OpenStack client operations."""
    pass
```

### Step 2: Create `quota_mapping.py` (new file)

**File**: `waldur_site_agent_openstack/quota_mapping.py`

Clean separation of the Waldur component name <-> OpenStack quota attribute mapping:

```python
# Waldur component key -> (openstack_service, openstack_quota_attribute)
COMPONENT_QUOTA_MAPPING = {
    # Compute (Nova)
    "vcpu": ("compute", "cores"),
    "vcpu2": ("compute", "cores"),
    "vCPU": ("compute", "cores"),
    "ram": ("compute", "ram"),         # MB
    "ram2": ("compute", "ram"),
    "RAM": ("compute", "ram"),
    "instances": ("compute", "instances"),
    # Block Storage (Cinder)
    "storage": ("block_storage", "gigabytes"),
    "storage2": ("block_storage", "gigabytes"),
    "Stockage_chaud": ("block_storage", "gigabytes"),
    "volumes": ("block_storage", "volumes"),
    "snapshots": ("block_storage", "snapshots"),
}
```

Plus helper functions:
- `split_limits_by_service(limits_dict)` -> `(compute_quotas, storage_quotas)`
- `map_component_to_quota(component_key)` -> `(service, quota_attr) | None`

### Step 3: Update `pyproject.toml`

**File**: `pyproject.toml`

- Replace `"python-keystoneclient>=5.0.0"` with `"openstacksdk>=3.0.0"`
- Bump version to `"0.2.0"`

### Step 4: Update `config.py`

**File**: `waldur_site_agent_openstack/config.py`

- Rename `get_keystone_auth_params()` to `get_connection_params()` returning openstacksdk-compatible kwargs
- No new fields needed (all auth fields already present)

### Step 5: Rewrite `openstack_client.py` (major rewrite)

**File**: `waldur_site_agent_openstack/openstack_client.py`

Constructor changes from `OpenStackClient(keystone_client)` to `OpenStackClient(config)`:
```python
class OpenStackClient(BaseClient):
    def __init__(self, config: OpenStackConfig):
        self.config = config
        self._conn = None  # lazy init

    @property
    def conn(self) -> openstack.Connection:
        if self._conn is None:
            self._conn = openstack.connect(**self.config.get_connection_params())
        return self._conn
```

**Migrate all Keystone operations** (current self.keystone.X -> self.conn.identity.X):

| Old (keystoneclient) | New (openstacksdk) |
|---|---|
| `keystone.get_domain(name)` | `conn.identity.find_domain(name)` |
| `keystone.ensure_domain(name)` | find then create if None |
| `keystone.get_project(name)` | `conn.identity.find_project(name, domain_id=...)` |
| `keystone.create_project(name, desc)` | `conn.identity.create_project(name=, domain_id=, description=)` |
| `keystone.delete_project(name)` | `conn.identity.delete_project(project.id)` |
| `keystone.enable/disable_project` | `conn.identity.update_project(id, is_enabled=True/False)` |
| `keystone.get_user(name)` | `conn.identity.find_user(name, domain_id=...)` |
| `keystone.ensure_user(name, email)` | find then create if None |
| `keystone.get_role(name)` | `conn.identity.find_role(name)` |
| `keystone.ensure_role(name)` | find then create if None |
| `keystone.assign_role(user, project, role)` | `conn.identity.assign_project_role_to_user(project_id, user_id, role_id)` |
| `keystone.revoke_role(...)` | `conn.identity.unassign_project_role_from_user(...)` |
| `keystone.role_assignments.list(user, project)` | `conn.identity.role_assignments_filter(user_id=, project_id=)` |

**Implement quota methods** (replacing stubs):

Helper: `_resolve_project_id(resource_id)` - resolves project name to UUID (quota APIs need UUID).

`set_resource_limits(resource_id, limits_dict)`:
- Split limits by service using quota_mapping
- Call `conn.compute.update_quota_set(project_id, **compute_quotas)` for Nova
- Call `conn.block_storage.update_quota_set(project_id, **storage_quotas)` for Cinder

`get_resource_limits(resource_id)`:
- Query `conn.compute.get_quota_set(project_id)` for Nova quotas
- Query `conn.block_storage.get_quota_set(project_id)` for Cinder quotas
- Map back to Waldur component names

**Exception handling**: Replace `keystoneclient.exceptions.Conflict` with `openstack.exceptions.ConflictException`.

### Step 6: Delete `keystone_client.py`

Remove the entire file. All functionality has been migrated to `openstack_client.py`.

### Step 7: Implement `_collect_resource_limits()` in `backends.py`

**File**: `waldur_site_agent_openstack/backends.py` (replace lines 381-401)

Follow the SLURM reference pattern exactly (`/home/debian/wsa/plugins/slurm/waldur_site_agent_slurm/backend.py:157-186`):

```python
def _collect_resource_limits(self, waldur_resource):
    from waldur_site_agent.backend.utils import get_usage_based_limits

    allocation_limits = {}

    # 1. Usage-based: get limits from config (limit * unit_factor)
    usage_based_limits = get_usage_based_limits(self.backend_components)

    # 2. Limit-based: identify components where user chooses the limit
    limit_based_components = [
        comp for comp, data in self.backend_components.items()
        if data.get("accounting_type") == "limit"
    ]

    # 3. Get user-chosen limits from Waldur resource
    waldur_resource_limits = waldur_resource.limits.to_dict() if waldur_resource.limits else {}

    # 4. Apply usage-based limits (from config)
    allocation_limits.update(usage_based_limits)

    # 5. Apply limit-based limits (from user * unit_factor)
    for key in limit_based_components:
        if key in waldur_resource_limits:
            allocation_limits[key] = (
                waldur_resource_limits[key] * self.backend_components[key].get("unit_factor", 1)
            )

    # 6. Set waldur limits for usage-based to config max
    for key in usage_based_limits:
        waldur_resource_limits[key] = self.backend_components[key]["limit"]

    return allocation_limits, waldur_resource_limits
```

### Step 8: Implement `_get_usage_report()` stub in `backends.py`

**File**: `waldur_site_agent_openstack/backends.py` (replace lines 669-702)

Return proper structure with zero values, matching expected format:
```python
{
    "backend_id": {
        "TOTAL_ACCOUNT_USAGE": {"vcpu": 0, "ram": 0, "storage": 0},
        "user1": {"vcpu": 0, "ram": 0, "storage": 0},
    }
}
```

Uses `self.client.list_resource_users()` to get actual users from project role assignments, and `self.backend_components.keys()` for component keys.

### Step 9: Update `backends.py` constructor + imports + cleanup

**File**: `waldur_site_agent_openstack/backends.py`

- Remove import of `KeystoneClient` and `KeystoneClientError`
- Add import of `OpenStackClientError` from new exceptions module
- Change `__init__` to: `self.client = OpenStackClient(self.config)` (remove `self.keystone_client`)
- Remove dead `_create_resource_in_backend()` method (lines 288-379) - never called by BaseBackend framework
- Update `OpenStackUsernameManagementBackend` to use `OpenStackClient(config)` directly

### Step 10: Update `utils.py`

**File**: `waldur_site_agent_openstack/utils.py`

- Update `format_openstack_error()` to handle `openstack.exceptions.SDKException` (uses `status_code` attr instead of `http_status`)
- Update `OpenStackConnectionTester.test_authentication()` to work with new client interface
- Fix `disable_project` double-call bug (line 237 in keystone_client.py - resolved by migration)

### Step 11: Update `__init__.py`

**File**: `waldur_site_agent_openstack/__init__.py`
- Bump `__version__` to `"0.2.0"`

### Step 12: Update tests

**Files**: `tests/test_openstack_client_unit.py`, `tests/test_backend_integration.py`

Unit tests:
- Change mocking from `mock_keystone` (KeystoneClient) to mocking `openstack.connect()`
- Change fixture: `OpenStackClient(config)` instead of `OpenStackClient(keystone_client)`
- Add `TestQuotaManagement` class testing set/get limits with mocked conn.compute/conn.block_storage
- Replace `KeystoneClientError` import with `OpenStackClientError`

Integration tests:
- Remove `KeystoneClient` import
- Update `backend._create_resource_in_backend()` calls to use framework's `backend.client.create_resource()` or `backend.create_resource()`
- Add quota integration tests (set limits on created project, verify via get)

New test file: `tests/test_collect_resource_limits.py`
- Test with limit-type components (user limits * unit_factor)
- Test with usage-type components (config limits)
- Test with mixed components
- Test with empty limits

---

## Quota Mapping Reference

| Waldur Component | OpenStack Service | Quota Attribute | Unit |
|---|---|---|---|
| vcpu / vcpu2 / vCPU | compute (Nova) | cores | count |
| ram / ram2 / RAM | compute (Nova) | ram | MB |
| instances | compute (Nova) | instances | count |
| storage / storage2 | block_storage (Cinder) | gigabytes | GB |
| volumes | block_storage (Cinder) | volumes | count |
| snapshots | block_storage (Cinder) | snapshots | count |

---

## Key Files Summary

| File | Action | Description |
|---|---|---|
| `exceptions.py` | NEW | `OpenStackClientError` exception class |
| `quota_mapping.py` | NEW | Component-to-quota mapping + helpers |
| `pyproject.toml` | MODIFY | Replace keystoneclient dep with openstacksdk |
| `config.py` | MODIFY | Add `get_connection_params()` method |
| `openstack_client.py` | REWRITE | Full migration to openstacksdk + quota impl |
| `keystone_client.py` | DELETE | Replaced by openstacksdk in openstack_client |
| `backends.py` | MODIFY | Implement `_collect_resource_limits()`, `_get_usage_report()`, cleanup |
| `utils.py` | MODIFY | Update error formatting for openstacksdk |
| `__init__.py` | MODIFY | Bump version |
| `tests/*.py` | REWRITE | Update mocking + add quota/limits tests |

---

## Verification

1. `pip install -e .` -- openstacksdk installs correctly
2. `python -c "import openstack; print(openstack.__version__)"` -- SDK available
3. `python -c "from waldur_site_agent_openstack.backends import OpenStackBackend"` -- imports work
4. `python -c "from importlib.metadata import entry_points; eps = list(entry_points(group='waldur_site_agent.backends')); print([ep.name for ep in eps])"` -- entry point registered
5. `pytest tests/test_openstack_client_unit.py -v` -- unit tests pass
6. `source test.env && pytest tests/test_backend_integration.py -v -s` -- integration tests pass (needs OpenStack)
7. Manual: `waldur-site-agent run --mode event-process --config test-config.yaml` -- agent starts and connects
