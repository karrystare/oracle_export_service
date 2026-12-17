"""The dashboard (screen A, spec §8): what the server is doing now and how exports have behaved recently."""

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta, tzinfo
from pathlib import Path

from export_service.domain.accounts import Account
from export_service.domain.dashboard import Ceiling, DayCounts, PeakBar, RunningJob
from export_service.domain.http_metrics import RouteStats, route_stats
from export_service.ports.clock import Clock
from export_service.ports.dashboard import DashboardQueries
from export_service.ports.system import DiskSpace, SystemMonitor

logger = logging.getLogger("export_service.dashboard")

PEAK_DAYS = 7
HTTP_HOURS = 24
HTTP_ROWS = 10


@dataclass(frozen=True)
class Live:
    """The figures that refresh every couple of seconds."""

    now: datetime
    workers_busy: int
    worker_max: int
    memory_used: int
    memory_total: int
    today: DayCounts
    failed_schedules: int
    disk_free: int | None  # None when the drive can't be read
    ceilings: list[Ceiling]
    running: list[RunningJob]
    queued: int

    def elapsed_seconds(self, job: RunningJob) -> float | None:
        return (self.now - job.started_at).total_seconds() if job.started_at else None


@dataclass(frozen=True)
class HttpPanel:
    errors: list[RouteStats]  # routes with 4xx or 5xx answers, most 5xx first
    slowest: list[RouteStats]  # by average time


class DashboardService:
    def __init__(self, queries: DashboardQueries, schedules, http_metrics, monitor: SystemMonitor, disk: DiskSpace,
                 clock: Clock, zone: tzinfo, worker_max: int, output_dir: Path) -> None:
        self._queries = queries
        self._schedules = schedules
        self._http_metrics = http_metrics
        self._monitor = monitor
        self._disk = disk
        self._clock = clock
        self._zone = zone
        self._worker_max = worker_max
        self._output_dir = output_dir

    def live(self) -> Live:
        now = self._clock.now()
        running = self._queries.running()
        total = self._monitor.total_memory()
        start, end = self._today(now)
        return Live(
            now=now,
            workers_busy=len(running),
            worker_max=self._worker_max,
            memory_used=max(total - self._monitor.available_memory(), 0),
            memory_total=total,
            today=self._queries.day_counts(start, end),
            failed_schedules=len(self._schedules.failing()),
            disk_free=self._disk_free(),
            ceilings=self._queries.ceilings(),
            running=running,
            queued=self._queries.queued_count(),
        )

    def peaks(self) -> list[PeakBar]:
        return self._queries.peaks(self._clock.now() - timedelta(days=PEAK_DAYS))

    def http_panel(self, actor: Account) -> HttpPanel:
        if not actor.is_admin:
            raise PermissionError("The HTTP panel is for Admins.")
        stats = route_stats(self._http_metrics.since(self._clock.now() - timedelta(hours=HTTP_HOURS)))
        errors = sorted((s for s in stats if s.client_errors or s.server_errors),
                        key=lambda s: (-s.server_errors, -s.client_errors, s.route, s.method))
        slowest = sorted(stats, key=lambda s: (-s.average_ms, s.route, s.method))
        return HttpPanel(errors[:HTTP_ROWS], slowest[:HTTP_ROWS])

    def _today(self, now: datetime) -> tuple[datetime, datetime]:
        """Midnight to midnight in the Schedule time zone, the one people here read clocks in."""
        day = now.astimezone(self._zone).date()
        start = datetime.combine(day, time(0), tzinfo=self._zone)
        end = datetime.combine(day + timedelta(days=1), time(0), tzinfo=self._zone)
        return start.astimezone(UTC), end.astimezone(UTC)

    def _disk_free(self) -> int | None:
        try:
            return self._disk.free_bytes(self._output_dir)
        except OSError:
            logger.warning("can't read free disk space", extra={"path": str(self._output_dir)}, exc_info=True)
            return None
