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


@dataclass(frozen=True)
class RouteStats:
    """One route and method, added up over a stretch of minutes."""

    route: str
    method: str
    count: int
    client_errors: int  # 4xx
    server_errors: int  # 5xx
    total_ms: float
    max_ms: float

    @property
    def average_ms(self) -> float:
        return self.total_ms / self.count if self.count else 0.0


def route_stats(metrics: list[HttpMetric]) -> list[RouteStats]:
    totals: dict[tuple[str, str], RouteStats] = {}
    for metric in metrics:
        key = (metric.route, metric.method)
        found = totals.get(key) or RouteStats(metric.route, metric.method, 0, 0, 0, 0.0, 0.0)
        totals[key] = replace(
            found, count=found.count + metric.count, total_ms=found.total_ms + metric.total_ms,
            max_ms=max(found.max_ms, metric.max_ms),
            client_errors=found.client_errors + (metric.count if metric.status_class == "4xx" else 0),
            server_errors=found.server_errors + (metric.count if metric.status_class == "5xx" else 0))
    return list(totals.values())
