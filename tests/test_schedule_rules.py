"""A Schedule's rules: when it runs next, and what its Parameter values come to (spec §7.5)."""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from export_service.domain.schedules import CronError, check_cron, check_values, next_run_times, resolve_values

BANGKOK = ZoneInfo("Asia/Bangkok")  # UTC+7 all year
NEW_YORK = ZoneInfo("America/New_York")  # daylight saving starts 8 March 2026


def test_the_next_run_times_follow_the_cron_expression():
    after = datetime(2026, 12, 17, 1, 30, tzinfo=BANGKOK)

    assert next_run_times("0 2 * * *", after, BANGKOK, 3) == [
        datetime(2026, 12, 17, 2, 0, tzinfo=BANGKOK),
        datetime(2026, 12, 18, 2, 0, tzinfo=BANGKOK),
        datetime(2026, 12, 19, 2, 0, tzinfo=BANGKOK),
    ]


def test_a_run_time_is_always_after_the_time_given():
    assert next_run_times("0 2 * * *", datetime(2026, 12, 17, 2, 0, tzinfo=BANGKOK), BANGKOK) == [
        datetime(2026, 12, 18, 2, 0, tzinfo=BANGKOK)]


def test_the_expression_is_read_in_the_schedule_time_zone_whatever_zone_the_time_is_in():
    one_in_the_morning_in_bangkok = datetime(2026, 12, 16, 18, 0, tzinfo=UTC)

    [run] = next_run_times("0 2 * * *", one_in_the_morning_in_bangkok, BANGKOK)

    assert run == datetime(2026, 12, 16, 19, 0, tzinfo=UTC)
    assert run.tzinfo is not None


def test_daylight_saving_keeps_the_wall_clock_time():
    times = next_run_times("0 9 * * *", datetime(2026, 3, 7, 8, 0, tzinfo=NEW_YORK), NEW_YORK, 2)

    assert [time.astimezone(NEW_YORK).hour for time in times] == [9, 9]
    assert times[1].astimezone(UTC) - times[0].astimezone(UTC) == timedelta(hours=23), "the clocks went forward"


@pytest.mark.parametrize("expression", ["", "0 2 * *", "0 2 * * * 30", "61 * * * *", "every day", "0 2 * * mon-"])
def test_anything_but_a_five_field_cron_expression_is_refused(expression):
    with pytest.raises(CronError):
        check_cron(expression)


def test_names_lists_ranges_and_steps_are_understood():
    for expression in ("*/15 6-18 * * mon-fri", "0 2 1,15 * *", "30 23 28 2 *"):
        check_cron(expression)


def test_date_tokens_are_worked_out_from_the_run_time():
    at = datetime(2026, 1, 15, 2, 0, tzinfo=BANGKOK)
    values = {
        "day": "{today:%Y-%m-%d}",
        "before": "{yesterday:%d/%m/%Y}",
        "start": "{month_start:%Y-%m-%d}",
        "period": "{prev_month:%Y-%m}",
        "fixed": "GL",
        "mixed": "GL_{prev_month:%Y%m}",
        "plain": "{today}",
    }

    assert resolve_values(values, at, BANGKOK) == {
        "day": "2026-01-15",
        "before": "14/01/2026",
        "start": "2026-01-01",
        "period": "2025-12",
        "fixed": "GL",
        "mixed": "GL_202512",
        "plain": "2026-01-15",
    }


def test_date_tokens_use_the_schedule_time_zone():
    eight_in_the_evening_utc = datetime(2026, 1, 14, 20, 0, tzinfo=UTC)  # already the 15th in Bangkok

    assert resolve_values({"day": "{today:%Y-%m-%d}"}, eight_in_the_evening_utc, BANGKOK) == {"day": "2026-01-15"}


@pytest.mark.parametrize("value", ["{tomorrow:%Y}", "{today:%Y", "today}", "{}", "{today:}"])
def test_unknown_or_broken_tokens_are_refused(value):
    with pytest.raises(ValueError):
        check_values({"period": value})
