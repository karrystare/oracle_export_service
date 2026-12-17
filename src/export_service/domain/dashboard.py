"""What the dashboard shows (screen A, spec §8): figures read from the Job Log, Ramp Tests and http_metrics."""

from dataclasses import dataclass, field
from datetime import datetime

from export_service.domain.jobs import JobKind, JobStage, JobStatus, job_visible_to
from export_service.domain.ramp import RampStatus

# Ramp Tests whose outcome is a measurement: these, and only these, appear on the Ceilings tile.
MEASURED = (RampStatus.CEILING_FOUND, RampStatus.TABLE_EXHAUSTED, RampStatus.NO_CEILING)


@dataclass(frozen=True)
class RunningJob:
    job_id: int
    kind: JobKind
    definition_name: str
    requested_by: int | None
    requested_by_name: str | None
    stage: JobStage
    started_at: datetime | None
    rows_done: int | None  # at the last progress sample
    memory_now: int | None  # the Worker's private memory at the last progress sample
    ramp_step_no: int | None = None
    ramp_planned_steps: int | None = None

    @property
    def started_by(self) -> str:
        if self.kind is JobKind.SCHEDULED:
            return "Scheduler"
        if self.kind is JobKind.RAMP_STEP:
            if self.ramp_planned_steps and (self.ramp_step_no or 0) <= self.ramp_planned_steps:
                return f"Ramp step {self.ramp_step_no}/{self.ramp_planned_steps}"
            return f"Ramp step {self.ramp_step_no} (narrowing)"
        return self.requested_by_name or "—"

    def visible_to(self, account) -> bool:
        return job_visible_to(account, self.kind, self.requested_by)


@dataclass(frozen=True)
class DayCounts:
    """Exports and Scheduled Runs queued in one day. Ramp steps and skipped runs aren't counted."""

    jobs: int = 0
    failures: dict[JobStatus, int] = field(default_factory=dict)

    @property
    def failed(self) -> int:
        return sum(self.failures.values())

    def failures_by_kind(self) -> list[tuple[JobStatus, int]]:
        """Most common first; ties in the order the statuses are declared."""
        order = list(JobStatus)
        return sorted(self.failures.items(), key=lambda item: (-item[1], order.index(item[0])))


@dataclass(frozen=True)
class PeakBar:
    """One finished Job's Peak Memory."""

    job_id: int
    kind: JobKind
    requested_by: int | None
    definition_name: str
    finished_at: datetime
    peak_bytes: int
    status: JobStatus

    def visible_to(self, account) -> bool:
        return job_visible_to(account, self.kind, self.requested_by)


@dataclass(frozen=True)
class Ceiling:
    """A Definition's last measured Ceiling: its newest Ramp Test that measured one."""

    ramp_test_id: int
    definition_name: str
    status: RampStatus
    last_pass_rows: int | None
    first_fail_rows: int | None
    is_demo: bool = False
