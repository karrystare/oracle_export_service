"""Where Schedules and Latest Outputs are kept, and the folder the Latest Output files live in."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Protocol

from export_service.domain.jobs import Job, LatestOutput
from export_service.domain.schedules import Schedule
from export_service.ports.jobs import NewJob


class ScheduleRepository(Protocol):
    def get(self, definition_id: int) -> Schedule | None: ...

    def list(self) -> list[Schedule]: ...

    def due(self, now: datetime) -> list[Schedule]:
        """Enabled Schedules whose next_run_at is at or before now, soonest first."""
        ...

    def save(self, definition_id: int, cron_expr: str, enabled: bool, param_values: dict[str, str],
             next_run_at: datetime | None, by: int, at: datetime) -> Schedule:
        """Create the Definition's Schedule, or replace its settings."""
        ...

    def claim(self, schedule_id: int, due_at: datetime, next_run_at: datetime, job: NewJob) -> Job | None:
        """In one transaction: add the Job and move next_run_at on, but only if it is still due_at.

        None if another pass already claimed this due time: each due time starts exactly one run.
        A queued Job becomes the Schedule's last_job_id; a skipped one doesn't.
        """
        ...

    def switch_off(self, definition_id: int) -> None:
        """The Definition's Schedule, if it has one, stops running: off, with no next run."""
        ...

    def record_run(self, schedule_id: int, job: NewJob) -> Job:
        """Add a Job for "Run schedule now"; the Schedule's timing is unchanged."""
        ...


class LatestOutputRepository(Protocol):
    def for_definition(self, definition_id: int) -> list[LatestOutput]: ...

    def list(self) -> list[LatestOutput]: ...

    def replace(self, definition_id: int, outputs: list[LatestOutput]) -> list[LatestOutput]:
        """Point the Definition's references at these, in one transaction; return the ones they replace."""
        ...


class OutputFiles(Protocol):
    """The OUTPUT_DIR folder. Paths given and returned are relative to it, with forward slashes."""

    def folder_for(self, definition_id: int) -> Path:
        """The absolute folder a Definition's Scheduled Runs write into."""
        ...

    def finish(self, partial: str, final: str) -> tuple[int, str]:
        """Rename a partial file to its final name; return its size and SHA-256."""
        ...

    def delete(self, relative: str) -> None:
        """Remove the file if it is there."""
        ...

    def path(self, relative: str) -> Path: ...

    def owned_files(self) -> list[str]:
        """Every file in OUTPUT_DIR named the way Scheduled Runs name theirs; nothing else."""
        ...

    def remove_empty_folders(self) -> None:
        """Remove Definition folders with nothing left in them."""
        ...
