"""Jobs: one run of a Definition in a Worker (see GLOSSARY.md: Job, Export, Snapshot, Job Log)."""

from dataclasses import asdict, dataclass, field
from datetime import datetime
from enum import StrEnum


class JobKind(StrEnum):
    EXPORT = "export"
    RAMP_STEP = "ramp_step"
    SCHEDULED = "scheduled"


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    SKIPPED = "skipped"
    FAILED_DISK = "failed_disk"
    FAILED_OOM = "failed_oom"
    FAILED_KILLED = "failed_killed"
    FAILED_ORACLE_LIMIT = "failed_oracle_limit"
    FAILED_ERROR = "failed_error"
    FAILED_TIMEOUT = "failed_timeout"
    FAILED_RESTART = "failed_restart"
    FAILED_SHUTDOWN = "failed_shutdown"
    CANCELLED = "cancelled"

    @property
    def is_finished(self) -> bool:
        return self not in (JobStatus.QUEUED, JobStatus.RUNNING)

    @property
    def is_failure(self) -> bool:
        return self.value.startswith("failed_")


class JobStage(StrEnum):
    QUEUED = "queued"
    STARTING = "starting"
    FETCHING = "fetching"
    BUILDING_EXCEL = "building_excel"
    BUILDING_JSON = "building_json"
    READY = "ready"


class OutputKind(StrEnum):
    XLSX = "xlsx"
    JSON = "json"


@dataclass(frozen=True)
class DefinitionSnapshot:
    """What the Definition said when the Job was created. Later edits don't change a past Job."""

    definition_id: int
    name: str
    connection_name: str
    sql_text: str
    output_xlsx: bool
    output_json: bool
    template_filename: str | None
    template_sha256: str | None
    target_sheet: str | None
    start_cell: str
    write_headers: bool
    rows_per_sheet: int

    @property
    def uses_template(self) -> bool:
        """With a Template the Excel Output fills it; without one, pandas writes a Plain Workbook."""
        return self.template_filename is not None

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, values: dict) -> "DefinitionSnapshot":
        return cls(**{name: values[name] for name in cls.__dataclass_fields__})


@dataclass(frozen=True)
class ExportRequest:
    """Everything a Worker needs to run a Job, except connection details, which the runner adds."""

    job_id: int
    snapshot: DefinitionSnapshot
    params: dict[str, str]
    template: bytes | None
    row_limit: int | None = None
    # Ramp Steps measure the Outputs and throw them away instead of sending them back.
    keep_outputs: bool = True
    # The Worker is killed (and, on Windows, limited) at this much private memory.
    memory_cap_bytes: int | None = None
    # Ramp Steps: start only on an idle server, and start nothing else until done.
    exclusive: bool = False
    # Scheduled Runs: the Worker writes each Output into this folder (see output_file_name), not back.
    output_dir: str | None = None


@dataclass(frozen=True)
class Job:
    id: int
    kind: JobKind
    definition_id: int
    snapshot: DefinitionSnapshot
    params: dict[str, str]
    requested_by: int | None
    status: JobStatus
    stage: JobStage
    queued_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    error_type: str | None = None
    error_message: str | None = None
    rows: int | None = None
    columns: int | None = None
    sheets: int | None = None
    rows_done: int = 0
    fetch_ms: int | None = None
    xlsx_ms: int | None = None
    json_ms: int | None = None
    xlsx_bytes: int | None = None
    json_bytes: int | None = None
    worker_pid: int | None = None
    fetch_method: str | None = None
    peak_rss_bytes: int | None = None
    memory_cap_bytes: int | None = None
    rows_done_at_failure: int | None = None
    host_total_mem: int | None = None
    host_avail_mem_at_start: int | None = None
    concurrent_jobs_at_start: int | None = None
    row_limit: int | None = None
    ramp_test_id: int | None = None
    ramp_step_no: int | None = None
    retry_of_job_id: int | None = None
    schedule_id: int | None = None
    is_catch_up: bool = False
    # Scheduled Runs: the Admin who last edited the Schedule.
    schedule_edited_by: int | None = None
    # Live only, while the Job runs: the Worker's private memory at the last sample.
    memory_now_bytes: int | None = None
    requested_by_name: str | None = None
    definition_deleted: bool = False
    cleaning_counts: dict[str, int] = field(default_factory=dict)

    def visible_to(self, account) -> bool:
        return job_visible_to(account, self.kind, self.requested_by)


def job_visible_to(account, kind: JobKind, requested_by: int | None) -> bool:
    """Admins see every Job and Users their own. Scheduled Runs belong to everyone, like the Latest Outputs they make."""
    return account.is_admin or requested_by == account.id or kind is JobKind.SCHEDULED


def output_file_name(job_id: int, kind: OutputKind, partial: bool = False) -> str:
    """A Scheduled Run's Output file, in its Definition's folder under OUTPUT_DIR.

    The Worker writes the partial name; it becomes the final name only once every Output has succeeded.
    """
    return f"job-{job_id}.{kind.value}" + (".partial" if partial else "")


@dataclass(frozen=True)
class LatestOutput:
    """The newest Scheduled Run Output of one type for a Definition: a file under OUTPUT_DIR."""

    definition_id: int
    kind: OutputKind
    file_path: str  # relative to OUTPUT_DIR, with forward slashes
    size_bytes: int
    sha256: str
    job_id: int
    produced_at: datetime


@dataclass(frozen=True)
class JobEvent:
    """One point on a Job's progress and memory timeline, sampled about once a second."""

    job_id: int
    ts: datetime
    stage: JobStage | None
    rss_bytes: int | None
    rows_done: int | None
    message: str | None = None
