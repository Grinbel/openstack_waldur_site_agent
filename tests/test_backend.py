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
        """Components with accounting_type='limit' get values from Waldur order."""
        waldur_resource = Mock()
        waldur_resource.limits.to_dict.return_value = {
            "ram": 4,
            "instances": 10,
            "gigabytes_nvme": 500,
        }

        backend_limits, waldur_limits = openstack_backend._collect_resource_limits(
            waldur_resource
        )
        # ram: unit_factor=1024 -> 4096
        assert backend_limits["ram"] == 4096
        assert waldur_limits["ram"] == 4
        # instances: unit_factor=1 -> 10
        assert backend_limits["instances"] == 10
        # gigabytes_nvme: unit_factor=1 -> 500
        assert backend_limits["gigabytes_nvme"] == 500

    def test_usage_accounting_type(self, openstack_backend):
        """Usage components feed OpenStack (backend_limits) but are NEVER reported
        to Waldur (waldur_limits) — see quotas.md, 2026-06-23 incident."""
        waldur_resource = Mock()
        waldur_resource.limits.to_dict.return_value = {}

        backend_limits, waldur_limits = openstack_backend._collect_resource_limits(
            waldur_resource
        )
        # cores: usage, limit=128, unit_factor=1 -> backend only
        assert backend_limits["cores"] == 128
        assert "cores" not in waldur_limits
        # storage_cold: usage, limit=1000, unit_factor=1073741824 -> backend only
        assert backend_limits["storage_cold"] == 1000 * 1073741824
        assert "storage_cold" not in waldur_limits
        # gpu: usage, limit=4, unit_factor=1 -> backend only
        assert backend_limits["gpu"] == 4
        assert "gpu" not in waldur_limits
        # No usage component may leak into Waldur's resource.limits
        assert waldur_limits == {}

    def test_no_limits(self, openstack_backend):
        """With no Waldur order limits, usage components still feed OpenStack
        (backend_limits) but the Waldur limits stay empty."""
        waldur_resource = Mock()
        waldur_resource.limits = None

        backend_limits, waldur_limits = openstack_backend._collect_resource_limits(
            waldur_resource
        )
        # Usage-based operator ceilings still reach OpenStack
        assert "cores" in backend_limits
        assert "storage_cold" in backend_limits
        assert "gpu" in backend_limits
        # ...but never Waldur
        assert waldur_limits == {}


class TestGetResourceLimits:
    def test_converts_to_waldur_units(self, openstack_backend, mock_connection):
        """Backend divides raw client values by unit_factor."""
        fake_proj = Mock(id="proj-id")
        mock_connection.identity.find_project.return_value = fake_proj

        # Client returns backend-native units
        nova_qs = Mock(cores=128, ram=65536, instances=20)
        mock_connection.compute.get_quota_set.return_value = nova_qs
        cinder_qs = Mock(gigabytes_nvme=500)
        mock_connection.block_storage.get_quota_set.return_value = cinder_qs
        mock_connection.object_store.get_account_metadata.return_value = {
            "x-account-meta-quota-bytes": "1073741824000",
        }

        limits = openstack_backend.get_resource_limits("proj-1")

        # Only LIMIT-type components are synced back to Waldur.
        # ram: unit_factor=1024 -> 65536/1024 = 64
        assert limits["ram"] == 64
        # instances: unit_factor=1 -> 20
        assert limits["instances"] == 20
        # gigabytes_nvme: unit_factor=1 -> 500
        assert limits["gigabytes_nvme"] == 500
        # Usage components are excluded (would 500 Waldur's set_state_done).
        assert "cores" not in limits          # usage in fixture
        assert "storage_cold" not in limits   # usage in fixture


class TestComponentMapping:
    def test_unmapped_component_warns(self, openstack_config, mock_connection):
        """A configured component absent from QUOTA_SERVICE is flagged at startup."""
        from unittest.mock import patch

        from waldur_site_agent_openstack.backends import OpenStackBackend

        backend_settings = {
            "auth_url": openstack_config.auth_url,
            "username": openstack_config.username,
            "password": openstack_config.password,
            "default_domain": openstack_config.default_domain,
            "default_role": openstack_config.default_role,
        }
        backend_components = {
            "cores": {"accounting_type": "limit", "unit_factor": 1},
            "typo_key": {"accounting_type": "limit", "unit_factor": 1},
        }

        with (
            patch(
                "waldur_site_agent_openstack.openstack_client.openstack.connect",
                return_value=mock_connection,
            ),
            patch("waldur_site_agent_openstack.backends.logger") as mock_logger,
        ):
            OpenStackBackend(backend_settings, backend_components)

        warned = [
            call.kwargs.get("component")
            for call in mock_logger.warning.call_args_list
            if call.args and call.args[0] == "plugin.component.unmapped"
        ]
        assert "typo_key" in warned
        assert "cores" not in warned


class TestUsageReport:
    def test_disabled_by_default_returns_empty(self, openstack_backend):
        """Fixture has no reporting_enabled, so no collector is built."""
        assert openstack_backend.usage_collector is None
        assert openstack_backend._get_usage_report(["proj-1"]) == {}

    def test_enabled_reports_from_cloudkitty(self, openstack_config, mock_connection):
        from unittest.mock import patch

        from waldur_site_agent_openstack.backends import OpenStackBackend

        backend_settings = {
            "auth_url": openstack_config.auth_url,
            "username": openstack_config.username,
            "password": openstack_config.password,
            "default_domain": openstack_config.default_domain,
            "default_role": openstack_config.default_role,
            "reporting_enabled": True,
            "usage_source": "cloudkitty",
            "cloudkitty_flavor_groupby": ["flavor_id"],
            "cloudkitty_memory_divisor": 1024,
        }
        backend_components = {
            "cores": {"accounting_type": "usage", "unit_factor": 1},
            "ram": {"accounting_type": "limit", "unit_factor": 1024},
        }
        mock_connection.identity.find_project.return_value = Mock(id="proj-id")
        # CloudKitty meters per flavor: 2x f1 + 1x f2.
        mock_connection.rating.get.return_value.json.return_value = {
            "results": [
                {"flavor_id": "f1", "qty": 2.0},
                {"flavor_id": "f2", "qty": 1.0},
            ],
        }
        flavors = {"f1": Mock(vcpus=2, ram=4096), "f2": Mock(vcpus=8, ram=16384)}
        mock_connection.compute.find_flavor.side_effect = (
            lambda ref, ignore_missing=True: flavors.get(ref)
        )

        with patch(
            "waldur_site_agent_openstack.openstack_client.openstack.connect",
            return_value=mock_connection,
        ):
            backend = OpenStackBackend(backend_settings, backend_components)

        total = backend._get_usage_report(["proj-1"])["proj-1"]["TOTAL_ACCOUNT_USAGE"]
        assert total["cores"] == 12.0  # 2*2 + 8*1
        assert total["ram"] == 24.0  # (4096*2 + 16384*1) / 1024


class TestUsageSourceSelection:
    """config.usage_source selects which collector backs _get_usage_report."""

    @staticmethod
    def _build(mock_connection, **settings_extra):
        from unittest.mock import patch

        from waldur_site_agent_openstack.backends import OpenStackBackend

        backend_settings = {
            "auth_url": "https://keystone.test.local:5000/v3",
            "username": "u",
            "password": "p",
            "default_domain": "eduGAIN",
            "default_role": "_member_",
            **settings_extra,
        }
        components = {"cores": {"accounting_type": "limit", "unit_factor": 1}}
        with patch(
            "waldur_site_agent_openstack.openstack_client.openstack.connect",
            return_value=mock_connection,
        ):
            return OpenStackBackend(backend_settings, components)

    def test_default_is_instant(self, mock_connection):
        from waldur_site_agent_openstack.instant_usage_collector import (
            InstantUsageCollector,
        )

        backend = self._build(mock_connection, reporting_enabled=True)
        assert isinstance(backend.usage_collector, InstantUsageCollector)

    def test_cloudkitty_selected(self, mock_connection):
        from waldur_site_agent_openstack.usage_collector import UsageCollector

        backend = self._build(
            mock_connection, reporting_enabled=True, usage_source="cloudkitty"
        )
        assert isinstance(backend.usage_collector, UsageCollector)

    def test_disabled_is_none(self, mock_connection):
        backend = self._build(mock_connection, reporting_enabled=False)
        assert backend.usage_collector is None


class TestPostCreateResource:
    """Description enrichment via the framework's post_create_resource hook."""

    @staticmethod
    def _waldur_resource(name, description):
        # 'name' is reserved in Mock(), so set it after construction.
        wr = Mock(description=description)
        wr.name = name
        return wr

    def test_description_prefixed_with_name(self, openstack_backend):
        openstack_backend.client.set_project_description = Mock()
        resource = Mock(backend_id="slug-1")
        wr = self._waldur_resource("tenant2", "My real description")

        openstack_backend.post_create_resource(resource, wr)

        openstack_backend.client.set_project_description.assert_called_once_with(
            "slug-1", "tenant2 — My real description"
        )

    def test_description_falls_back_to_name(self, openstack_backend):
        openstack_backend.client.set_project_description = Mock()
        resource = Mock(backend_id="slug-1")
        wr = self._waldur_resource("tenant2", "")

        openstack_backend.post_create_resource(resource, wr)

        openstack_backend.client.set_project_description.assert_called_once_with(
            "slug-1", "tenant2"
        )

    def test_non_str_description_treated_as_empty(self, openstack_backend):
        """waldur_resource.description may be UNSET (not a str) → ignore it."""
        openstack_backend.client.set_project_description = Mock()
        resource = Mock(backend_id="slug-1")
        wr = self._waldur_resource("tenant2", object())  # non-str sentinel

        openstack_backend.post_create_resource(resource, wr)

        openstack_backend.client.set_project_description.assert_called_once_with(
            "slug-1", "tenant2"
        )


class TestDeleteResource:
    def test_soft_delete_default(self, openstack_backend, mock_connection):
        """Default behaviour: decommission (soft-delete), not destroy."""
        waldur_resource = Mock()
        waldur_resource.backend_id = "my-project"

        # Mock decommission internals
        fake_proj = Mock(id="proj-id", name="my-project")
        mock_connection.identity.find_project.return_value = fake_proj
        mock_connection.identity.role_assignments.return_value = []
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
        assert "storage_cold" in components
        assert "gpu" in components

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
