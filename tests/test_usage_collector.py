"""
Tests for UsageCollector — metric ingestion and format conversion.

Run with: pytest tests/test_usage_collector.py -v
"""

import pytest

from waldur_site_agent_openstack.usage_collector import TOTAL_KEY, UsageCollector


@pytest.fixture
def collector():
    """UsageCollector with test backend_components."""
    components = {
        "cores": {"unit_factor": 1},
        "ram": {"unit_factor": 1024},
        "storage_hot": {"unit_factor": 1},
    }
    return UsageCollector(components)


class TestIngestMetrics:
    def test_basic_ingestion(self, collector):
        raw = [
            {
                "project": "proj-1",
                "user": "alice",
                "metric": "vcpu_hours",
                "value": 100,
            },
            {"project": "proj-1", "user": "bob", "metric": "vcpu_hours", "value": 50},
        ]
        report = collector.ingest_metrics(raw)

        assert "proj-1" in report
        assert report["proj-1"][TOTAL_KEY]["cores"] == 150
        assert report["proj-1"]["alice"]["cores"] == 100
        assert report["proj-1"]["bob"]["cores"] == 50

    def test_unit_factor_applied(self, collector):
        """ram has unit_factor=1024, so value is multiplied."""
        raw = [
            {
                "project": "proj-1",
                "user": "alice",
                "metric": "ram_gb_hours",
                "value": 4,
            },
        ]
        report = collector.ingest_metrics(raw)
        assert report["proj-1"]["alice"]["ram"] == 4096
        assert report["proj-1"][TOTAL_KEY]["ram"] == 4096

    def test_unknown_metric_skipped(self, collector):
        raw = [
            {
                "project": "proj-1",
                "user": "alice",
                "metric": "unknown_metric",
                "value": 99,
            },
        ]
        report = collector.ingest_metrics(raw)
        assert report == {}

    def test_missing_project_skipped(self, collector):
        raw = [
            {"user": "alice", "metric": "vcpu_hours", "value": 10},
        ]
        report = collector.ingest_metrics(raw)
        assert report == {}

    def test_multiple_projects(self, collector):
        raw = [
            {"project": "proj-1", "user": "alice", "metric": "vcpu_hours", "value": 10},
            {"project": "proj-2", "user": "bob", "metric": "vcpu_hours", "value": 20},
        ]
        report = collector.ingest_metrics(raw)
        assert len(report) == 2
        assert report["proj-1"][TOTAL_KEY]["cores"] == 10
        assert report["proj-2"][TOTAL_KEY]["cores"] == 20

    def test_empty_input(self, collector):
        assert collector.ingest_metrics([]) == {}

    def test_aggregation(self, collector):
        """Multiple entries for same user+project+metric are summed."""
        raw = [
            {"project": "proj-1", "user": "alice", "metric": "vcpu_hours", "value": 10},
            {"project": "proj-1", "user": "alice", "metric": "vcpu_hours", "value": 20},
        ]
        report = collector.ingest_metrics(raw)
        assert report["proj-1"]["alice"]["cores"] == 30
        assert report["proj-1"][TOTAL_KEY]["cores"] == 30


class TestGetLatestReport:
    def test_returns_empty(self, collector):
        """Placeholder: returns empty until external source is configured."""
        assert collector.get_latest_report() == {}
