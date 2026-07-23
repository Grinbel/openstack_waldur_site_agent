"""
Tests for OpenStackClient — all 13 BaseClient methods + helpers.

All tests use the mock_connection fixture from conftest.py,
so nothing touches a real OpenStack cluster.

Run with: pytest tests/test_openstack_client.py -v
"""

from unittest.mock import Mock

import pytest

from waldur_site_agent_openstack.openstack_client import (
    QUOTA_SERVICE,
    OpenStackClient,
    OpenStackClientError,
)


# ── Resource Operations ──────────────────────────────────────────────────


class TestListResources:
    def test_returns_client_resources(self, openstack_client, mock_connection):
        """list_resources maps Keystone projects to ClientResource objects."""
        fake_proj = Mock(name="proj-1", description="desc")
        fake_proj.name = "proj-1"
        mock_connection.identity.projects.return_value = [fake_proj]

        resources = openstack_client.list_resources()
        assert len(resources) == 1
        assert resources[0].name == "proj-1"

    def test_empty_domain(self, openstack_client, mock_connection):
        """Empty domain returns empty list."""
        mock_connection.identity.projects.return_value = []
        assert openstack_client.list_resources() == []


class TestGetResource:
    def test_found(self, openstack_client, mock_connection):
        fake_proj = Mock(name="proj-1", description="desc")
        fake_proj.name = "proj-1"
        mock_connection.identity.find_project.return_value = fake_proj

        result = openstack_client.get_resource("proj-1")
        assert result is not None
        assert result.name == "proj-1"

    def test_not_found(self, openstack_client, mock_connection):
        mock_connection.identity.find_project.return_value = None
        assert openstack_client.get_resource("ghost") is None


class TestCreateResource:
    def test_creates_project(self, openstack_client, mock_connection):
        result = openstack_client.create_resource("new-proj", "A test", "org")
        assert result == "new-proj"
        mock_connection.identity.create_project.assert_called_once()

    def test_idempotent_on_conflict(self, openstack_client, mock_connection):
        """ConflictException means project already exists — not an error."""
        import openstack.exceptions

        mock_connection.identity.create_project.side_effect = (
            openstack.exceptions.ConflictException()
        )
        result = openstack_client.create_resource("existing", "desc", "org")
        assert result == "existing"


class TestDeleteResource:
    def test_soft_delete_by_default(self, openstack_client, mock_connection):
        """With hard_delete=False (default), delete_resource decommissions."""
        fake_proj = Mock(id="proj-id", name="proj-1", attachments=[])
        fake_proj.is_enabled = True
        mock_connection.identity.find_project.return_value = fake_proj
        mock_connection.identity.role_assignments.return_value = []
        mock_connection.compute.servers.return_value = []
        mock_connection.block_storage.volumes.return_value = []

        result = openstack_client.delete_resource("proj-1")
        assert "decommissioned" in result
        mock_connection.identity.update_project.assert_called()

    def test_hard_delete(self, openstack_config, mock_connection):
        """With hard_delete=True, project is actually deleted."""
        from unittest.mock import patch

        openstack_config.hard_delete = True
        with patch(
            "waldur_site_agent_openstack.openstack_client.openstack.connect",
            return_value=mock_connection,
        ):
            client = OpenStackClient(openstack_config)

        fake_proj = Mock(id="proj-id", name="proj-1")
        mock_connection.identity.find_project.return_value = fake_proj

        result = client.delete_resource("proj-1")
        assert "deleted" in result
        mock_connection.identity.delete_project.assert_called_once_with("proj-id")

    def test_not_found(self, openstack_client, mock_connection):
        mock_connection.identity.find_project.return_value = None
        result = openstack_client.delete_resource("ghost")
        assert "not found" in result


# ── Association Operations ───────────────────────────────────────────────


class TestGetAssociation:
    def test_has_role(self, openstack_client, mock_connection):
        fake_proj = Mock(id="proj-id")
        fake_user = Mock(id="user-id")
        mock_connection.identity.find_project.return_value = fake_proj
        mock_connection.identity.find_user.return_value = fake_user
        mock_connection.identity.role_assignments_filter.return_value = [Mock()]

        assoc = openstack_client.get_association("alice", "proj-1")
        assert assoc is not None
        assert assoc.user == "alice"
        assert assoc.value == 1

    def test_no_role(self, openstack_client, mock_connection):
        mock_connection.identity.find_project.return_value = Mock(id="proj-id")
        mock_connection.identity.find_user.return_value = Mock(id="user-id")
        mock_connection.identity.role_assignments_filter.return_value = []

        assert openstack_client.get_association("bob", "proj-1") is None


class TestCreateAssociation:
    def test_assigns_role(self, openstack_client, mock_connection):
        fake_proj = Mock(id="proj-id")
        fake_user = Mock(id="user-id")
        mock_connection.identity.find_project.return_value = fake_proj
        mock_connection.identity.find_user.return_value = fake_user

        result = openstack_client.create_association("alice", "proj-1")
        assert "Assigned" in result
        mock_connection.identity.assign_project_role_to_user.assert_called_once()

    def test_project_not_found_raises(self, openstack_client, mock_connection):
        """create_association must NEVER create a project."""
        mock_connection.identity.find_project.return_value = None

        with pytest.raises(OpenStackClientError, match="not found"):
            openstack_client.create_association("alice", "ghost-project")

    def test_creates_user_if_enabled(self, openstack_client, mock_connection):
        """When create_users_if_not_exist=True, user is auto-created."""
        fake_proj = Mock(id="proj-id")
        mock_connection.identity.find_project.return_value = fake_proj
        # User not found on first call, created on second
        mock_connection.identity.find_user.return_value = None
        new_user = Mock(id="new-user-id")
        mock_connection.identity.create_user.return_value = new_user

        result = openstack_client.create_association("newuser", "proj-1")
        assert "Assigned" in result
        mock_connection.identity.create_user.assert_called_once()


class TestDeleteAssociation:
    def test_revokes_all_roles(self, openstack_client, mock_connection):
        fake_proj = Mock(id="proj-id")
        fake_user = Mock(id="user-id")
        mock_connection.identity.find_project.return_value = fake_proj
        mock_connection.identity.find_user.return_value = fake_user
        # Two role assignments
        mock_connection.identity.role_assignments_filter.return_value = [
            Mock(role={"id": "role-1"}, user={"id": "user-id"}),
            Mock(role={"id": "role-2"}, user={"id": "user-id"}),
        ]

        result = openstack_client.delete_association("alice", "proj-1")
        assert "Revoked" in result
        assert mock_connection.identity.unassign_project_role_from_user.call_count == 2

    def test_revokes_roles_when_assignment_is_direct_role_payload(
        self, openstack_client, mock_connection
    ):
        fake_proj = Mock(id="proj-id")
        fake_user = Mock(id="user-id")
        mock_connection.identity.find_project.return_value = fake_proj
        mock_connection.identity.find_user.return_value = fake_user

        assignment = Mock()
        assignment.to_dict.return_value = {
            "id": "role-1",
            "name": "_member_",
            "links": {"self": "http://example/v3/roles/role-1"},
            "location": {"project": {"id": "proj-id"}},
        }
        mock_connection.identity.role_assignments_filter.return_value = [assignment]

        result = openstack_client.delete_association("alice", "proj-1")
        assert "Revoked" in result
        assert mock_connection.identity.unassign_project_role_from_user.call_count == 1


# ── Quota Service Table ──────────────────────────────────────────────────


class TestQuotaServiceTable:
    def test_nova_keys(self):
        assert QUOTA_SERVICE["cores"] == "nova"
        assert QUOTA_SERVICE["ram"] == "nova"
        assert QUOTA_SERVICE["instances"] == "nova"

    def test_cinder_total_and_volume_type_keys(self):
        assert QUOTA_SERVICE["gigabytes"] == "cinder"
        assert QUOTA_SERVICE["gigabytes_nvme"] == "cinder"
        assert QUOTA_SERVICE["volumes_standard"] == "cinder"

    def test_swift_key(self):
        assert QUOTA_SERVICE["storage_cold"] == "swift"

    def test_waldur_only_key(self):
        assert QUOTA_SERVICE["gpu"] == "none"

    def test_unmapped_key_absent(self):
        assert "some_unknown" not in QUOTA_SERVICE


# ── Quota Operations ─────────────────────────────────────────────────────


class TestSetResourceLimits:
    def test_nova_quotas(self, openstack_client, mock_connection):
        fake_proj = Mock(id="proj-id")
        mock_connection.identity.find_project.return_value = fake_proj

        openstack_client.set_resource_limits("proj-1", {"cores": 20, "ram": 51200})
        mock_connection.compute.update_quota_set.assert_called_once_with(
            "proj-id", cores=20, ram=51200
        )

    def test_cinder_quotas(self, openstack_client, mock_connection):
        fake_proj = Mock(id="proj-id")
        mock_connection.identity.find_project.return_value = fake_proj

        openstack_client.set_resource_limits(
            "proj-1", {"gigabytes_nvme": 500, "volumes_nvme": 10}
        )
        mock_connection.block_storage.update_quota_set.assert_called_once()

    def test_swift_quotas(self, openstack_client, mock_connection):
        fake_proj = Mock(id="proj-id")
        mock_connection.identity.find_project.return_value = fake_proj

        openstack_client.set_resource_limits("proj-1", {"storage_cold": 1073741824000})
        mock_connection.object_store.set_account_metadata.assert_called_once_with(
            account="proj-id",
            **{"x-account-meta-quota-bytes": "1073741824000"},
        )

    def test_mixed_dispatch(self, openstack_client, mock_connection):
        """Nova + Cinder + Swift in one call dispatches to all three."""
        fake_proj = Mock(id="proj-id")
        mock_connection.identity.find_project.return_value = fake_proj

        openstack_client.set_resource_limits(
            "proj-1",
            {"cores": 128, "gigabytes_nvme": 500, "storage_cold": 999},
        )
        mock_connection.compute.update_quota_set.assert_called_once()
        mock_connection.block_storage.update_quota_set.assert_called_once()
        mock_connection.object_store.set_account_metadata.assert_called_once()

    def test_none_service_keys_skipped(self, openstack_client, mock_connection):
        """Keys with openstack_service=none must not hit any OpenStack API."""
        fake_proj = Mock(id="proj-id")
        mock_connection.identity.find_project.return_value = fake_proj

        openstack_client.set_resource_limits("proj-1", {"gpu": 4})
        mock_connection.compute.update_quota_set.assert_not_called()
        mock_connection.block_storage.update_quota_set.assert_not_called()
        mock_connection.object_store.set_account_metadata.assert_not_called()

    def test_project_not_found_raises(self, openstack_client, mock_connection):
        mock_connection.identity.find_project.return_value = None
        with pytest.raises(OpenStackClientError, match="not found"):
            openstack_client.set_resource_limits("ghost", {"cores": 1})


class TestGetResourceLimits:
    def test_merges_nova_and_cinder(self, openstack_client, mock_connection):
        fake_proj = Mock(id="proj-id")
        mock_connection.identity.find_project.return_value = fake_proj

        nova_qs = Mock(cores=20, ram=51200, instances=10)
        mock_connection.compute.get_quota_set.return_value = nova_qs

        cinder_qs = Mock()
        for attr in [
            "gigabytes",
            "volumes",
            "snapshots",
            "gigabytes_nvme",
            "volumes_nvme",
            "snapshots_nvme",
            "gigabytes_standard",
            "volumes_standard",
            "snapshots_standard",
        ]:
            setattr(cinder_qs, attr, 100)
        mock_connection.block_storage.get_quota_set.return_value = cinder_qs

        mock_connection.object_store.get_account_metadata.side_effect = Exception(
            "no swift"
        )

        limits = openstack_client.get_resource_limits("proj-1")
        assert limits["cores"] == 20
        assert limits["ram"] == 51200
        assert limits["gigabytes_nvme"] == 100

    def test_reads_swift_quota(self, openstack_client, mock_connection):
        fake_proj = Mock(id="proj-id")
        mock_connection.identity.find_project.return_value = fake_proj
        mock_connection.compute.get_quota_set.return_value = Mock(
            cores=None, ram=None, instances=None
        )
        mock_connection.block_storage.get_quota_set.return_value = Mock(
            **{
                attr: None
                for attr in [
                    "gigabytes",
                    "volumes",
                    "snapshots",
                    "gigabytes_nvme",
                    "volumes_nvme",
                    "snapshots_nvme",
                    "gigabytes_standard",
                    "volumes_standard",
                    "snapshots_standard",
                ]
            }
        )
        mock_connection.object_store.get_account_metadata.return_value = {
            "x-account-meta-quota-bytes": "1073741824000",
        }

        limits = openstack_client.get_resource_limits("proj-1")
        assert limits["storage_cold"] == 1073741824000

    def test_missing_project_returns_empty(self, openstack_client, mock_connection):
        """An unknown project yields no limits and no quota API calls."""
        mock_connection.identity.find_project.return_value = None

        limits = openstack_client.get_resource_limits("ghost")

        assert limits == {}
        mock_connection.compute.get_quota_set.assert_not_called()
        mock_connection.block_storage.get_quota_set.assert_not_called()


# ── User Limits (no-op for OpenStack) ────────────────────────────────────


class TestUserLimits:
    def test_get_returns_empty(self, openstack_client):
        assert openstack_client.get_resource_user_limits("proj-1") == {}

    def test_set_returns_empty_string(self, openstack_client):
        assert (
            openstack_client.set_resource_user_limits("proj-1", "alice", {"cores": 1})
            == ""
        )


# ── Usage Report ─────────────────────────────────────────────────────────


class TestGetUsageReport:
    def test_returns_empty(self, openstack_client):
        assert openstack_client.get_usage_report(["proj-1"]) == []

    def test_accepts_timezone_param(self, openstack_client):
        """Regression: get_usage_report must accept timezone kwarg."""
        result = openstack_client.get_usage_report(["proj-1"], timezone="UTC")
        assert result == []


# ── CloudKitty Summary ───────────────────────────────────────────────────


class TestCloudKittySummary:
    def test_parses_results(self, openstack_client, mock_connection):
        mock_connection.rating.get.return_value.json.return_value = {
            "results": [{"type": "instance", "qty": 5.0}],
            "total": 1,
        }
        rows = openstack_client.get_cloudkitty_summary(
            "proj-id", "2026-06-01T00:00:00", "2026-06-05T00:00:00"
        )
        assert rows == [{"type": "instance", "qty": 5.0}]
        url = mock_connection.rating.get.call_args.args[0]
        assert url == "/v2/summary"

    def test_empty_payload(self, openstack_client, mock_connection):
        mock_connection.rating.get.return_value.json.return_value = {}
        rows = openstack_client.get_cloudkitty_summary("proj-id", "b", "e")
        assert rows == []

    def test_custom_api_version_in_path(self, openstack_client, mock_connection):
        mock_connection.rating.get.return_value.json.return_value = {"results": []}
        openstack_client.get_cloudkitty_summary("proj-id", "b", "e", api_version="v1")
        url = mock_connection.rating.get.call_args.args[0]
        assert url == "/v1/summary"


class TestSetProjectDescription:
    def test_updates_description(self, openstack_client, mock_connection):
        mock_connection.identity.find_project.return_value = Mock(id="proj-id")
        ok = openstack_client.set_project_description("slug-1", "name — desc")
        assert ok is True
        mock_connection.identity.update_project.assert_called_once_with(
            "proj-id", description="name — desc"
        )

    def test_missing_project_returns_false(self, openstack_client, mock_connection):
        mock_connection.identity.find_project.return_value = None
        assert openstack_client.set_project_description("ghost", "x") is False


class TestGetFlavor:
    def test_resolves_by_ref(self, openstack_client, mock_connection):
        mock_connection.compute.find_flavor.return_value = Mock(vcpus=4, ram=8192)
        flavor = openstack_client.get_flavor("m1.large")
        assert flavor.vcpus == 4
        mock_connection.compute.find_flavor.assert_called_once_with(
            "m1.large", ignore_missing=True
        )

    def test_missing_flavor_returns_none(self, openstack_client, mock_connection):
        mock_connection.compute.find_flavor.return_value = None
        assert openstack_client.get_flavor("ghost") is None


# ── List Resource Users ──────────────────────────────────────────────────


class TestListResourceUsers:
    def test_resolves_user_ids(self, openstack_client, mock_connection):
        fake_proj = Mock(id="proj-id")
        mock_connection.identity.find_project.return_value = fake_proj

        mock_connection.identity.role_assignments_filter.return_value = [
            Mock(user={"id": "uid-1"}, role={"id": "r1"}),
            Mock(user={"id": "uid-2"}, role={"id": "r1"}),
        ]
        alice = Mock()
        alice.name = "alice"
        bob = Mock()
        bob.name = "bob"
        mock_connection.identity.get_user.side_effect = [alice, bob]

        users = openstack_client.list_resource_users("proj-1")
        assert set(users) == {"alice", "bob"}

    def test_project_not_found(self, openstack_client, mock_connection):
        mock_connection.identity.find_project.return_value = None
        assert openstack_client.list_resource_users("ghost") == []


# ── Resource Usage (instant in_use) ──────────────────────────────────────


class TestGetResourceUsage:
    def test_reads_nova_and_cinder_in_use(self, openstack_client, mock_connection):
        """Keeps only QUOTA_SERVICE keys from Nova+Cinder .usage dicts."""
        mock_connection.identity.find_project.return_value = Mock(id="proj-id")
        mock_connection.compute.get_quota_set.return_value = Mock(
            usage={"cores": 6, "ram": 8192, "instances": 2, "floating_ips": 1}
        )
        mock_connection.block_storage.get_quota_set.return_value = Mock(
            usage={"gigabytes": 100, "volumes": 3, "gigabytes_nvme": 50, "backups": 0}
        )

        usage = openstack_client.get_resource_usage("proj-1")

        assert usage["cores"] == 6
        assert usage["ram"] == 8192  # backend-native MB (backend converts later)
        assert usage["instances"] == 2
        assert usage["gigabytes"] == 100
        assert usage["gigabytes_nvme"] == 50
        assert "floating_ips" not in usage  # not in _NOVA_KEYS
        assert "backups" not in usage  # not in _CINDER_KEYS

    def test_calls_quota_set_with_usage_true(self, openstack_client, mock_connection):
        mock_connection.identity.find_project.return_value = Mock(id="proj-id")
        mock_connection.compute.get_quota_set.return_value = Mock(usage={})
        mock_connection.block_storage.get_quota_set.return_value = Mock(usage={})

        openstack_client.get_resource_usage("proj-1")

        mock_connection.compute.get_quota_set.assert_called_once_with(
            "proj-id", usage=True
        )
        mock_connection.block_storage.get_quota_set.assert_called_once_with(
            "proj-id", usage=True
        )

    def test_missing_project_returns_empty(self, openstack_client, mock_connection):
        mock_connection.identity.find_project.return_value = None
        assert openstack_client.get_resource_usage("ghost") == {}


# ── Decommission ─────────────────────────────────────────────────────────


class TestDecommission:
    def test_disables_and_tags(self, openstack_client, mock_connection):
        """Decommissioned projects should be disabled and tagged."""
        fake_proj = Mock(id="proj-id", name="proj-1")
        mock_connection.identity.find_project.return_value = fake_proj
        mock_connection.identity.role_assignments.return_value = []
        mock_connection.compute.servers.return_value = []
        mock_connection.block_storage.volumes.return_value = []

        result = openstack_client._decommission_project("proj-1")

        assert "decommissioned" in result
        # Verify project was disabled
        mock_connection.identity.update_project.assert_any_call(
            "proj-id", enabled=False
        )
        # Verify tagged
        mock_connection.identity.update_project.assert_any_call(
            "proj-id", tags=["deleted_on_waldur"]
        )

    def test_stops_active_vms(self, openstack_client, mock_connection):
        """Active VMs should be stopped during decommission."""
        fake_proj = Mock(id="proj-id", name="proj-1")
        mock_connection.identity.find_project.return_value = fake_proj
        mock_connection.identity.role_assignments.return_value = []
        mock_connection.block_storage.volumes.return_value = []

        active_vm = Mock(id="vm-1", status="ACTIVE")
        stopped_vm = Mock(id="vm-2", status="SHUTOFF")
        mock_connection.compute.servers.return_value = [active_vm, stopped_vm]

        openstack_client._decommission_project("proj-1")

        # Only the active VM should be stopped
        mock_connection.compute.stop_server.assert_called_once_with("vm-1")

    def test_revokes_role_assignments(self, openstack_client, mock_connection):
        """Every role assignment on the project must be revoked.

        Regression: decommission used role_assignments_filter(project=...) which
        raises "Either group or user should be specified" — now it lists all
        assignments via role_assignments(scope_project_id=...).
        """
        fake_proj = Mock(id="proj-id", name="proj-1")
        mock_connection.identity.find_project.return_value = fake_proj
        mock_connection.identity.role_assignments.return_value = [
            Mock(user={"id": "u1"}, role={"id": "r1"}),
            Mock(user={"id": "u2"}, role={"id": "r2"}),
        ]
        mock_connection.compute.servers.return_value = []
        mock_connection.block_storage.volumes.return_value = []

        openstack_client._decommission_project("proj-1")

        mock_connection.identity.role_assignments.assert_called_once_with(
            scope_project_id="proj-id"
        )
        assert (
            mock_connection.identity.unassign_project_role_from_user.call_count == 2
        )
        mock_connection.identity.unassign_project_role_from_user.assert_any_call(
            "proj-id", "u1", "r1"
        )
