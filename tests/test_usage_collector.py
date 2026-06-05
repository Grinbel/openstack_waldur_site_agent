"""
Tests for UsageCollector — CloudKitty pull + Waldur usage-report conversion.

The collector talks to OpenStack only through a (mocked) OpenStackClient, so
nothing here touches a real CloudKitty.

Run with: pytest tests/test_usage_collector.py -v
"""

from unittest.mock import Mock

import pytest

from waldur_site_agent_openstack.usage_collector import (
    DEFAULT_TYPE_TO_COMPONENT,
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
        type_to_component={"instance": "cores", "cpu": "cores", "memory": "ram"},
    )


class TestCollect:
    def test_builds_total_account_usage(self, collector, client):
        client.get_cloudkitty_summary.return_value = [
            {"type": "cpu", "qty": 10.0},
            {"type": "memory", "qty": 2048.0},
        ]
        report = collector.collect(["proj-1"])
        assert report["proj-1"][TOTAL_KEY]["cores"] == 10.0
        assert report["proj-1"][TOTAL_KEY]["ram"] == 2048.0

    def test_sums_rows_into_same_component(self, collector, client):
        client.get_cloudkitty_summary.return_value = [
            {"type": "instance", "qty": 5},
            {"type": "cpu", "qty": 3},
        ]
        report = collector.collect(["proj-1"])
        assert report["proj-1"][TOTAL_KEY]["cores"] == 8.0

    def test_unmapped_type_skipped(self, collector, client):
        client.get_cloudkitty_summary.return_value = [
            {"type": "volume.size", "qty": 100},
            {"type": "cpu", "qty": 4},
        ]
        report = collector.collect(["proj-1"])
        assert report["proj-1"][TOTAL_KEY] == {"cores": 4.0}

    def test_project_not_found_skipped(self, collector, client):
        client._find_project.return_value = None
        report = collector.collect(["ghost"])
        assert report == {}
        client.get_cloudkitty_summary.assert_not_called()

    def test_cloudkitty_failure_skips_project(self, collector, client):
        client.get_cloudkitty_summary.side_effect = Exception("boom")
        report = collector.collect(["proj-1"])
        assert report == {}

    def test_empty_rows_yield_empty_total(self, collector, client):
        client.get_cloudkitty_summary.return_value = []
        report = collector.collect(["proj-1"])
        assert report["proj-1"][TOTAL_KEY] == {}

    def test_invalid_qty_skipped(self, collector, client):
        client.get_cloudkitty_summary.return_value = [
            {"type": "cpu", "qty": "not-a-number"},
            {"type": "cpu", "qty": 2},
        ]
        report = collector.collect(["proj-1"])
        assert report["proj-1"][TOTAL_KEY]["cores"] == 2.0

    def test_res_type_fallback_key(self, collector, client):
        """CloudKitty v1 summaries use 'res_type' instead of 'type'."""
        client.get_cloudkitty_summary.return_value = [{"res_type": "cpu", "qty": 7}]
        report = collector.collect(["proj-1"])
        assert report["proj-1"][TOTAL_KEY]["cores"] == 7.0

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
        project_id, begin, end = client.get_cloudkitty_summary.call_args.args[:3]
        assert begin.endswith("-01T00:00:00")  # first of the month
        assert begin < end


class TestDefaults:
    def test_default_mapping_when_none(self, client):
        coll = UsageCollector(client, {})
        assert coll.type_to_component == DEFAULT_TYPE_TO_COMPONENT
