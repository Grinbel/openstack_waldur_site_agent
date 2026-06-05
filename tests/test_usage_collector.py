"""
Tests for UsageCollector — CloudKitty flavor usage -> Waldur format.

The collector talks to OpenStack only through a (mocked) OpenStackClient, so
nothing here touches a real CloudKitty or Nova.

Run with: pytest tests/test_usage_collector.py -v
"""

from unittest.mock import Mock

import pytest

from waldur_site_agent_openstack.usage_collector import (
    DEFAULT_FLAVOR_GROUPBY,
    TOTAL_KEY,
    UsageCollector,
)


@pytest.fixture
def client() -> Mock:
    """Mock OpenStackClient: resolves any project name to a fixed id."""
    c = Mock()
    c._find_project.return_value = Mock(id="proj-id")
    return c


@pytest.fixture
def collector(client: Mock) -> UsageCollector:
    return UsageCollector(
        client,
        backend_components={"cores": {}, "ram": {}},
        flavor_groupby=["flavor_id"],
        memory_divisor=1024.0,
    )


def _flavors(client: Mock, mapping: dict) -> None:
    """Wire client.get_flavor to return Mock(vcpus=.., ram=..) per reference."""
    client.get_flavor.side_effect = lambda ref: mapping.get(ref)


class TestCollect:
    def test_sums_flavor_specs_resolved_from_nova(self, collector, client):
        client.get_cloudkitty_summary.return_value = [
            {"flavor_id": "f1", "qty": 2},  # 2 small VMs
            {"flavor_id": "f2", "qty": 1},  # 1 large VM
        ]
        _flavors(
            client,
            {
                "f1": Mock(vcpus=2, ram=4096),  # 2 vCPU, 4 GB
                "f2": Mock(vcpus=8, ram=16384),  # 8 vCPU, 16 GB
            },
        )
        total = collector.collect(["proj-1"])["proj-1"][TOTAL_KEY]
        # cores = 2*2 + 8*1 = 12
        assert total["cores"] == 12.0
        # ram_mb = 4096*2 + 16384*1 = 24576 -> /1024 = 24 GB
        assert total["ram"] == 24.0

    def test_uses_row_metadata_without_nova_lookup(self, collector, client):
        client.get_cloudkitty_summary.return_value = [
            {"flavor_id": "f1", "qty": 3, "vcpus": 4, "memory": 8192},
        ]
        total = collector.collect(["proj-1"])["proj-1"][TOTAL_KEY]
        assert total["cores"] == 12.0  # 4 * 3
        assert total["ram"] == 24.0  # 8192*3 / 1024
        client.get_flavor.assert_not_called()

    def test_flavor_lookup_is_cached(self, collector, client):
        client.get_cloudkitty_summary.return_value = [
            {"flavor_id": "f1", "qty": 1},
            {"flavor_id": "f1", "qty": 2},
        ]
        _flavors(client, {"f1": Mock(vcpus=2, ram=1024)})
        total = collector.collect(["proj-1"])["proj-1"][TOTAL_KEY]
        assert total["cores"] == 6.0  # 2 * (1+2)
        client.get_flavor.assert_called_once_with("f1")

    def test_unresolvable_flavor_skipped(self, collector, client):
        client.get_cloudkitty_summary.return_value = [
            {"flavor_id": "ghost", "qty": 5},
            {"flavor_id": "f1", "qty": 1},
        ]
        _flavors(client, {"f1": Mock(vcpus=4, ram=2048)})
        total = collector.collect(["proj-1"])["proj-1"][TOTAL_KEY]
        assert total["cores"] == 4.0
        assert total["ram"] == 2.0

    def test_invalid_qty_skipped(self, collector, client):
        client.get_cloudkitty_summary.return_value = [
            {"flavor_id": "f1", "qty": "nope"},
            {"flavor_id": "f1", "qty": 2},
        ]
        _flavors(client, {"f1": Mock(vcpus=2, ram=1024)})
        total = collector.collect(["proj-1"])["proj-1"][TOTAL_KEY]
        assert total["cores"] == 4.0

    def test_memory_divisor_applied(self, client):
        # divisor=1 -> RAM reported in MB as-is
        collector = UsageCollector(
            client, flavor_groupby=["flavor_id"], memory_divisor=1.0
        )
        client.get_cloudkitty_summary.return_value = [{"flavor_id": "f1", "qty": 1}]
        _flavors(client, {"f1": Mock(vcpus=1, ram=2048)})
        total = collector.collect(["proj-1"])["proj-1"][TOTAL_KEY]
        assert total["ram"] == 2048.0

    def test_empty_rows_yield_empty_total(self, collector, client):
        client.get_cloudkitty_summary.return_value = []
        assert collector.collect(["proj-1"])["proj-1"][TOTAL_KEY] == {}

    def test_project_not_found_skipped(self, collector, client):
        client._find_project.return_value = None
        report = collector.collect(["ghost"])
        assert report == {}
        client.get_cloudkitty_summary.assert_not_called()

    def test_cloudkitty_failure_skips_project(self, collector, client):
        client.get_cloudkitty_summary.side_effect = Exception("boom")
        assert collector.collect(["proj-1"]) == {}

    def test_explicit_window_forwarded(self, collector, client):
        client.get_cloudkitty_summary.return_value = []
        collector.collect(
            ["proj-1"], begin="2026-06-01T00:00:00", end="2026-06-05T00:00:00"
        )
        args = client.get_cloudkitty_summary.call_args.args
        assert "2026-06-01T00:00:00" in args
        assert "2026-06-05T00:00:00" in args

    def test_default_window_is_month_to_now(self, collector, client):
        client.get_cloudkitty_summary.return_value = []
        collector.collect(["proj-1"])
        _pid, begin, end = client.get_cloudkitty_summary.call_args.args[:3]
        assert begin.endswith("-01T00:00:00")  # first of the month
        assert begin < end

    def test_groupby_forwarded(self, collector, client):
        client.get_cloudkitty_summary.return_value = []
        collector.collect(["proj-1"])
        assert client.get_cloudkitty_summary.call_args.kwargs["groupby"] == (
            "flavor_id",
        )


class TestDefaults:
    def test_default_flavor_groupby_when_none(self, client):
        coll = UsageCollector(client)
        assert coll.flavor_groupby == DEFAULT_FLAVOR_GROUPBY
