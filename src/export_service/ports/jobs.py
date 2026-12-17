"""Ports for running Jobs: the Job Log, the runner, the in-memory result store, and Worker events."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from export_service.domain.accounts import Account
from export_service.domain.jobs import ExportRequest, Job, JobEvent, JobKind, JobStage, JobStatus, OutputKind


# Events the runner reports from a Worker, in the main process.
@dataclass(frozen=True)
class WorkerStarted:
    job_id: int
    pid: int
    running_jobs: int
    host_total_mem: int | None = None
    host_avail_mem: int | None = None


@dataclass(frozen=True)
class MemorySampled:
    """The watchdog's reading of a Worker's private memory."""

    job_id: int
    private_bytes: int


@dataclass(frozen=True)
class StageReached:
    job_id: int
    stage: JobStage
    rows_done: int = 0


@dataclass(frozen=True)
class RowsFetched:
    job_id: int
    rows: int
    columns: int
    fetch_ms: int
    fetch_method: str


@dataclass(frozen=True)
class OutputBuilt:
    job_id: int
    kind: OutputKind
    size: int
    build_ms: int
    data: bytes | None
    sheets: int | None = None
    cleaning_counts: dict[str, int] | None = None


@dataclass(frozen=True)
class WorkerFinished:
    job_id: int
    # The Worker's own peak commit reading, taken just before it reports.
    peak_bytes: int | None = None


@dataclass(frozen=True)
class WorkerFailed:
    job_id: int
    status: JobStatus
    error_type: str
    message: str
    peak_bytes: int | None = None


WorkerEvent = WorkerStarted | MemorySampled | StageReached | RowsFetched | OutputBuilt | WorkerFinished | WorkerFailed


class JobRunner(Protocol):
    def start(self, on_event: Callable[[WorkerEvent], None]) -> None:
        """Begin dispatching. Events arrive on runner threads."""
        ...

    def submit(self, request: ExportRequest) -> None: ...

    def cancel(self, job_id: int) -> bool:
        """Drop a queued Job or kill a running one; a WorkerFailed(cancelled) event follows.
        False if the runner doesn't know the Job (it has already ended)."""
        ...

    def stop(self, grace_seconds: float = 0) -> None:
        """Start nothing new, give running Jobs grace_seconds to end, then kill them.
        Every Job not finished gets a WorkerFailed(failed_shutdown) event."""
        ...


@dataclass(frozen=True)
class NewJob:
    kind: JobKind
    definition_id: int
    snapshot_json: str
    params_json: str
    requested_by: int | None
    queued_at: datetime
    row_limit: int | None = None
    memory_cap_bytes: int | None = None
    ramp_test_id: int | None = None
    ramp_step_no: int | None = None
    retry_of_job_id: int | None = None
    schedule_id: int | None = None
    is_catch_up: bool = False
    schedule_edited_by: int | None = None
    # A Job recorded as already over, such as a skipped Scheduled Run, says so here.
    status: JobStatus = JobStatus.QUEUED
    finished_at: datetime | None = None
    error_message: str | None = None


class JobRepository(Protocol):
    def add(self, job: NewJob) -> Job: ...

    def delete_events_before(self, cutoff: datetime) -> int:
        """Delete progress samples older than cutoff (the Jobs themselves are kept); return how many."""
        ...

    def get(self, job_id: int) -> Job | None: ...

    def find(
        self,
        requested_by: int | None = None,
        definition_id: int | None = None,
        status: JobStatus | None = None,
        limit: int = 200,
    ) -> list[Job]:
        """Newest first."""
        ...

    def ramp_steps(self, ramp_test_id: int) -> list[Job]:
        """A Ramp Test's step Jobs, retries included, oldest first."""
        ...

    def last_runs(self) -> dict[int, Job]:
        """The newest Export or Scheduled Run of each Definition, by Definition id."""
        ...

    def update(self, job_id: int, **fields) -> None:
        """Set columns of the jobs table; datetimes and dicts are converted."""
        ...

    def unfinished(self) -> list[Job]:
        """Jobs still queued or running."""
        ...

    def add_event(self, event: JobEvent) -> None: ...

    def events(self, job_id: int) -> list[JobEvent]:
        """Oldest first."""
        ...


class QueuedExportCanceller(Protocol):
    def cancel_queued_exports(self, account_id: int, by: Account, reason: str) -> int:
        """Cancel the Account's queued Exports; returns how many."""
        ...


@dataclass(frozen=True)
class StoredOutput:
    job_id: int
    kind: OutputKind
    data: bytes
    stored_at: datetime


class ResultStore(Protocol):
    def put(self, job_id: int, kind: OutputKind, data: bytes) -> bool:
        """Keep an Output in memory. False if it is bigger than the whole store."""
        ...

    def get(self, job_id: int, kind: OutputKind) -> StoredOutput | None:
        """The Output, or None if it was never kept, expired or was pushed out."""
        ...
