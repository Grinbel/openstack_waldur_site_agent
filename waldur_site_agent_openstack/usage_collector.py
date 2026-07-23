"""
Usage collection from CloudKitty (flavor-based), converted to Waldur format.

CloudKitty is configured to meter VM usage **per flavor**. For each project we
ask CloudKitty for usage grouped by flavor, expand every flavor into its compute
specs (vCPUs and memory), and sum across all flavors — weighted by the usage
quantity CloudKitty reports for each. The totals are reported to Waldur as
``cores`` and ``ram`` (memory converted MB -> GB here, in this module)::

    {"<resource_backend_id>": {"TOTAL_ACCOUNT_USAGE": {"cores": ..., "ram": ...}}}

Flavor specs are taken from the CloudKitty row itself when it carries
``vcpus``/``memory`` (i.e. they are part of the groupby); otherwise they are
resolved from Nova by flavor id/name (cached per run). Only the per-project
TOTAL is produced — CloudKitty aggregates per tenant, not per Waldur user.
"""

import datetime
from typing import TYPE_CHECKING, Optional

import structlog

if TYPE_CHECKING:
    from waldur_site_agent_openstack.openstack_client import OpenStackClient

logger = structlog.get_logger()

TOTAL_KEY = "TOTAL_ACCOUNT_USAGE"

# Waldur components the flavor expansion feeds.
CORES_COMPONENT = "cores"
RAM_COMPONENT = "ram"

# CloudKitty groupby field(s) used to identify the flavor when none configured.
DEFAULT_FLAVOR_GROUPBY = ["flavor_id"]

_ISO_FORMAT = "%Y-%m-%dT%H:%M:%S"


class UsageCollector:
    """Pulls per-project flavor usage from CloudKitty and converts it for Waldur.

    Args:
        client: OpenStackClient used to query CloudKitty, resolve project names
            to IDs, and look up flavor specs from Nova.
        backend_components: Offering components (kept for reference / wiring).
        flavor_groupby: CloudKitty groupby field(s) identifying the flavor.
            Falls back to :data:`DEFAULT_FLAVOR_GROUPBY`.
        memory_divisor: CloudKitty memory unit (MB) per Waldur RAM unit (GB);
            reported RAM = summed_memory / memory_divisor (1024 = MB -> GB).
        api_version: CloudKitty API version path segment (``"v2"``).
    """

    def __init__(
        self,
        client: "OpenStackClient",
        backend_components: Optional[dict[str, dict]] = None,
        flavor_groupby: Optional[list[str]] = None,
        memory_divisor: float = 1024.0,
        api_version: str = "v2",
    ) -> None:
        self.client = client
        self.backend_components = backend_components or {}
        self.flavor_groupby = (
            list(flavor_groupby) if flavor_groupby else list(DEFAULT_FLAVOR_GROUPBY)
        )
        self.memory_divisor = memory_divisor or 1024.0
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
            ``{backend_id: {"TOTAL_ACCOUNT_USAGE": {"cores": .., "ram": ..}}}``.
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
                    project.id,
                    begin,
                    end,
                    groupby=tuple(self.flavor_groupby),
                    api_version=self.api_version,
                )
            except Exception as exc:
                logger.warning(
                    "usage.cloudkitty.query_failed",
                    resource_backend_id=backend_id,
                    error=str(exc),
                )
                continue

            report[backend_id] = {TOTAL_KEY: self._sum_flavors(rows, backend_id)}

        logger.info("usage.report.built", projects=len(report), begin=begin, end=end)
        return report

    def _sum_flavors(
        self, rows: list[dict], resource_backend_id: str
    ) -> dict[str, float]:
        """Expand each flavor row into vCPU/RAM and accumulate, weighted by qty.

        ``cores = Σ flavor.vcpus * qty`` and ``ram = Σ flavor.memory * qty``,
        then RAM is divided by ``memory_divisor`` to reach Waldur units (GB).
        """
        total_vcpus = 0.0
        total_memory = 0.0
        flavor_cache: dict[str, Optional[tuple[float, float]]] = {}

        for row in rows:
            qty = row.get("qty")
            if qty is None:
                continue
            try:
                qty = float(qty)
            except (TypeError, ValueError):
                logger.warning(
                    "usage.qty.invalid",
                    qty=row.get("qty"),
                    resource_backend_id=resource_backend_id,
                )
                continue

            specs = self._flavor_specs(row, flavor_cache, resource_backend_id)
            if specs is None:
                continue
            vcpus, memory = specs
            total_vcpus += vcpus * qty
            total_memory += memory * qty

        total: dict[str, float] = {}
        if total_vcpus:
            total[CORES_COMPONENT] = total_vcpus
        if total_memory:
            total[RAM_COMPONENT] = total_memory / self.memory_divisor
        return total

    def _flavor_specs(
        self,
        row: dict,
        cache: dict[str, Optional[tuple[float, float]]],
        resource_backend_id: str,
    ) -> Optional[tuple[float, float]]:
        """Return ``(vcpus, memory)`` for a CloudKitty row.

        Prefers specs carried in the row (when vcpus/memory are part of the
        groupby), then falls back to a cached Nova flavor lookup.
        """
        # 1) Specs present directly in the CloudKitty row.
        vcpus = row.get("vcpus")
        memory = row.get("memory")
        if memory is None:
            memory = row.get("memory_mb")
        if vcpus is not None and memory is not None:
            try:
                return float(vcpus), float(memory)
            except (TypeError, ValueError):
                pass  # fall through to Nova lookup

        # 2) Resolve the flavor reference from Nova.
        ref = None
        for key in (*self.flavor_groupby, "flavor_id", "flavor", "flavor_name"):
            if row.get(key):
                ref = row[key]
                break
        if not ref:
            logger.warning(
                "usage.flavor.unidentified",
                row=row,
                resource_backend_id=resource_backend_id,
            )
            return None
        if ref in cache:
            return cache[ref]

        flavor = self.client.get_flavor(ref)
        if flavor is None:
            logger.warning(
                "usage.flavor.not_found",
                flavor=ref,
                resource_backend_id=resource_backend_id,
            )
            cache[ref] = None
            return None

        specs = (float(flavor.vcpus), float(flavor.ram))
        cache[ref] = specs
        return specs

    @staticmethod
    def _current_month_window() -> tuple[str, str]:
        """Return (month_start, now) as ISO 8601 strings in UTC."""
        now = datetime.datetime.now(datetime.timezone.utc)
        start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        return start.strftime(_ISO_FORMAT), now.strftime(_ISO_FORMAT)
