"""Request metrics: per-minute totals for each route, method and status class (spec §10, §11)."""

from dataclasses import dataclass, replace
from datetime import datetime


@dataclass(frozen=True)
class HttpMetric:
    minute: datetime  # the start of the minute, UTC
    route: str  # the route's path template, like /jobs/{job_id:int}, so one row covers every Job
    method: str
    status_class: str  # 2xx, 3xx, 4xx or 5xx
    count: int
    total_ms: float
    max_ms: float


def status_class(status: int) -> str:
    return f"{status // 100}xx"


class MinuteTotals:
    """Requests added up in memory until they are written out. Not thread-safe: the caller locks."""

    def __init__(self) -> None:
        self._totals: dict[tuple[datetime, str, str, str], HttpMetric] = {}

    def add(self, at: datetime, route: str, method: str, status: int, duration_ms: float) -> None:
        key = (at.replace(second=0, microsecond=0), route, method, status_class(status))
        found = self._totals.get(key)
        if found is None:
            self._totals[key] = HttpMetric(*key, count=1, total_ms=duration_ms, max_ms=duration_ms)
        else:
            self._totals[key] = replace(found, count=found.count + 1, total_ms=found.total_ms + duration_ms,
                                        max_ms=max(found.max_ms, duration_ms))

    def drain(self) -> list[HttpMetric]:
        """Everything added so far, which is then forgotten."""
        totals, self._totals = list(self._totals.values()), {}
        return totals
