"""
Tests for OpenStackBackend — abstract method implementations + signature contracts.

All tests use the openstack_backend fixture from conftest.py.

Run with: pytest tests/test_backend.py -v
"""

from unittest.mock import Mock

import pytest

from waldur_site_agent.backend.exceptions import BackendError


# ── Health Checks ────────────────────────────────────────────────────────


class TestPing:
    def test_success(self, openstack_backend, mock_connection):
        mock_connection.authorize.return_value = None
        assert openstack_backend.ping() is True

    def test_failure(self, openstack_backend, mock_connection):
        mock_connection.authorize.side_effect = Exception("down")
        assert openstack_backend.ping() is False

    def test_raise_on_failure(self, openstack_backend, mock_connection):
        mock_connection.authorize.side_effect = Exception("down")
        with pytest.raises(BackendError, match="Cannot connect"):
            openstack_backend.ping(raise_exception=True)


class TestDiagnostics:
    def test_all_pass(self, openstack_backend, mock_connection):
        mock_connection.authorize.return_value = None
        # Domain and role already mocked in conftest
        result = openstack_backend.diagnostics()
        assert result is True

    def test_domain_not_found(self, openstack_backend, mock_connection):
        mock_connection.authorize.return_value = None
        mock_connection.identity.find_domain.return_value = None
        result = openstack_backend.diagnostics()
        assert result is False


# ── Resource Lifecycle ───────────────────────────────────────────────────


class TestCollectResourceLimits:
    def test_limit_accounting_type(self, openstack_backend):
        """Components with accounting_type='limit' are converted via unit_factor."""
        waldur_resource = Mock()
        waldur_resource.limits.to_dict.return_value = {"cores": 10, "ram": 4}

        backend_limits, waldur_limits = openstack_backend._collect_resource_limits(
            waldur_resource
        )
        # cores: unit_factor=1 -> 10, ram: unit_factor=1024 -> 4096
        assert backend_limits["cores"] == 10
        assert backend_limits["ram"] == 4096
        assert waldur_limits["cores"] == 10
        assert waldur_limits["ram"] == 4

    def test_no_limits(self, openstack_backend):
        """Resource with no limits returns empty dicts."""
        waldur_resource = Mock()
        waldur_resource.limits = None

        backend_limits, waldur_limits = openstack_backend._collect_resource_limits(
            waldur_resource
        )
        assert backend_limits == {}
        assert waldur_limits == {}


class TestDeleteResource:
    def test_soft_delete_default(self, openstack_backend, mock_connection):
        """Default behaviour: decommission (soft-delete), not destroy."""
        waldur_resource = Mock()
        waldur_resource.backend_id = "my-project"

        # Mock decommission internals
        fake_proj = Mock(id="proj-id", name="my-project")
        mock_connection.identity.find_project.return_value = fake_proj
        mock_connection.identity.role_assignments_filter.return_value = []
        mock_connection.compute.servers.return_value = []
        mock_connection.block_storage.volumes.return_value = []

        openstack_backend.delete_resource(waldur_resource)

        # Should NOT call identity.delete_project (that's hard delete)
        mock_connection.identity.delete_project.assert_not_called()
        # Should disable the project
        mock_connection.identity.update_project.assert_any_call(
            "proj-id", enabled=False
        )

    def test_skip_empty_backend_id(self, openstack_backend, mock_connection):
        """Empty backend_id should be skipped gracefully."""
        waldur_resource = Mock()
        waldur_resource.backend_id = ""

        openstack_backend.delete_resource(waldur_resource)
        mock_connection.identity.find_project.assert_not_called()


class TestDownscaleAndRestore:
    def test_downscale_disables(self, openstack_backend, mock_connection):
        fake_proj = Mock(id="proj-id")
        mock_connection.identity.find_project.return_value = fake_proj

        result = openstack_backend.downscale_resource("my-project")
        assert result is True
        mock_connection.identity.update_project.assert_called_with(
            "proj-id", enabled=False
        )

    def test_restore_enables(self, openstack_backend, mock_connection):
        fake_proj = Mock(id="proj-id")
        mock_connection.identity.find_project.return_value = fake_proj

        result = openstack_backend.restore_resource("my-project")
        assert result is True
        mock_connection.identity.update_project.assert_called_with(
            "proj-id", enabled=True
        )

    def test_pause_same_as_downscale(self, openstack_backend, mock_connection):
        fake_proj = Mock(id="proj-id")
        mock_connection.identity.find_project.return_value = fake_proj

        result = openstack_backend.pause_resource("my-project")
        assert result is True


# ── Signature Contract Tests ─────────────────────────────────────────────
# These verify the plugin matches the upstream BaseBackend contract.


class TestSignatureContracts:
    def test_add_users_accepts_waldur_resource(
        self, openstack_backend, mock_connection
    ):
        """Regression: add_users_to_resource first arg must be WaldurResource, not str.

        The old code wrongly accepted a string. The base class passes a
        WaldurResource object.
        """
        waldur_resource = Mock()
        waldur_resource.backend_id = "my-project"

        # Mock client calls
        fake_proj = Mock(id="proj-id")
        mock_connection.identity.find_project.return_value = fake_proj
        mock_connection.identity.find_user.return_value = Mock(id="u1")
        mock_connection.identity.role_assignments_filter.return_value = []

        # This must NOT raise — the base class passes WaldurResource
        result = openstack_backend.add_users_to_resource(waldur_resource, {"alice"})
        assert isinstance(result, set)

    def test_remove_users_accepts_waldur_resource(
        self, openstack_backend, mock_connection
    ):
        """Regression: remove_users_from_resource first arg must be WaldurResource."""
        waldur_resource = Mock()
        waldur_resource.backend_id = "my-project"

        fake_proj = Mock(id="proj-id")
        mock_connection.identity.find_project.return_value = fake_proj
        mock_connection.identity.find_user.return_value = Mock(id="u1")
        mock_connection.identity.role_assignments_filter.return_value = [
            Mock(role={"id": "r1"}, user={"id": "u1"})
        ]

        result = openstack_backend.remove_users_from_resource(
            waldur_resource, {"alice"}
        )
        assert isinstance(result, list)

    def test_list_components(self, openstack_backend):
        components = openstack_backend.list_components()
        assert "cores" in components
        assert "ram" in components

    def test_get_usage_report_returns_dict(self, openstack_backend):
        result = openstack_backend._get_usage_report(["proj-1"])
        assert isinstance(result, dict)

    def test_create_user_homedirs_noop(self, openstack_backend):
        """create_user_homedirs should be a no-op, not raise."""
        openstack_backend.create_user_homedirs({"alice", "bob"})

    def test_get_resource_metadata(self, openstack_backend, mock_connection):
        fake_proj = Mock(id="proj-id", name="my-project", domain_id="d1")
        fake_proj.is_enabled = True
        mock_connection.identity.find_project.return_value = fake_proj

        meta = openstack_backend.get_resource_metadata("my-project")
        assert meta["project_id"] == "proj-id"
        assert meta["enabled"] is True
