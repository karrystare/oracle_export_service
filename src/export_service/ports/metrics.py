"""Where request metrics are kept."""

from datetime import datetime
from typing import Protocol

from export_service.domain.http_metrics import HttpMetric


class HttpMetricsStore(Protocol):
    def add(self, metrics: list[HttpMetric]) -> None:
        """Add these totals to any already stored for the same minute, route, method and status class."""
        ...

    def since(self, cutoff: datetime) -> list[HttpMetric]:
        """Rows for minutes at or after cutoff, oldest first."""
        ...

    def delete_before(self, cutoff: datetime) -> int:
        """Delete rows for minutes before cutoff; return how many."""
        ...
