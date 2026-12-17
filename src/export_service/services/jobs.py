"""Running Definitions as Jobs, and keeping the Job Log in step with what each Worker reports."""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta

from export_service.domain.accounts import Account
from export_service.domain.audit import AuditAction
from export_service.domain.definitions import Definition
from export_service.domain.jobs import (
    DefinitionSnapshot,
    ExportRequest,
    Job,
    JobEvent,
    JobKind,
    JobStage,
    JobStatus,
    OutputKind,
)
from export_service.ports.audit import AuditLog
from export_service.ports.clock import Clock
from export_service.ports.definitions import DefinitionRepository
from export_service.ports.jobs import (
    JobRepository,
    JobRunner,
    MemorySampled,
    NewJob,
    OutputBuilt,
    ResultStore,
    RowsFetched,
    StageReached,
    StoredOutput,
    WorkerEvent,
    WorkerFailed,
    WorkerFinished,
    WorkerStarted,
)
from export_service.ports.system import SystemMonitor

logger = logging.getLogger("export_service.jobs")

# How often a running Job's memory and progress go into job_events.
SAMPLE_EVERY = timedelta(seconds=1)


class DefinitionNotRunnable(LookupError):
    """The Definition doesn't exist, or was deleted."""


class JobChangeRefused(PermissionError):
    """Not allowed, or not possible for a Job in this state."""


class JobsStopping(RuntimeError):
    """The service is shutting down and starts no new Jobs."""


@dataclass
class _Live:
    """What the main process knows about a running Job between Job Log writes."""

    stage: JobStage = JobStage.QUEUED
    rows_done: int = 0
    memory_now: int | None = None
    memory_peak: int | None = None
    last_sample_at: datetime | None = None


class JobService:
    def __init__(
        self,
        jobs: JobRepository,
        definitions: DefinitionRepository,
        runner: JobRunner,
        results: ResultStore,
        clock: Clock,
        audit: AuditLog,
        monitor: SystemMonitor,
        memory_reserve: int,
        shutdown_grace_seconds: float = 30,
    ) -> None:
        self._jobs = jobs
        self._definitions = definitions
        self._runner = runner
        self._results = results
        self._clock = clock
        self._audit = audit
        self._monitor = monitor
        self._memory_reserve = memory_reserve
        self._shutdown_grace_seconds = shutdown_grace_seconds
        self._live: dict[int, _Live] = {}
        self._cancelled_by: dict[int, str] = {}
        self._stopping = False
        self._lock = threading.Lock()
        self._started_listeners: list[Callable[[Job], None]] = []
        self._finished_listeners: list[Callable[[Job], None]] = []

    def when_started(self, listener: Callable[[Job], None]) -> None:
        """Call listener with each Job once its Worker has started."""
        self._started_listeners.append(listener)

    def when_finished(self, listener: Callable[[Job], None]) -> None:
        """Call listener with each Job once it has ended, its Job Log entry complete."""
        self._finished_listeners.append(listener)

    # Lifecycle ------------------------------------------------------------------------------------

    def recover_after_restart(self) -> int:
        """Jobs a previous run of the service left queued or running can't finish now: fail them."""
        unfinished = self._jobs.unfinished()
        for job in unfinished:
            self._jobs.update(job.id, status=JobStatus.FAILED_RESTART, error_type="ServiceRestarted",
                              error_message="Service restarted.", finished_at=self._clock.now())
        if unfinished:
            logger.warning("jobs failed by a restart", extra={"job_ids": [job.id for job in unfinished]})
        return len(unfinished)

    def start(self) -> None:
        self._runner.start(self._on_event)

    def stop(self) -> None:
        """Start nothing new; running Jobs get the grace period, then are killed (failed_shutdown)."""
        with self._lock:
            self._stopping = True
        self._runner.stop(grace_seconds=self._shutdown_grace_seconds)

    # Use cases ------------------------------------------------------------------------------------

    def default_memory_cap(self) -> int:
        """Server RAM minus the reserve: "needs more RAM than this server can give it".
        On a server with no more RAM than the reserve, half its RAM."""
        total = self._monitor.total_memory()
        cap = total - self._memory_reserve
        return cap if cap > 0 else total // 2

    def ensure_accepting(self) -> None:
        with self._lock:
            if self._stopping:
                raise JobsStopping()

    def run_export(self, actor: Account, definition_id: int, params: dict[str, str]) -> Job:
        self.ensure_accepting()
        definition = self._definitions.get(definition_id)
        if definition is None:
            raise DefinitionNotRunnable(definition_id)
        snapshot = snapshot_of(definition)
        values = bound_values(definition, params)
        template = self._definitions.template(definition.id) if definition.output_xlsx else None
        cap = self.default_memory_cap()
        job = self._jobs.add(
            NewJob(
                kind=JobKind.EXPORT,
                definition_id=definition.id,
                snapshot_json=json.dumps(snapshot.to_dict()),
                params_json=json.dumps(values),
                requested_by=actor.id,
                queued_at=self._clock.now(),
                memory_cap_bytes=cap,
            )
        )
        logger.info("job queued", extra={"job_id": job.id, "definition_id": definition.id, "account_id": actor.id})
        self._runner.submit(
            ExportRequest(job.id, snapshot, values, template.data if template else None, memory_cap_bytes=cap)
        )
        return job

    def submit_scheduled(self, job: Job, template: bytes | None, output_dir: str) -> None:
        """Queue a Scheduled Run already in the Job Log. Its Outputs go to output_dir, not back here."""
        logger.info("scheduled run queued", extra={"job_id": job.id, "definition_id": job.definition_id,
                                                   "schedule_id": job.schedule_id})
        self._runner.submit(ExportRequest(job.id, job.snapshot, job.params, template, keep_outputs=False,
                                          memory_cap_bytes=job.memory_cap_bytes, output_dir=output_dir))

    def run_ramp_step(self, ramp, step_no: int, rows: int, template: bytes | None,
                      retry_of_job_id: int | None = None) -> Job:
        """One Ramp Step: the Ramp Test's Snapshot, Parameters and Memory Cap, limited to rows.
        Its Outputs are measured and thrown away."""
        self.ensure_accepting()
        job = self._jobs.add(
            NewJob(
                kind=JobKind.RAMP_STEP,
                definition_id=ramp.definition_id,
                snapshot_json=json.dumps(ramp.snapshot.to_dict()),
                params_json=json.dumps(ramp.params),
                requested_by=ramp.created_by,
                queued_at=self._clock.now(),
                row_limit=rows,
                memory_cap_bytes=ramp.memory_cap_bytes,
                ramp_test_id=ramp.id,
                ramp_step_no=step_no,
                retry_of_job_id=retry_of_job_id,
            )
        )
        logger.info("ramp step queued", extra={"job_id": job.id, "ramp_test_id": ramp.id, "rows": rows})
        self._runner.submit(ExportRequest(job.id, ramp.snapshot, ramp.params, template, row_limit=rows,
                                          keep_outputs=False, memory_cap_bytes=ramp.memory_cap_bytes,
                                          exclusive=True))
        return job

    def cancel(self, actor: Account, job_id: int, reason: str | None = None) -> None:
        if not actor.is_admin:
            raise JobChangeRefused("Only Admins can cancel Jobs.")
        job = self._jobs.get(job_id)
        if job is None or job.status.is_finished:
            raise JobChangeRefused("That Job has already ended.")
        with self._lock:
            self._cancelled_by[job_id] = f"Cancelled by {actor.name}" + (f": {reason}." if reason else ".")
        self._audit.record(self._clock.now(), actor.id, AuditAction.JOB_CANCELLED, "job", job_id,
                           {"job_id": job_id, "definition": job.snapshot.name, "status": job.status.value})
        if not self._runner.cancel(job_id):
            # The runner has no record of it (e.g. it ended between the check and now).
            logger.info("cancel found no worker", extra={"job_id": job_id})

    def cancel_queued_exports(self, account_id: int, by: Account, reason: str) -> int:
        queued = [job for job in self._jobs.find(requested_by=account_id, status=JobStatus.QUEUED)
                  if job.kind is JobKind.EXPORT]
        for job in queued:
            self.cancel(by, job.id, reason)
        return len(queued)

    def get(self, actor: Account, job_id: int) -> Job | None:
        job = self._jobs.get(job_id)
        if job is None or not job.visible_to(actor):
            return None
        with self._lock:
            live = self._live.get(job.id)
            if live is None:
                return job
            return replace(job, rows_done=live.rows_done, memory_now_bytes=live.memory_now,
                           peak_rss_bytes=max(live.memory_peak or 0, job.peak_rss_bytes or 0) or None)

    def list(
        self,
        actor: Account,
        definition_id: int | None = None,
        status: JobStatus | None = None,
        requested_by: int | None = None,
    ) -> list[Job]:
        """Newest first. Users only ever see their own Jobs; Admins see everyone's."""
        if not actor.is_admin:
            requested_by = actor.id
        return self._jobs.find(requested_by=requested_by, definition_id=definition_id, status=status)

    def events(self, job_id: int) -> list[JobEvent]:
        return self._jobs.events(job_id)

    def output(self, actor: Account, job_id: int, kind: OutputKind) -> StoredOutput | None:
        """The Output's bytes, if this Account may have them and they haven't expired."""
        if self.get(actor, job_id) is None:
            return None
        return self._results.get(job_id, kind)

    def last_runs(self) -> dict[int, Job]:
        return self._jobs.last_runs()

    # Worker events --------------------------------------------------------------------------------

    def _on_event(self, event: WorkerEvent) -> None:
        now = self._clock.now()
        job_id = event.job_id
        match event:
            case WorkerStarted():
                with self._lock:
                    self._live[job_id] = _Live(stage=JobStage.STARTING)
                self._jobs.update(job_id, status=JobStatus.RUNNING, stage=JobStage.STARTING, started_at=now,
                                  worker_pid=event.pid, concurrent_jobs_at_start=event.running_jobs - 1,
                                  host_total_mem=event.host_total_mem, host_avail_mem_at_start=event.host_avail_mem)
                logger.info("job started", extra={"job_id": job_id, "worker_pid": event.pid})
                self._tell(self._started_listeners, job_id)
            case MemorySampled():
                self._memory_sampled(event, now)
            case StageReached():
                with self._lock:
                    live = self._live.setdefault(job_id, _Live())
                    live.stage, live.rows_done = event.stage, event.rows_done
                self._jobs.update(job_id, stage=event.stage)
            case RowsFetched():
                self._jobs.update(job_id, rows=event.rows, columns=event.columns, fetch_ms=event.fetch_ms,
                                  fetch_method=event.fetch_method)
            case OutputBuilt():
                self._output_built(event)
            case WorkerFinished():
                live = self._finish(job_id)
                self._jobs.update(job_id, status=JobStatus.SUCCEEDED, stage=JobStage.READY, finished_at=now,
                                  peak_rss_bytes=_peak(live, event.peak_bytes))
                logger.info("job succeeded", extra={"job_id": job_id, "peak_rss_bytes": _peak(live, event.peak_bytes)})
                self._tell(self._finished_listeners, job_id)
            case WorkerFailed():
                live = self._finish(job_id)
                with self._lock:
                    cancelled_by = self._cancelled_by.pop(job_id, None)
                message = cancelled_by if event.status is JobStatus.CANCELLED and cancelled_by else event.message
                # The stage stays where the Worker got to, so the page can say what it was doing.
                self._jobs.update(job_id, status=event.status, finished_at=now, error_type=event.error_type,
                                  error_message=message, rows_done_at_failure=live.rows_done,
                                  peak_rss_bytes=_peak(live, event.peak_bytes))
                logger.warning("job failed", extra={"job_id": job_id, "status": event.status.value,
                                                    "error_type": event.error_type})
                self._tell(self._finished_listeners, job_id)

    def _tell(self, listeners: list[Callable[[Job], None]], job_id: int) -> None:
        if not listeners:
            return
        job = self._jobs.get(job_id)
        for listener in listeners:
            try:
                listener(job)
            except Exception:
                logger.exception("a job listener failed", extra={"job_id": job_id})

    def _memory_sampled(self, event: MemorySampled, now: datetime) -> None:
        with self._lock:
            live = self._live.setdefault(event.job_id, _Live())
            live.memory_now = event.private_bytes
            live.memory_peak = max(live.memory_peak or 0, event.private_bytes)
            due = live.last_sample_at is None or now - live.last_sample_at >= SAMPLE_EVERY
            if due:
                live.last_sample_at = now
                sample = JobEvent(event.job_id, now, live.stage, event.private_bytes, live.rows_done)
        if due:
            self._jobs.add_event(sample)

    def _output_built(self, event: OutputBuilt) -> None:
        if event.kind is OutputKind.XLSX:
            self._jobs.update(event.job_id, xlsx_bytes=event.size, xlsx_ms=event.build_ms, sheets=event.sheets,
                              cleaning_counts=event.cleaning_counts or {})
        else:
            self._jobs.update(event.job_id, json_bytes=event.size, json_ms=event.build_ms)
        if event.data is not None and not self._results.put(event.job_id, event.kind, event.data):
            logger.warning("output too big to keep in memory",
                           extra={"job_id": event.job_id, "kind": event.kind.value, "bytes": event.size})

    def _finish(self, job_id: int) -> _Live:
        with self._lock:
            return self._live.pop(job_id, None) or _Live()


def snapshot_of(definition: Definition) -> DefinitionSnapshot:
    return DefinitionSnapshot(
        definition_id=definition.id,
        name=definition.name,
        connection_name=definition.connection_name,
        sql_text=definition.sql_text,
        output_xlsx=definition.output_xlsx,
        output_json=definition.output_json,
        template_filename=definition.template_filename,
        template_sha256=definition.template_sha256,
        target_sheet=definition.target_sheet,
        start_cell=definition.start_cell,
        write_headers=definition.write_headers,
        rows_per_sheet=definition.rows_per_sheet,
    )


def bound_values(definition: Definition, params: dict[str, str]) -> dict[str, str]:
    """Parameters are always bound as text; one left out is bound as empty text."""
    return {name: str(params.get(name, "")) for name in definition.parameters}


def _peak(live: _Live, reported: int | None) -> int | None:
    """Peak Memory: the higher of the watchdog's highest sample and the Worker's own reading."""
    return max(live.memory_peak or 0, reported or 0) or None
