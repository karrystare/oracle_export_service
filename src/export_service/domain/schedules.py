"""Schedules: when a Definition runs next, and what its Parameter values come to (spec §7.5)."""

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, tzinfo

from croniter import croniter

from export_service.domain.jobs import JobStatus


class CronError(ValueError):
    """Not a standard 5-field cron expression."""


@dataclass(frozen=True)
class Schedule:
    id: int
    definition_id: int
    cron_expr: str
    enabled: bool
    # For each Parameter: fixed text, date tokens like {prev_month:%Y-%m}, or both.
    param_values: dict[str, str]
    next_run_at: datetime | None
    last_job_id: int | None
    updated_by: int | None
    updated_at: datetime
    updated_by_name: str | None = None
    definition_name: str | None = None
    last_job_status: JobStatus | None = None  # of the last run started; skipped occurrences don't count

    @property
    def last_run_failed(self) -> bool:
        return self.last_job_status is not None and self.last_job_status.is_failure


def check_cron(expression: str) -> str:
    """The expression, tidied, if it is a standard 5-field cron expression; CronError if not."""
    fields = expression.split()
    if len(fields) != 5:
        raise CronError(f"{expression!r} isn't a cron expression: it needs 5 fields "
                        "(minute hour day-of-month month day-of-week), like 0 2 * * *.")
    tidy = " ".join(fields)
    if not croniter.is_valid(tidy):
        raise CronError(f"{tidy!r} isn't a valid cron expression.")
    return tidy


def next_run_times(expression: str, after: datetime, zone: tzinfo, count: int = 1) -> list[datetime]:
    """The next `count` times the expression matches, strictly after `after`, read in `zone`."""
    times = croniter(check_cron(expression), after.astimezone(zone))
    return [times.get_next(datetime) for _ in range(count)]


# {name} or {name:strftime format}
_TOKEN = re.compile(r"\{(\w*)(?::([^{}]*))?\}")
_DEFAULT_FORMAT = "%Y-%m-%d"


def _dates(day: date) -> dict[str, date]:
    month_start = day.replace(day=1)
    return {
        "today": day,
        "yesterday": day - timedelta(days=1),
        "month_start": month_start,
        "prev_month": (month_start - timedelta(days=1)).replace(day=1),
    }


TOKEN_NAMES = tuple(_dates(date(2000, 1, 1)))


def check_values(values: dict[str, str]) -> None:
    """ValueError naming the first broken or unknown date token."""
    for name, value in values.items():
        for match in _TOKEN.finditer(value):
            token, fmt = match.group(1), match.group(2)
            if token not in TOKEN_NAMES:
                raise ValueError(f"{name}: {match.group(0)} isn't a date token. "
                                 f"Use {', '.join('{' + t + ':%Y-%m-%d}' for t in TOKEN_NAMES)}.")
            if fmt is not None and not fmt.strip():
                raise ValueError(f"{name}: {match.group(0)} needs a date format after the colon, like %Y-%m-%d.")
        if "{" in _TOKEN.sub("", value) or "}" in _TOKEN.sub("", value):
            raise ValueError(f"{name}: {value!r} has a brace that doesn't belong to a date token.")


def resolve_values(values: dict[str, str], at: datetime, zone: tzinfo) -> dict[str, str]:
    """Each value with its date tokens worked out for a run at `at`, as a date in `zone`."""
    check_values(values)
    dates = _dates(at.astimezone(zone).date())

    def worked_out(match: re.Match) -> str:
        return dates[match.group(1)].strftime(match.group(2) or _DEFAULT_FORMAT)

    return {name: _TOKEN.sub(worked_out, value) for name, value in values.items()}
