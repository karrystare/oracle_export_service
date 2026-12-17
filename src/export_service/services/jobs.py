"""Running Definitions as Jobs, and keeping the Job Log in step with what each Worker reports."""

from __future__ import annotations

import json
import logging
import threading
from dataclasses import replace

from export_service.domain.accounts import Account
from export_service.domain.jobs import (
    DefinitionSnapshot,
    ExportRequest,
    Job,
    JobKind,
    JobStage,
    JobStatus,
    OutputKind,
)
from export_service.ports.clock import Clock
from export_service.ports.definitions import DefinitionRepository
from export_service.ports.jobs import (
    JobRepository,
    JobRunner,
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

logger = logging.getLogger("export_service.jobs")


class DefinitionNotRunnable(LookupError):
    """The Definition doesn't exist, or was deleted."""


class JobService:
    def __init__(
        self,
        jobs: JobRepository,
        definitions: DefinitionRepository,
        runner: JobRunner,
        results: ResultStore,
        clock: Clock,
    ) -> None:
        self._jobs = jobs
        self._definitions = definitions
        self._runner = runner
        self._results = results
        self._clock = clock
        # Rows written so far, per running Job. Live progress only; the Job Log keeps the outcome.
        self._rows_done: dict[int, int] = {}
        self._lock = threading.Lock()

    def start(self) -> None:
        self._runner.start(self._on_event)

    def stop(self) -> None:
        self._runner.stop()

    def run_export(self, actor: Account, definition_id: int, params: dict[str, str]) -> Job:
        definition = self._definitions.get(definition_id)
        if definition is None:
            raise DefinitionNotRunnable(definition_id)
        snapshot = DefinitionSnapshot(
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
        # Parameters are always bound as text; one left out is bound as empty text.
        values = {name: str(params.get(name, "")) for name in definition.parameters}
        template = self._definitions.template(definition.id) if definition.output_xlsx else None
        job = self._jobs.add(
            NewJob(
                kind=JobKind.EXPORT,
                definition_id=definition.id,
                snapshot_json=json.dumps(snapshot.to_dict()),
                params_json=json.dumps(values),
                requested_by=actor.id,
                queued_at=self._clock.now(),
            )
        )
        logger.info("job queued", extra={"job_id": job.id, "definition_id": definition.id, "account_id": actor.id})
        self._runner.submit(ExportRequest(job.id, snapshot, values, template.data if template else None))
        return job

    def get(self, actor: Account, job_id: int) -> Job | None:
        job = self._jobs.get(job_id)
        if job is None or not job.visible_to(actor):
            return None
        with self._lock:
            rows_done = self._rows_done.get(job.id, 0)
        return replace(job, rows_done=rows_done)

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

    def output(self, actor: Account, job_id: int, kind: OutputKind) -> StoredOutput | None:
        """The Output's bytes, if this Account may have them and they haven't expired."""
        if self.get(actor, job_id) is None:
            return None
        return self._results.get(job_id, kind)

    def last_runs(self) -> dict[int, Job]:
        return self._jobs.last_runs()

    def _on_event(self, event: WorkerEvent) -> None:
        now = self._clock.now()
        job_id = event.job_id
        match event:
            case WorkerStarted():
                self._jobs.update(job_id, status=JobStatus.RUNNING, stage=JobStage.STARTING, started_at=now,
                                  worker_pid=event.pid, concurrent_jobs_at_start=event.running_jobs - 1)
                logger.info("job started", extra={"job_id": job_id, "worker_pid": event.pid})
            case StageReached():
                with self._lock:
                    self._rows_done[job_id] = event.rows_done
                self._jobs.update(job_id, stage=event.stage)
            case RowsFetched():
                self._jobs.update(job_id, rows=event.rows, columns=event.columns, fetch_ms=event.fetch_ms,
                                  fetch_method=event.fetch_method)
            case OutputBuilt():
                self._output_built(event)
            case WorkerFinished():
                self._finish(job_id)
                self._jobs.update(job_id, status=JobStatus.SUCCEEDED, stage=JobStage.READY, finished_at=now)
                logger.info("job succeeded", extra={"job_id": job_id})
            case WorkerFailed():
                rows_done = self._finish(job_id)
                # The stage stays where the Worker got to, so the page can say what it was doing.
                self._jobs.update(job_id, status=event.status, finished_at=now,
                                  error_type=event.error_type, error_message=event.message,
                                  rows_done_at_failure=rows_done)
                logger.warning("job failed", extra={"job_id": job_id, "status": event.status.value,
                                                    "error_type": event.error_type})

    def _output_built(self, event: OutputBuilt) -> None:
        if event.kind is OutputKind.XLSX:
            self._jobs.update(event.job_id, xlsx_bytes=event.size, xlsx_ms=event.build_ms, sheets=event.sheets,
                              cleaning_counts=event.cleaning_counts or {})
        else:
            self._jobs.update(event.job_id, json_bytes=event.size, json_ms=event.build_ms)
        if event.data is not None and not self._results.put(event.job_id, event.kind, event.data):
            logger.warning("output too big to keep in memory",
                           extra={"job_id": event.job_id, "kind": event.kind.value, "bytes": event.size})

    def _finish(self, job_id: int) -> int:
        with self._lock:
            return self._rows_done.pop(job_id, 0)
