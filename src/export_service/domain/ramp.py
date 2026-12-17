"""Ramp Tests: run a Definition at growing row counts until something runs out (see GLOSSARY.md:
Ramp Test, Ramp Step, Ceiling, Ceiling Failure; spec §7.3).

next_move() holds the rules. Given the planned row counts and the step Jobs so far, it says what
happens next: run a step, wait for one, or finish with a conclusion.
"""

import re
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from export_service.domain.jobs import DefinitionSnapshot, Job, JobStatus
from export_service.domain.units import format_bytes

# Narrowing stops once the last pass and the first failure are fewer rows apart than this.
NARROW_RESOLUTION = 50_000

DEFAULT_STEPS = [100_000, 250_000, 500_000, 1_000_000, 1_500_000, 2_000_000, 3_000_000, 5_000_000]

# A resource ran out: these, and only these, mark the Ceiling.
CEILING_FAILURES = {JobStatus.FAILED_OOM, JobStatus.FAILED_KILLED, JobStatus.FAILED_ORACLE_LIMIT}

_COUNT = re.compile(r"^(\d+(?:\.\d+)?)([km]?)$", re.IGNORECASE)


class RampStatus(StrEnum):
    WAITING_FOR_IDLE = "waiting_for_idle"
    RUNNING = "running"
    CEILING_FOUND = "ceiling_found"
    TABLE_EXHAUSTED = "table_exhausted"
    NO_CEILING = "no_ceiling"
    INCONCLUSIVE = "inconclusive"
    CANCELLED = "cancelled"
    INTERRUPTED = "interrupted"

    @property
    def is_finished(self) -> bool:
        return self not in (RampStatus.WAITING_FOR_IDLE, RampStatus.RUNNING)


@dataclass(frozen=True)
class RampTest:
    id: int
    definition_id: int
    snapshot: DefinitionSnapshot  # its outputs are the ones being measured
    params: dict[str, str]
    steps: list[int]
    memory_cap_bytes: int
    narrow_down: bool
    fetch_method: str
    status: RampStatus
    created_by: int
    started_at: datetime
    is_demo: bool = False
    finished_at: datetime | None = None
    last_pass_rows: int | None = None
    first_fail_rows: int | None = None
    outcome_text: str | None = None
    created_by_name: str | None = None
    definition_deleted: bool = False


@dataclass(frozen=True)
class RunStep:
    step_no: int
    rows: int
    retry_of_job_id: int | None = None


@dataclass(frozen=True)
class Wait:
    """A step is still queued or running."""


@dataclass(frozen=True)
class Finish:
    status: RampStatus
    last_pass_rows: int | None
    first_fail_rows: int | None
    outcome_text: str = field(default="")


Move = RunStep | Wait | Finish


def parse_row_counts(text: str) -> list[int]:
    """"100k, 250k, 1.5M" → [100000, 250000, 1500000]: sorted, without repeats."""
    counts = set()
    for item in re.split(r"[\s,;]+", text.strip()):
        if not item:
            continue
        match = _COUNT.match(item)
        if not match:
            raise ValueError(f"{item!r} isn't a row count. Use numbers like 500000, 250k or 1.5M.")
        number, unit = float(match.group(1)), match.group(2).lower()
        count = number * {"": 1, "k": 1_000, "m": 1_000_000}[unit]
        if count < 1 or count != int(count):
            raise ValueError(f"{item!r} isn't a whole number of rows.")
        counts.add(int(count))
    if not counts:
        raise ValueError("Give at least one row count.")
    return sorted(counts)


def next_move(steps: list[int], jobs: list[Job], narrow_down: bool = False,
              resolution: int = NARROW_RESOLUTION) -> Move:
    """What the Ramp Test does next, given its planned row counts and its step Jobs (oldest first).

    With narrow_down, a Ceiling Failure is followed by narrowing steps (numbered after the planned
    ones), each halfway between the last pass and the first failure, until the gap is under resolution.
    """
    move = _planned_move(steps, jobs)
    if narrow_down and isinstance(move, Finish) and move.status is RampStatus.CEILING_FOUND:
        return _narrow(steps, jobs, move, resolution, stop=None)
    return move


def settle(steps: list[int], jobs: list[Job], why: str, narrow_down: bool = False,
           resolution: int = NARROW_RESOLUTION) -> Finish | None:
    """The Ramp Test has to stop now, for `why`: what it can still claim.

    A test that was narrowing keeps the range it found; one still on its planned steps claims nothing (None).
    """
    move = _planned_move(steps, jobs)
    if not isinstance(move, Finish):
        return None
    if narrow_down and move.status is RampStatus.CEILING_FOUND:
        return _narrow(steps, jobs, move, resolution, stop=f"{why}.")
    return move


def is_narrowing_step(steps: list[int], job: Job) -> bool:
    return (job.ramp_step_no or 0) > len(steps)


def _narrow(steps: list[int], jobs: list[Job], found: Finish, resolution: int, stop: str | None) -> Move:
    low, high = found.last_pass_rows or 0, found.first_fail_rows
    failed = _final_try(jobs, steps.index(high) + 1)  # what ran out, for the headline
    step_no = len(steps)
    while high - low >= resolution:
        step_no += 1
        rows = low + (high - low) // 2
        attempts = [job for job in jobs if job.ramp_step_no == step_no]
        latest = attempts[-1] if attempts else None
        if latest is None or not latest.status.is_finished:
            if stop:
                return _narrowed(low, high, failed, stop)
            return RunStep(step_no, rows) if latest is None else Wait()
        status = latest.status
        if status is JobStatus.SUCCEEDED and (latest.rows or 0) >= rows:
            low = rows
        elif status in CEILING_FAILURES:
            high, failed = rows, latest
        elif status is JobStatus.SUCCEEDED:
            return _narrowed(low, high, failed, f"step {step_no} ({rows:,} rows) returned only "
                                                f"{latest.rows or 0:,} rows.")
        elif status is JobStatus.CANCELLED:
            return _narrowed(low, high, failed, latest.error_message or "Cancelled.")
        elif len(attempts) < 2:
            if stop:
                return _narrowed(low, high, failed, stop)
            return RunStep(step_no, rows, retry_of_job_id=latest.id)
        else:
            return _narrowed(low, high, failed, stop or f"step {step_no} ({rows:,} rows) failed twice, last with: "
                                                        f"{latest.error_message or status.value}")
    return _narrowed(low, high, failed, None)


def _narrowed(low: int, high: int, failed: Job, incomplete: str | None) -> Finish:
    last_pass = low or None
    text = _ceiling_text(last_pass, high, failed)
    if incomplete:
        text += f" Narrowing incomplete: {incomplete}"
    return Finish(RampStatus.CEILING_FOUND, last_pass, high, text)


def _final_try(jobs: list[Job], step_no: int) -> Job:
    return [job for job in jobs if job.ramp_step_no == step_no][-1]


def _planned_move(steps: list[int], jobs: list[Job]) -> Move:
    last_pass = None
    for step_no, rows in enumerate(steps, start=1):
        attempts = [job for job in jobs if job.ramp_step_no == step_no]
        if not attempts:
            return RunStep(step_no, rows)
        latest = attempts[-1]
        status = latest.status
        if not status.is_finished:
            return Wait()
        if status is JobStatus.SUCCEEDED:
            if (latest.rows or 0) < rows:
                return Finish(RampStatus.TABLE_EXHAUSTED, latest.rows, None,
                              f"Table exhausted at {latest.rows or 0:,} rows; ceiling not reached.")
            last_pass = rows
            continue
        if status in CEILING_FAILURES:
            return Finish(RampStatus.CEILING_FOUND, last_pass, rows, _ceiling_text(last_pass, rows, latest))
        if status is JobStatus.CANCELLED:
            return Finish(RampStatus.CANCELLED, last_pass, None, latest.error_message or "Cancelled.")
        if len(attempts) < 2:
            return RunStep(step_no, rows, retry_of_job_id=latest.id)
        return Finish(
            RampStatus.INCONCLUSIVE, last_pass, None,
            f"Inconclusive: step {step_no} ({rows:,} rows) failed twice, last with: "
            f"{latest.error_message or status.value} No ceiling is claimed.",
        )
    return Finish(RampStatus.NO_CEILING, last_pass, None,
                  f"Can export at least {last_pass:,} rows. Every step passed; ceiling not reached.")


def _ceiling_text(last_pass: int | None, first_fail: int, job: Job) -> str:
    reason = _what_ran_out(job)
    if last_pass is None:
        return f"Fails by {first_fail:,} rows ({reason}). No step passed."
    return f"Can export up to {last_pass:,} rows. Fails by {first_fail:,} ({reason})."


def _what_ran_out(job: Job) -> str:
    if job.status is JobStatus.FAILED_OOM:
        return f"out of memory at {format_bytes(job.memory_cap_bytes)}" if job.memory_cap_bytes else "out of memory"
    if job.status is JobStatus.FAILED_KILLED:
        return f"the worker was killed at {format_bytes(job.peak_rss_bytes)}" if job.peak_rss_bytes else (
            "the worker was killed")
    # The Worker's message reads "Oracle cut the session after X min of fetching (ORA-…)."
    return (job.error_message or "Oracle cut the session").split(" (")[0].rstrip(".")
