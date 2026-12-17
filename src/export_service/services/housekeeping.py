"""Background upkeep: write out request metrics, and once a day delete old metrics and Job events (spec §10)."""

import logging
from datetime import datetime, timedelta

from export_service.ports.clock import Clock
from export_service.ports.jobs import JobRepository
from export_service.ports.metrics import HttpMetricsStore
from export_service.services.http_metrics import HttpMetricsService

logger = logging.getLogger("export_service.housekeeping")

CLEANUP_EVERY = timedelta(days=1)


class Housekeeping:
    def __init__(self, http_metrics: HttpMetricsService, http_store: HttpMetricsStore, job_log: JobRepository,
                 clock: Clock, retention_days: int) -> None:
        self._http_metrics = http_metrics
        self._http_store = http_store
        self._job_log = job_log
        self._clock = clock
        self._retention = timedelta(days=retention_days)
        self._last_cleanup: datetime | None = None

    def tick(self) -> None:
        """Called every few seconds by a background loop."""
        self._http_metrics.flush()
        now = self._clock.now()
        if self._last_cleanup is None or now - self._last_cleanup >= CLEANUP_EVERY:
            self._last_cleanup = now
            self._clean_up(now - self._retention)

    def _clean_up(self, cutoff: datetime) -> None:
        """Jobs, Ramp Tests and the Audit Log are the evidence, and small: they are kept."""
        metrics = self._http_store.delete_before(cutoff)
        events = self._job_log.delete_events_before(cutoff)
        logger.info("old metrics deleted", extra={"http_metrics": metrics, "job_events": events,
                                                  "cutoff": cutoff.isoformat()})
