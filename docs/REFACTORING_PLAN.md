# OpenStack Waldur Site Agent - Refactoring Plan

## Executive Summary

This document outlines a comprehensive refactoring to align the OpenStack plugin with waldur-site-agent's architecture, separating Backend (business logic) from Client (API operations) while adapting Slurm-centric abstractions to OpenStack's identity model.

---

## 1. Current Architecture Analysis

### 1.1 Current Issues

#### **Problem 1: Missing BaseClient Implementation**
- **Issue**: `KeystoneClient` doesn't implement `BaseClient` abstract class
- **Impact**: waldur-site-agent expects `self.client.create_resource()`, `self.client.list_resources()`, etc.
- **Error**: `AttributeError: 'KeystoneClient' object has no attribute 'create_resource'`

#### **Problem 2: Wrong Method Signatures in OpenStackBackend**
```python
# WRONG (current)
def add_users_to_resource(self, resource_backend_id: str, user_ids: Set[str], **kwargs)

# CORRECT (expected)
def add_users_to_resource(self, waldur_resource: WaldurResource, user_ids: set[str], **kwargs)
```

#### **Problem 3: Improper Separation of Concerns**
- **Backend** (backends.py): Should handle waldur-specific logic, state management, error handling
- **Client** (keystone_client.py): Should be a thin wrapper around OpenStack Keystone API

**Current**: Client has complex logic, Backend calls client methods that don't exist

#### **Problem 4: Conceptual Mismatch - Slurm vs OpenStack**

| Slurm Concept | OpenStack Keystone Equivalent | Notes |
|---------------|-------------------------------|-------|
| **Account** | **Project** | Primary resource container |
| **User** | **User** | Direct mapping |
| **Association** | **Role Assignment** | User-to-account link in Slurm → User-to-project role in OpenStack |
| **Resource limits** | **Quotas (Nova/Cinder)** | Keystone doesn't manage quotas |
| **Home directories** | N/A | Not applicable to Keystone |
| **Usage tracking** | **Ceilometer/Gnocchi** | Out of scope for Keystone-only plugin |

---

## 2. Architectural Design

### 2.1 The waldur-site-agent Pattern

```
┌─────────────────────────────────────────────────────────────┐
│  waldur-site-agent Core                                     │
│  - Receives messages from RabbitMQ                          │
│  - Calls Backend methods with WaldurResource objects        │
└─────────────────────┬───────────────────────────────────────┘
                      │
                      ▼
┌─────────────────────────────────────────────────────────────┐
│  Backend Layer (OpenStackBackend)                           │
│  - Implements BaseBackend abstract methods                  │
│  - Handles Waldur-specific logic                            │
│  - Translates WaldurResource → backend_id                   │
│  - Error handling & retries                                 │
│  - State management (enabled/disabled)                      │
└─────────────────────┬───────────────────────────────────────┘
                      │ self.client.method()
                      ▼
┌─────────────────────────────────────────────────────────────┐
│  Client Layer (KeystoneClient extends BaseClient)           │
│  - Implements BaseClient abstract methods                   │
│  - Thin wrapper around OpenStack Keystone API               │
│  - No business logic                                        │
│  - Returns raw data structures                              │
└─────────────────────────────────────────────────────────────┘
                      │
                      ▼
              OpenStack Keystone API
```

### 2.2 Key Principles

1. **Backend receives WaldurResource objects, Client receives backend_ids**
2. **Backend handles Waldur concepts, Client handles OpenStack concepts**
3. **Client implements BaseClient interface exactly**
4. **No Waldur-specific logic in Client**

---

## 3. Refactoring Tasks

### 3.1 Create New File: `openstack_client.py`

**Purpose**: Implement `BaseClient` interface for OpenStack Keystone

**Required Methods (from BaseClient)**:
```python
class OpenStackClient(BaseClient):
    """
    BaseClient implementation for OpenStack Keystone.

    Maps waldur-site-agent abstractions to OpenStack Keystone:
    - Resource = Project
    - Association = Role Assignment
    - Limits = Quotas (not implemented for Keystone-only)
    """

    def __init__(self, keystone_client: KeystoneClient):
        """Wrap KeystoneClient to provide BaseClient interface."""
        self.keystone = keystone_client

    # REQUIRED BY BaseClient
    def list_resources(self) -> list[ClientResource]:
        """List all projects as resources."""

    def get_resource(self, resource_id: str) -> Optional[ClientResource]:
        """Get project by name (resource_id = project_name)."""

    def create_resource(
        self, name: str, description: str, organization: str,
        parent_name: Optional[str] = None
    ) -> str:
        """Create OpenStack project.

        Args:
            name: Project name (becomes resource_backend_id)
            description: Project description (Waldur resource name)
            organization: Parent project (not used in OpenStack)
            parent_name: Not used in flat Keystone structure
        """

    def delete_resource(self, name: str) -> str:
        """Delete project by name."""

    def set_resource_limits(self, resource_id: str, limits_dict: dict[str, int]) -> Optional[str]:
        """Set quotas (requires Nova/Cinder integration - log warning for now)."""

    def get_resource_limits(self, resource_id: str) -> dict[str, int]:
        """Get quotas (not implemented for Keystone-only)."""

    def get_resource_user_limits(self, resource_id: str) -> dict[str, dict[str, int]]:
        """Get per-user quotas (not implemented for Keystone-only)."""

    def set_resource_user_limits(
        self, resource_id: str, username: str, limits_dict: dict[str, int]
    ) -> str:
        """Set per-user quotas (not implemented for Keystone-only)."""

    def get_association(self, user: str, resource_id: str) -> Optional[Association]:
        """Check if user has ANY role in project.

        Returns Association if user has role assignment, None otherwise.
        """

    def create_association(
        self, username: str, resource_id: str, default_account: Optional[str] = None
    ) -> str:
        """Assign default role to user in project.

        Args:
            username: OpenStack username
            resource_id: Project name
            default_account: Ignored (Slurm-specific)
        """

    def delete_association(self, username: str, resource_id: str) -> str:
        """Revoke all roles from user in project."""

    def get_usage_report(self, resource_ids: list[str]) -> list:
        """Get usage (requires Ceilometer/Gnocchi - return empty for now)."""

    def list_resource_users(self, resource_id: str) -> list[str]:
        """List all users with role assignments in project."""

    def create_linux_user_homedir(self, username: str, umask: str = "0700") -> None:
        """NOT APPLICABLE - raise NotImplementedError with clear message."""
```

### 3.2 Refactor `keystone_client.py`

**Changes**:
- Keep as-is but rename to focus on Keystone-specific operations
- Remove `get_resource()` method (move to OpenStackClient)
- This becomes the "low-level" Keystone wrapper
- OpenStackClient will wrap this

**New Structure**:
```python
class KeystoneClient:
    """Low-level OpenStack Keystone API wrapper."""

    # Keep all existing methods:
    # - get_token()
    # - get_domain(), ensure_domain()
    # - get_project(), create_project(), delete_project()
    # - get_user(), ensure_user()
    # - get_role(), ensure_role(), assign_role(), revoke_role()
    # - etc.
```

### 3.3 Fix `backends.py` - Method Signatures

#### Fix 1: `add_users_to_resource()`
```python
# BEFORE (WRONG)
def add_users_to_resource(
    self, resource_backend_id: str, user_ids: Set[str], **kwargs: Dict
) -> Set[str]:

# AFTER (CORRECT)
def add_users_to_resource(
    self, waldur_resource: WaldurResource, user_ids: set[str], **kwargs: dict
) -> set[str]:
    """Add users to OpenStack project."""
    resource_backend_id = waldur_resource.backend_id

    # Guard: Skip if no backend_id
    if not resource_backend_id or not resource_backend_id.strip():
        logger.warning("Skipping: resource has no backend_id")
        return set()

    # Now use self.client methods (which will exist after OpenStackClient)
    # ...
```

#### Fix 2: `remove_users_from_resource()`
```python
# BEFORE (WRONG)
def remove_users_from_resource(
    self, resource_backend_id: str, user_ids: Set[str], **kwargs: Dict
) -> Set[str]:

# AFTER (CORRECT)
def remove_users_from_resource(
    self, waldur_resource: WaldurResource, usernames: set[str]
) -> list[str]:  # Note: returns LIST, not SET
    """Remove users from OpenStack project."""
    resource_backend_id = waldur_resource.backend_id

    if not resource_backend_id or not resource_backend_id.strip():
        logger.warning("Skipping: resource has no backend_id")
        return []

    # ...
```

#### Fix 3: `delete_resource()`
```python
# BEFORE (WRONG)
def delete_resource(self, waldur_resource, project_slug: Optional[str] = None) -> bool:

# AFTER (CORRECT)
def delete_resource(self, waldur_resource: WaldurResource, **kwargs: str) -> None:
    """Delete OpenStack project."""
    resource_backend_id = waldur_resource.backend_id

    if not resource_backend_id or not resource_backend_id.strip():
        logger.warning("Empty backend_id, skipping deletion")
        return

    # Use self.client.delete_resource(resource_backend_id)
```

### 3.4 Remove Slurm-Specific Methods from OpenStackBackend

**Methods to remove or stub**:
```python
def create_user_homedirs(self, usernames: set[str], umask: str = "0700") -> None:
    """Not applicable to OpenStack Keystone."""
    logger.warning("create_user_homedirs() not applicable to OpenStack - ignoring")
    # Don't raise exception - just log and skip
```

### 3.5 Handle Limits/Quotas Properly

**Current Problem**: OpenStack Keystone doesn't manage quotas (Nova/Cinder do)

**Solution**:
```python
class OpenStackBackend(BaseBackend):

    def _collect_resource_limits(self, waldur_resource) -> tuple[dict, dict]:
        """Collect resource limits.

        NOTE: Keystone doesn't manage quotas. This would require
        integration with Nova (compute), Cinder (storage), Neutron (network).

        For Keystone-only plugin, return empty dicts.
        """
        logger.debug("Quota management requires Nova/Cinder integration (future work)")
        return {}, {}

    def _get_usage_report(self, resource_backend_ids: list[str]) -> dict:
        """Get usage report.

        NOTE: Requires Ceilometer/Gnocchi integration.
        Return empty report for Keystone-only plugin.
        """
        logger.debug("Usage reporting requires Ceilometer/Gnocchi (future work)")
        return {backend_id: {"users": {}, "total": {}, "components": {}}
                for backend_id in resource_backend_ids}
```

---

## 4. Implementation Order

### Phase 1: Create OpenStackClient (BaseClient implementation)
**Files**: `waldur_site_agent_openstack/openstack_client.py`

**Steps**:
1. Create new file
2. Import `BaseClient` from `waldur_site_agent.backend.clients`
3. Implement all 14 abstract methods
4. Wrap KeystoneClient instance
5. Map OpenStack concepts to waldur abstractions

**Testing**: Unit tests for each method

### Phase 2: Fix OpenStackBackend Method Signatures
**Files**: `waldur_site_agent_openstack/backends.py`

**Steps**:
1. Fix `add_users_to_resource()` signature
2. Fix `remove_users_from_resource()` signature
3. Fix `delete_resource()` signature
4. Add guard clauses for empty `backend_id`
5. Update all method calls to use `self.client.*` correctly

### Phase 3: Initialize OpenStackClient in Backend
**Files**: `waldur_site_agent_openstack/backends.py`

**Changes**:
```python
class OpenStackBackend(BaseBackend):
    def __init__(self, backend_settings, backend_components):
        super().__init__(backend_settings, backend_components)

        # Initialize config
        self.config = OpenStackConfig.from_backend_settings(backend_settings)

        # Initialize low-level Keystone client
        self.keystone_client = KeystoneClient(self.config)

        # Initialize BaseClient wrapper (THIS IS NEW)
        self.client = OpenStackClient(self.keystone_client)

        self.backend_type = "openstack"
```

### Phase 4: Remove Slurm-Specific Logic
**Files**: `waldur_site_agent_openstack/backends.py`

**Steps**:
1. Stub out `create_user_homedirs()` with warning log
2. Document that quotas require Nova/Cinder
3. Document that usage requires Ceilometer

### Phase 5: Testing
1. Test resource creation flow
2. Test user addition/removal
3. Test resource deletion
4. Test error cases (empty backend_id, missing resources)

---

## 5. OpenStack-Specific Considerations

### 5.1 Flat vs Hierarchical Structure

**Slurm**: Hierarchical (Account → Sub-accounts)
**OpenStack**: Flat projects (or hierarchical with project parents)

**Decision**: Use flat structure for simplicity
- `organization` and `parent_name` parameters ignored
- All projects created in configured domain

### 5.2 Association = Role Assignment

**Mapping**:
- `create_association()` → Assign `reader`, `member`,`heat_stack_owner` to user in project
- make sure to output user credentials on openstack. (a user can connect through horizon to openstack tenant directly. so our plugin must provide necessary informations to a user to do so. so our user must get the openstack url. create for a correspondant user an account on openstack with a default password. and give back this infos to a user to see them on dashboard.
- `get_association()` → Check if user has ANY role in project
- `delete_association()` → Revoke ALL roles from user in project

### 5.3 No Usage Tracking in Keystone

**Options**:
1. **Phase 1**: Return empty usage (current approach)
2. **Phase 2**: Integrate with Ceilometer/Gnocchi
3. **Phase 3**: Create separate Nova/Cinder client for quotas

### 5.4 Email Synchronization

**Feature**: `sync_user_emails` config option
**Behavior**: Update user email in Keystone when changed in Waldur

**Implementation**: In `OpenStackClient.create_association()` or separate method

---

## 6. Testing Strategy [ DONT EXECUTE TESTS WHITHOUT EXPLICIT APPROVE]

### 6.1 Unit Tests
```python
# tests/test_openstack_client.py
def test_create_resource_creates_project()
def test_get_resource_returns_client_resource()
def test_create_association_assigns_role()
def test_list_resource_users_returns_usernames()
# ...

# tests/test_openstack_backend.py
def test_add_users_to_resource_with_waldur_resource()
def test_delete_resource_with_empty_backend_id()
# ...
```

### 6.2 Integration Tests
```python
# tests/integration/test_full_flow.py
def test_create_resource_and_add_users()
def test_remove_users_and_delete_resource()
```

---

## 7. Migration Path

### 7.1 Backward Compatibility

**Breaking Changes**:
- Method signatures changed (but this is internal to plugin)
- Client layer introduced (transparent to waldur-site-agent)

**Non-Breaking**:
- Config format unchanged
- External API unchanged

### 7.2 Deployment

1. Stop waldur-site-agent
2. Update plugin code
3. Run tests
4. Restart waldur-site-agent
5. Monitor logs for errors

---

## 8. Future Enhancements

### 8.1 Nova/Cinder Integration
**Purpose**: Add quota management
**Effort**: Medium (new client classes)

### 8.2 Ceilometer/Gnocchi Integration
**Purpose**: Add usage tracking
**Effort**: Medium (new client classes)

### 8.3 Hierarchical Projects
**Purpose**: Support project parents
**Effort**: Low (modify `create_resource()`)

### 8.4 Advanced Role Management
**Purpose**: Support custom roles per user
**Effort**: Low (pass role in kwargs)

---

## 9. Key Files and Their Roles

| File | Purpose | Layer |
|------|---------|-------|
| `backends.py` | OpenStackBackend - implements BaseBackend | Backend |
| `openstack_client.py` | OpenStackClient - implements BaseClient | Client |
| `keystone_client.py` | KeystoneClient - wraps keystoneclient library | Low-level API |
| `config.py` | OpenStackConfig - configuration management | Config |
| `utils.py` | Helper functions (retry, sanitize, validate) | Utils |

---

## 10. Critical Method Mappings

### BaseClient → OpenStackClient → KeystoneClient

```python
# Example flow: Adding user to resource

1. waldur-site-agent calls:
   backend.add_users_to_resource(waldur_resource, {"username"})

2. OpenStackBackend.add_users_to_resource():
   resource_backend_id = waldur_resource.backend_id
   for username in user_ids:
       self.client.create_association(username, resource_backend_id)

3. OpenStackClient.create_association():
   project = self.keystone.get_project(resource_id)
   user = self.keystone.ensure_user(username)
   self.keystone.assign_role(user, project, default_role)

4. KeystoneClient.assign_role():
   role = self.ensure_role(role_name)
   self.keystone.roles.grant(role, user, project)
```

---

## 11. Success Criteria

- [ ] All BaseClient abstract methods implemented
- [ ] All BaseBackend method signatures match spec
- [ ] No calls to non-existent client methods
- [ ] Empty backend_id handled gracefully
- [ ] Tests pass
- [ ] Agent runs without AttributeError
- [ ] Resources created successfully in OpenStack
- [ ] Users added/removed correctly
- [ ] Projects deleted correctly

---

## 12. Estimated Effort

| Phase | Effort | Risk |
|-------|--------|------|
| Phase 1: OpenStackClient | 4-6 hours | Medium |
| Phase 2: Fix Signatures | 2-3 hours | Low |
| Phase 3: Wire Up Client | 1-2 hours | Low |
| Phase 4: Remove Slurm Logic | 1 hour | Low |
| Phase 5: Testing | 3-4 hours | Medium |
| **Total** | **11-16 hours** | **Medium** |

---

## 13. Questions for Clarification

1. **Quotas**: Should we stub them out or implement basic Nova/Cinder integration?
2. **Usage Reporting**: Acceptable to return empty for now?
3. **Hierarchical Projects**: Needed or can we use flat structure?
4. **Role Management**: Always use default_role or support custom roles per user?
5. **User Creation**: Always auto-create users or fail if not found?

---

## Conclusion

This refactoring will:
1. ✅ Fix the `AttributeError: 'KeystoneClient' object has no attribute 'create_resource'`
2. ✅ Align with waldur-site-agent architecture patterns
3. ✅ Properly separate Backend (Waldur logic) from Client (OpenStack API)
4. ✅ Handle Slurm-to-OpenStack conceptual mapping
5. ✅ Make the plugin maintainable and extensible

The core issue is that your current implementation mixed concerns and didn't implement the BaseClient interface that waldur-site-agent expects.
