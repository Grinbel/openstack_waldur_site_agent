"""
Usage metric collection and conversion to Waldur format.

External services push metrics in their own formats (vcpu/hour, ram/day, etc.).
This collector normalizes them into the structure Waldur expects::

    {
        "<resource_backend_id>": {
            "TOTAL_ACCOUNT_USAGE": {"cores": 1000, "ram": 2048},
            "user1": {"cores": 500, "ram": 1024},
        }
    }

Design allows future integration with Ceilometer, Prometheus, or any external
metering service without changing the plugin architecture.
"""

from typing import Any

import structlog

logger = structlog.get_logger()

# Maps external metric names to Waldur component names.
# Configurable via backend_settings in a future version.
METRIC_TO_COMPONENT: dict[str, str] = {
    "vcpu_hours": "cores",
    "ram_gb_hours": "ram",
    "storage_hot_gb_hours": "storage_hot",
    "storage_medium_gb_hours": "storage_medium",
    "storage_cold_gb_hours": "storage_cold",
}

TOTAL_KEY = "TOTAL_ACCOUNT_USAGE"


class UsageCollector:
    """Collects usage metrics from external sources and converts to Waldur format.

    Args:
        backend_components: Component definitions from backend config, used for
            unit_factor conversions.
    """

    def __init__(self, backend_components: dict[str, dict]) -> None:
        self.backend_components = backend_components

    def ingest_metrics(self, raw_metrics: list[dict[str, Any]]) -> dict[str, dict]:
        """Convert external metrics to Waldur usage format.

        Each metric dict must have: ``project``, ``user``, ``metric``, ``value``.

        Args:
            raw_metrics: List of metric dicts from external service, e.g.::

                [
                    {"project": "proj-1", "user": "alice", "metric": "vcpu_hours", "value": 120},
                    {"project": "proj-1", "user": "alice", "metric": "ram_gb_hours", "value": 48},
                ]

        Returns:
            Waldur-format usage report dict keyed by resource_backend_id.
        """
        report: dict[str, dict[str, dict[str, int]]] = {}

        for entry in raw_metrics:
            project = entry.get("project")
            user = entry.get("user")
            metric_name = entry.get("metric")
            value = entry.get("value", 0)

            if not project or not metric_name:
                logger.warning(
                    "usage.metric.skipped", entry=entry, reason="missing_fields"
                )
                continue

            component = METRIC_TO_COMPONENT.get(metric_name)
            if component is None:
                logger.debug("usage.metric.unmapped", metric=metric_name)
                continue

            # Apply unit_factor if available
            comp_config = self.backend_components.get(component, {})
            unit_factor = comp_config.get("unit_factor", 1)
            converted_value = int(value * unit_factor)

            # Initialize project entry
            if project not in report:
                report[project] = {TOTAL_KEY: {}}

            # Add to user bucket
            if user:
                if user not in report[project]:
                    report[project][user] = {}
                report[project][user][component] = (
                    report[project][user].get(component, 0) + converted_value
                )

            # Add to total
            report[project][TOTAL_KEY][component] = (
                report[project][TOTAL_KEY].get(component, 0) + converted_value
            )

        logger.info(
            "usage.metrics.ingested", projects=len(report), raw_count=len(raw_metrics)
        )
        return report

    def get_latest_report(self) -> dict[str, dict]:
        """Placeholder: read from local JSON file or webhook endpoint.

        Returns:
            Empty dict until an external source is configured.
        """
        return {}
