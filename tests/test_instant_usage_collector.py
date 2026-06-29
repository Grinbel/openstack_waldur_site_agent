"""Tests for InstantUsageCollector (Nova/Cinder point-in-time usage)."""

from unittest.mock import Mock

from waldur_site_agent_openstack.instant_usage_collector import (
    TOTAL_KEY,
    InstantUsageCollector,
)

BACKEND_COMPONENTS = {
    "cores": {"accounting_type": "limit", "unit_factor": 1},
    "ram": {"accounting_type": "limit", "unit_factor": 1024},  # Nova MB -> Waldur GB
    "instances": {"accounting_type": "limit", "unit_factor": 1},
    "gigabytes_nvme": {"accounting_type": "limit", "unit_factor": 1},
    # operator ceiling — usage must NOT be reported to Waldur
    "gigabytes": {"accounting_type": "usage", "unit_factor": 1, "limit": -1},
}


class TestInstantUsageCollector:
    def test_converts_units_and_filters_to_limit(self):
        client = Mock()
        client.get_resource_usage.return_value = {
            "cores": 6,
            "ram": 8192,  # MB
            "instances": 2,
            "gigabytes_nvme": 50,
            "gigabytes": 100,  # usage component -> dropped
        }
        collector = InstantUsageCollector(client, BACKEND_COMPONENTS)

        total = collector.collect(["proj-1"])["proj-1"][TOTAL_KEY]

        assert total["cores"] == 6
        assert total["ram"] == 8  # 8192 / 1024
        assert total["instances"] == 2
        assert total["gigabytes_nvme"] == 50
        # operator-ceiling (usage) component never reaches Waldur
        assert "gigabytes" not in total

    def test_unknown_keys_ignored(self):
        client = Mock()
        client.get_resource_usage.return_value = {"cores": 3, "floating_ips": 1}
        collector = InstantUsageCollector(client, BACKEND_COMPONENTS)

        total = collector.collect(["p"])["p"][TOTAL_KEY]

        assert total == {"cores": 3}

    def test_empty_usage(self):
        client = Mock()
        client.get_resource_usage.return_value = {}
        collector = InstantUsageCollector(client, BACKEND_COMPONENTS)

        assert collector.collect(["p"]) == {"p": {TOTAL_KEY: {}}}

    def test_begin_end_are_ignored(self):
        """Instant snapshot — begin/end exist only for signature parity."""
        client = Mock()
        client.get_resource_usage.return_value = {"cores": 1}
        collector = InstantUsageCollector(client, BACKEND_COMPONENTS)

        report = collector.collect(["p"], begin="2026-06-01", end="2026-06-25")

        assert report["p"][TOTAL_KEY] == {"cores": 1}

    def test_multiple_projects(self):
        client = Mock()
        client.get_resource_usage.side_effect = (
            lambda backend_id: {"cores": 1} if backend_id == "a" else {"cores": 2}
        )
        collector = InstantUsageCollector(client, BACKEND_COMPONENTS)

        report = collector.collect(["a", "b"])

        assert report["a"][TOTAL_KEY]["cores"] == 1
        assert report["b"][TOTAL_KEY]["cores"] == 2
