"""
Usage collection from CloudKitty, converted to Waldur usage-report format.

Functional decision (2026-06-05): tenant quotas are pushed to OpenStack
(see openstack_client.py), and usage is pulled back from **CloudKitty** — the
OpenStack rating service that meters VM/flavor consumption per project. This
collector turns one CloudKitty ``/summary`` call per project into the structure
the agent expects::

    {
        "<resource_backend_id>": {
            "TOTAL_ACCOUNT_USAGE": {"cores": 1234.0, "ram": 5678.0},
        }
    }

CloudKitty aggregates per project (tenant), not per Waldur user, so only
``TOTAL_ACCOUNT_USAGE`` is produced — per-user breakdown is intentionally
omitted (the agent treats it as optional).
"""

import datetime
from typing import TYPE_CHECKING, Optional

import structlog

if TYPE_CHECKING:
    from waldur_site_agent_openstack.openstack_client import OpenStackClient

logger = structlog.get_logger()

TOTAL_KEY = "TOTAL_ACCOUNT_USAGE"

# Default CloudKitty resource 'type' -> Waldur component key.
# The left-hand keys come from your CloudKitty metrics.yml and MUST be verified
# against your deployment (e.g. `GET /v2/summary?groupby=type`). Override per
# offering via backend_settings.cloudkitty_type_to_component.
DEFAULT_TYPE_TO_COMPONENT: dict[str, str] = {
    "instance": "cores",
}

_ISO_FORMAT = "%Y-%m-%dT%H:%M:%S"


class UsageCollector:
    """Pulls per-project usage from CloudKitty and converts it for Waldur.

    Args:
        client: The OpenStackClient used to query CloudKitty and resolve
            project names to IDs.
        backend_components: Offering components (used to know which components
            exist; values are reported in whatever unit CloudKitty returns).
        type_to_component: CloudKitty ``type`` -> Waldur component map. Falls
            back to :data:`DEFAULT_TYPE_TO_COMPONENT` when ``None``.
        api_version: CloudKitty API version path segment (``"v2"``).
    """

    def __init__(
        self,
        client: "OpenStackClient",
        backend_components: Optional[dict[str, dict]] = None,
        type_to_component: Optional[dict[str, str]] = None,
        api_version: str = "v2",
    ) -> None:
        self.client = client
        self.backend_components = backend_components or {}
        self.type_to_component = type_to_component or dict(DEFAULT_TYPE_TO_COMPONENT)
        self.api_version = api_version

    def collect(
        self,
        resource_backend_ids: list[str],
        begin: Optional[str] = None,
        end: Optional[str] = None,
    ) -> dict[str, dict[str, dict[str, float]]]:
        """Build the Waldur usage report for the given projects.

        Args:
            resource_backend_ids: Project names (Waldur resource backend IDs).
            begin: Period start (ISO 8601). Defaults to the start of the
                current month (UTC).
            end: Period end (ISO 8601). Defaults to now (UTC).

        Returns:
            ``{backend_id: {"TOTAL_ACCOUNT_USAGE": {component: qty}}}``.
            Projects that cannot be resolved or queried are skipped.
        """
        if begin is None or end is None:
            begin, end = self._current_month_window()

        report: dict[str, dict[str, dict[str, float]]] = {}
        for backend_id in resource_backend_ids:
            project = self.client._find_project(backend_id)
            if project is None:
                logger.warning(
                    "usage.project.not_found", resource_backend_id=backend_id
                )
                continue

            try:
                rows = self.client.get_cloudkitty_summary(
                    project.id, begin, end, api_version=self.api_version
                )
            except Exception as exc:
                logger.warning(
                    "usage.cloudkitty.query_failed",
                    resource_backend_id=backend_id,
                    error=str(exc),
                )
                continue

            total = self._rows_to_components(rows, backend_id)
            report[backend_id] = {TOTAL_KEY: total}

        logger.info("usage.report.built", projects=len(report), begin=begin, end=end)
        return report

    def _rows_to_components(
        self, rows: list[dict], resource_backend_id: str
    ) -> dict[str, float]:
        """Sum CloudKitty rows into per-component totals.

        Each row's ``type`` is mapped to a Waldur component and its ``qty`` is
        accumulated. Unmapped types are skipped (logged at debug).
        """
        totals: dict[str, float] = {}
        for row in rows:
            rtype = row.get("type") or row.get("res_type")
            qty = row.get("qty")
            if rtype is None or qty is None:
                continue
            component = self.type_to_component.get(rtype)
            if component is None:
                logger.debug(
                    "usage.type.unmapped",
                    type=rtype,
                    resource_backend_id=resource_backend_id,
                )
                continue
            try:
                totals[component] = totals.get(component, 0.0) + float(qty)
            except (TypeError, ValueError):
                logger.warning(
                    "usage.qty.invalid",
                    type=rtype,
                    qty=qty,
                    resource_backend_id=resource_backend_id,
                )
        return totals

    @staticmethod
    def _current_month_window() -> tuple[str, str]:
        """Return (month_start, now) as ISO 8601 strings in UTC."""
        now = datetime.datetime.now(datetime.timezone.utc)
        start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        return start.strftime(_ISO_FORMAT), now.strftime(_ISO_FORMAT)
