"""The Ramp Test's rules: which step runs next, and what the test concludes (spec §7.3)."""

from dataclasses import replace
from datetime import UTC, datetime

import pytest

from export_service.domain.jobs import DefinitionSnapshot, Job, JobKind, JobStage, JobStatus
from export_service.domain.ramp import (
    DEFAULT_STEPS,
    Finish,
    RampStatus,
    RunStep,
    Wait,
    next_move,
    parse_row_counts,
    settle,
)

GB = 1024**3
SNAPSHOT = DefinitionSnapshot(
    definition_id=1, name="GL", connection_name="DWH", sql_text="select * from gl", output_xlsx=True,
    output_json=False, template_filename="gl.xlsx", template_sha256="abc", target_sheet="Data", start_cell="B5",
    write_headers=False, rows_per_sheet=1_000_000,
)
STEPS = [100_000, 250_000, 500_000]


def step(step_no, status, rows=None, job_id=None, **fields):
    planned = STEPS[step_no - 1]
    return Job(
        id=job_id or step_no * 10, kind=JobKind.RAMP_STEP, definition_id=1, snapshot=SNAPSHOT, params={},
        requested_by=1, status=status, stage=JobStage.READY, queued_at=datetime(2026, 1, 1, tzinfo=UTC),
        row_limit=planned, ramp_step_no=step_no, memory_cap_bytes=24 * GB,
        rows=planned if rows is None and status is JobStatus.SUCCEEDED else rows, **fields,
    )


def passed(step_no):
    return step(step_no, JobStatus.SUCCEEDED)


def test_the_default_steps():
    assert DEFAULT_STEPS == [100_000, 250_000, 500_000, 1_000_000, 1_500_000, 2_000_000, 3_000_000, 5_000_000]


def test_row_counts_read_k_and_m_and_come_out_in_order():
    assert parse_row_counts("100k, 250K, 1M, 1.5m, 500000") == [100_000, 250_000, 500_000, 1_000_000, 1_500_000]
    assert parse_row_counts("2M 1M 1m") == [1_000_000, 2_000_000]


@pytest.mark.parametrize("text", ["", "abc", "0", "-5k", "1.5"])
def test_row_counts_that_make_no_sense_are_refused(text):
    with pytest.raises(ValueError):
        parse_row_counts(text)


def test_the_first_step_runs_first_and_each_pass_leads_to_the_next():
    assert next_move(STEPS, []) == RunStep(step_no=1, rows=100_000)
    assert next_move(STEPS, [passed(1)]) == RunStep(step_no=2, rows=250_000)


def test_nothing_new_starts_while_a_step_is_unfinished():
    assert next_move(STEPS, [passed(1), step(2, JobStatus.RUNNING)]) == Wait()


def test_a_ceiling_failure_ends_the_test_with_the_last_pass_as_the_headline():
    move = next_move(STEPS, [passed(1), passed(2), step(3, JobStatus.FAILED_OOM)])

    assert move == Finish(
        RampStatus.CEILING_FOUND, last_pass_rows=250_000, first_fail_rows=500_000,
        outcome_text="Can export up to 250,000 rows. Fails by 500,000 (out of memory at 24.0 GB).",
    )


@pytest.mark.parametrize(("status", "fields", "reason"), [
    (JobStatus.FAILED_KILLED, {"peak_rss_bytes": 20 * GB}, "the worker was killed at 20.0 GB"),
    (JobStatus.FAILED_ORACLE_LIMIT,
     {"error_message": "Oracle cut the session after 12.5 min of fetching (ORA-02396: exceeded maximum idle time)."},
     "Oracle cut the session after 12.5 min of fetching"),
])
def test_each_ceiling_failure_says_what_ran_out(status, fields, reason):
    move = next_move(STEPS, [passed(1), step(2, status, **fields)])

    assert move.status is RampStatus.CEILING_FOUND
    assert move.outcome_text == f"Can export up to 100,000 rows. Fails by 250,000 ({reason})."


def test_failing_at_the_first_step_claims_no_rows():
    move = next_move(STEPS, [step(1, JobStatus.FAILED_OOM)])

    assert (move.last_pass_rows, move.first_fail_rows) == (None, 100_000)
    assert move.outcome_text == "Fails by 100,000 rows (out of memory at 24.0 GB). No step passed."


def test_fewer_rows_than_asked_means_the_table_ran_out():
    move = next_move(STEPS, [passed(1), step(2, JobStatus.SUCCEEDED, rows=180_000)])

    assert move == Finish(RampStatus.TABLE_EXHAUSTED, last_pass_rows=180_000, first_fail_rows=None,
                          outcome_text="Table exhausted at 180,000 rows; ceiling not reached.")


def test_any_other_failure_is_retried_once_then_the_test_is_inconclusive():
    first_try = step(2, JobStatus.FAILED_ERROR, job_id=20, error_message="ORA-12541: TNS:no listener")
    assert next_move(STEPS, [passed(1), first_try]) == RunStep(step_no=2, rows=250_000, retry_of_job_id=20)

    retry = step(2, JobStatus.FAILED_TIMEOUT, job_id=21, error_message="Ran longer than the 14,400-second limit.",
                 retry_of_job_id=20)
    move = next_move(STEPS, [passed(1), first_try, retry])
    assert move == Finish(
        RampStatus.INCONCLUSIVE, last_pass_rows=100_000, first_fail_rows=None,
        outcome_text="Inconclusive: step 2 (250,000 rows) failed twice, last with: Ran longer than the "
                     "14,400-second limit. No ceiling is claimed.",
    )


def test_a_retry_that_passes_carries_on():
    first_try = step(2, JobStatus.FAILED_ERROR, job_id=20)
    retry = replace(passed(2), id=21, retry_of_job_id=20)

    assert next_move(STEPS, [passed(1), first_try, retry]) == RunStep(step_no=3, rows=500_000)


def test_a_cancelled_step_cancels_the_test():
    move = next_move(STEPS, [passed(1), step(2, JobStatus.CANCELLED, error_message="Cancelled by Ana.")])

    assert (move.status, move.last_pass_rows) == (RampStatus.CANCELLED, 100_000)
    assert move.outcome_text == "Cancelled by Ana."


def test_every_step_passing_means_no_ceiling_within_the_steps():
    move = next_move(STEPS, [passed(1), passed(2), passed(3)])

    assert move == Finish(RampStatus.NO_CEILING, last_pass_rows=500_000, first_fail_rows=None,
                          outcome_text="Can export at least 500,000 rows. Every step passed; ceiling not reached.")


# Narrowing down ------------------------------------------------------------------------------------

WIDE = [1_000_000, 1_500_000]


def play(steps, ceiling, narrow_down=True, resolution=50_000, fail=None):
    """Run a Ramp Test against a server that exports up to `ceiling` rows and runs out of memory above it.

    fail(step_no, attempt) may return a status to fail that try with instead. Returns (Finish, jobs).
    """
    jobs = []
    for _ in range(50):
        move = next_move(steps, jobs, narrow_down, resolution)
        if isinstance(move, Finish):
            return move, jobs
        assert isinstance(move, RunStep), move
        tries = sum(1 for job in jobs if job.ramp_step_no == move.step_no)
        status = (fail(move.step_no, tries + 1) if fail else None) or (
            JobStatus.SUCCEEDED if move.rows <= ceiling else JobStatus.FAILED_OOM)
        jobs.append(attempt(move, status, job_id=len(jobs) + 1))
    raise AssertionError("the Ramp Test never ended")


def attempt(move, status, job_id, rows=None, **fields):
    return Job(
        id=job_id, kind=JobKind.RAMP_STEP, definition_id=1, snapshot=SNAPSHOT, params={}, requested_by=1,
        status=status, stage=JobStage.READY, queued_at=datetime(2026, 1, 1, tzinfo=UTC), row_limit=move.rows,
        ramp_step_no=move.step_no, memory_cap_bytes=24 * GB, retry_of_job_id=move.retry_of_job_id,
        rows=(move.rows if rows is None else rows) if status is JobStatus.SUCCEEDED else None,
        error_message=fields.pop("error_message", "ORA-00942: table or view does not exist"), **fields,
    )


def test_narrowing_halves_the_range_until_it_is_under_the_resolution():
    finish, jobs = play(WIDE, ceiling=1_170_000)

    assert [job.row_limit for job in jobs] == [1_000_000, 1_500_000, 1_250_000, 1_125_000, 1_187_500, 1_156_250]
    assert [job.ramp_step_no for job in jobs] == [1, 2, 3, 4, 5, 6]
    assert finish == Finish(RampStatus.CEILING_FOUND, 1_156_250, 1_187_500,
                            "Can export up to 1,156,250 rows. Fails by 1,187,500 (out of memory at 24.0 GB).")


def test_without_narrowing_the_test_stops_at_the_first_ceiling_failure():
    finish, jobs = play(WIDE, ceiling=1_170_000, narrow_down=False)

    assert [job.row_limit for job in jobs] == [1_000_000, 1_500_000]
    assert (finish.last_pass_rows, finish.first_fail_rows) == (1_000_000, 1_500_000)


def test_a_range_already_under_the_resolution_needs_no_narrowing():
    finish, jobs = play([1_000_000, 1_040_000], ceiling=1_020_000)

    assert len(jobs) == 2
    assert (finish.last_pass_rows, finish.first_fail_rows) == (1_000_000, 1_040_000)


def test_narrowing_from_a_first_step_that_failed_starts_at_zero_rows():
    finish, jobs = play([100_000], ceiling=60_000)

    assert [job.row_limit for job in jobs] == [100_000, 50_000, 75_000]
    assert finish.outcome_text == "Can export up to 50,000 rows. Fails by 75,000 (out of memory at 24.0 GB)."


def test_a_narrowing_step_that_fails_otherwise_is_retried_once():
    def first_try_of_step_3_errors(step_no, attempt_no):
        return JobStatus.FAILED_ERROR if (step_no, attempt_no) == (3, 1) else None

    finish, jobs = play(WIDE, ceiling=1_170_000, fail=first_try_of_step_3_errors)

    assert [(job.ramp_step_no, job.row_limit, job.retry_of_job_id) for job in jobs[2:4]] == [
        (3, 1_250_000, None), (3, 1_250_000, 3)]
    assert (finish.last_pass_rows, finish.first_fail_rows) == (1_156_250, 1_187_500)


def test_narrowing_that_fails_twice_otherwise_stops_but_keeps_the_range_found():
    def step_4_always_errors(step_no, attempt_no):
        return JobStatus.FAILED_ERROR if step_no == 4 else None

    finish, jobs = play(WIDE, ceiling=1_170_000, fail=step_4_always_errors)

    assert finish.status is RampStatus.CEILING_FOUND
    assert (finish.last_pass_rows, finish.first_fail_rows) == (1_000_000, 1_250_000)
    assert finish.outcome_text == (
        "Can export up to 1,000,000 rows. Fails by 1,250,000 (out of memory at 24.0 GB). Narrowing incomplete: "
        "step 4 (1,125,000 rows) failed twice, last with: ORA-00942: table or view does not exist")


def test_cancelling_while_narrowing_keeps_the_range_found():
    jobs = [attempt(RunStep(1, 1_000_000), JobStatus.SUCCEEDED, 1),
            attempt(RunStep(2, 1_500_000), JobStatus.FAILED_OOM, 2),
            attempt(RunStep(3, 1_250_000), JobStatus.CANCELLED, 3, error_message="Cancelled by Ana.")]

    finish = next_move(WIDE, jobs, narrow_down=True)

    assert finish == Finish(RampStatus.CEILING_FOUND, 1_000_000, 1_500_000,
                            "Can export up to 1,000,000 rows. Fails by 1,500,000 (out of memory at 24.0 GB). "
                            "Narrowing incomplete: Cancelled by Ana.")


def test_a_narrowing_step_still_running_is_waited_for():
    jobs = [attempt(RunStep(1, 1_000_000), JobStatus.SUCCEEDED, 1),
            attempt(RunStep(2, 1_500_000), JobStatus.FAILED_OOM, 2),
            attempt(RunStep(3, 1_250_000), JobStatus.RUNNING, 3)]

    assert next_move(WIDE, jobs, narrow_down=True) == Wait()


def test_narrowing_only_follows_a_ceiling_failure():
    finish, _ = play([100_000, 200_000], ceiling=10**9)
    assert finish.status is RampStatus.NO_CEILING


def test_stopping_mid_narrowing_keeps_the_range_and_stopping_before_a_ceiling_claims_nothing():
    narrowing = [attempt(RunStep(1, 1_000_000), JobStatus.SUCCEEDED, 1),
                 attempt(RunStep(2, 1_500_000), JobStatus.FAILED_OOM, 2),
                 attempt(RunStep(3, 1_250_000), JobStatus.FAILED_RESTART, 3)]

    assert settle(WIDE, narrowing, "the service restarted", narrow_down=True) == Finish(
        RampStatus.CEILING_FOUND, 1_000_000, 1_500_000,
        "Can export up to 1,000,000 rows. Fails by 1,500,000 (out of memory at 24.0 GB). "
        "Narrowing incomplete: the service restarted.")
    assert settle(WIDE, narrowing[:1], "the service restarted", narrow_down=True) is None


def test_the_headline_says_what_ran_out_at_the_narrowed_failure():
    oracle_cut = ("Oracle cut the session after 12.0 min of fetching "
                  "(ORA-02396: exceeded maximum idle time, please connect again).")
    jobs = [attempt(RunStep(1, 1_000_000), JobStatus.SUCCEEDED, 1),
            attempt(RunStep(2, 1_500_000), JobStatus.FAILED_OOM, 2),
            attempt(RunStep(3, 1_250_000), JobStatus.FAILED_ORACLE_LIMIT, 3, error_message=oracle_cut),
            attempt(RunStep(4, 1_125_000), JobStatus.SUCCEEDED, 4),
            attempt(RunStep(5, 1_187_500), JobStatus.SUCCEEDED, 5),
            attempt(RunStep(6, 1_218_750), JobStatus.SUCCEEDED, 6)]

    assert next_move(WIDE, jobs, narrow_down=True) == Finish(
        RampStatus.CEILING_FOUND, 1_218_750, 1_250_000,
        "Can export up to 1,218,750 rows. Fails by 1,250,000 (Oracle cut the session after 12.0 min of fetching).")
