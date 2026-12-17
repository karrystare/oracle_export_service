"""Ports for running Jobs: the Job Log, the runner, the in-memory result store, and Worker events."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from export_service.domain.jobs import ExportRequest, Job, JobKind, JobStage, JobStatus, OutputKind


# Events the runner reports from a Worker, in the main process.
@dataclass(frozen=True)
class WorkerStarted:
    job_id: int
    pid: int
    running_jobs: int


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


@dataclass(frozen=True)
class WorkerFailed:
    job_id: int
    status: JobStatus
    error_type: str
    message: str


WorkerEvent = WorkerStarted | StageReached | RowsFetched | OutputBuilt | WorkerFinished | WorkerFailed


class JobRunner(Protocol):
    def start(self, on_event: Callable[[WorkerEvent], None]) -> None:
        """Begin dispatching. Events arrive on runner threads."""
        ...

    def submit(self, request: ExportRequest) -> None: ...

    def stop(self) -> None: ...


@dataclass(frozen=True)
class NewJob:
    kind: JobKind
    definition_id: int
    snapshot_json: str
    params_json: str
    requested_by: int | None
    queued_at: datetime
    row_limit: int | None = None


class JobRepository(Protocol):
    def add(self, job: NewJob) -> Job: ...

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

    def last_runs(self) -> dict[int, Job]:
        """The newest Export or Scheduled Run of each Definition, by Definition id."""
        ...

    def update(self, job_id: int, **fields) -> None:
        """Set columns of the jobs table; datetimes and dicts are converted."""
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
