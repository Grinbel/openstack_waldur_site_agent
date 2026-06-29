"""
Point-in-time usage collection from Nova + Cinder, converted to Waldur format.

For each project we read the *current* quota usage (``in_use``) from Nova and
Cinder via ``get_quota_set(usage=True)`` and map it onto the offering's
components. This is the "X of Y used" figure shown in Waldur's
``aggregate usage and limits`` table — a snapshot, not a time-integrated total
(that is the parked CloudKitty path, see :mod:`usage_collector`).

Output shape (same contract as :class:`UsageCollector`)::

    {"<resource_backend_id>": {"TOTAL_ACCOUNT_USAGE": {"cores": .., "ram": ..}}}

Only ``accounting_type == "limit"`` components are reported: usage on a non-limit
(``usage``) component must never reach Waldur (see quotas.md, 2026-06-23).
Values are converted to Waldur units via each component's ``unit_factor`` so they
compare like-for-like with the synced limits (e.g. RAM: Nova MB / 1024 -> GB).
"""

from typing import TYPE_CHECKING, Optional

import structlog

if TYPE_CHECKING:
    from waldur_site_agent_openstack.openstack_client import OpenStackClient

logger = structlog.get_logger()

TOTAL_KEY = "TOTAL_ACCOUNT_USAGE"


class InstantUsageCollector:
    """Reports point-in-time Nova/Cinder usage per project to Waldur.

    Args:
        client: OpenStackClient used to read ``in_use`` quota usage.
        backend_components: Offering components (drives unit conversion and the
            limit-only filter). Keys must match the OpenStack-native quota keys.
    """

    def __init__(
        self,
        client: "OpenStackClient",
        backend_components: Optional[dict[str, dict]] = None,
    ) -> None:
        self.client = client
        self.backend_components = backend_components or {}

    def collect(
        self,
        resource_backend_ids: list[str],
        begin: Optional[str] = None,
        end: Optional[str] = None,
    ) -> dict[str, dict[str, dict[str, float]]]:
        """Build the Waldur usage report (instant snapshot) for the projects.

        Args:
            resource_backend_ids: Project names (Waldur resource backend IDs).
            begin: Ignored — usage is a point-in-time snapshot. Present only to
                match the :class:`UsageCollector` signature.
            end: Ignored (see ``begin``).

        Returns:
            ``{backend_id: {"TOTAL_ACCOUNT_USAGE": {component: usage}}}``.
            Projects with no usage / not found yield an empty inner dict.
        """
        report: dict[str, dict[str, dict[str, float]]] = {}
        for backend_id in resource_backend_ids:
            raw_usage = self.client.get_resource_usage(backend_id)
            report[backend_id] = {TOTAL_KEY: self._to_waldur_units(raw_usage)}

        logger.info("usage.instant.report.built", projects=len(report))
        return report

    def _to_waldur_units(self, raw_usage: dict[str, int]) -> dict[str, float]:
        """Filter to limit components and convert backend units to Waldur units.

        Args:
            raw_usage: ``{quota_key: in_use}`` in backend-native units.

        Returns:
            ``{component: usage}`` in Waldur units, limit components only.
        """
        total: dict[str, float] = {}
        for component, value in raw_usage.items():
            data = self.backend_components.get(component)
            if data is None:
                continue
            # Usage on a non-limit component must never be reported to Waldur.
            if data.get("accounting_type") != "limit":
                continue
            unit_factor = data.get("unit_factor", 1) or 1
            total[component] = value / unit_factor
        return total
