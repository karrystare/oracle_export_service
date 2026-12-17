"""Request metrics: counted in memory as requests finish, written to SQLite every few seconds."""

import threading
from datetime import datetime

from export_service.domain.http_metrics import HttpMetric, MinuteTotals
from export_service.ports.clock import Clock
from export_service.ports.metrics import HttpMetricsStore


class HttpMetricsService:
    def __init__(self, store: HttpMetricsStore, clock: Clock) -> None:
        self._store = store
        self._clock = clock
        self._totals = MinuteTotals()
        self._lock = threading.Lock()

    def record(self, route: str, method: str, status: int, duration_ms: float) -> None:
        """Count one finished request. Cheap: nothing is written until flush()."""
        with self._lock:
            self._totals.add(self._clock.now(), route, method, status, duration_ms)

    def flush(self) -> None:
        with self._lock:
            pending = self._totals.drain()
        self._store.add(pending)

    def since(self, cutoff: datetime) -> list[HttpMetric]:
        return self._store.since(cutoff)
