"""Schedules when things go wrong: overlapping runs, downtime, failures, a full disk, deleted Definitions."""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from conftest import act_as, add_ldap_account, make_settings
from export_service.domain.accounts import Role
from export_service.domain.jobs import JobKind, JobStatus, OutputKind
from export_service.ports.jobs import WorkerFailed, WorkerStarted
from test_ramp_service import draft

BANGKOK = ZoneInfo("Asia/Bangkok")  # conftest's clock starts at 16:00 here, on 17 December 2026


@pytest.fixture
def settings(var_dir):
    return make_settings(var_dir, schedule_timezone="Asia/Bangkok")


@pytest.fixture
def admin(client, container, clock):
    return add_ldap_account(container, clock, Role.ADMIN, username="ana", display_name="Ana")


@pytest.fixture
def definition(container, admin):
    return container.definitions.create(admin, draft())


@pytest.fixture
def schedules(container):
    return container.schedules


def nightly(schedules, admin, definition):
    return schedules.save(admin, definition.id, True, "0 2 * * *", {"period": "{prev_month:%Y-%m}"})


def at_two_tomorrow(clock):
    clock.advance(timedelta(hours=10, seconds=10))  # 02:00:10 on 18 December, Bangkok time


def latest_job_ids(container, definition):
    return {output.job_id for output in container.latest_outputs.latest(definition.id).values()}


def scheduled_jobs(container, admin, definition):
    return [job for job in container.jobs.list(admin, definition_id=definition.id) if job.kind is JobKind.SCHEDULED]


# Overlap and downtime ------------------------------------------------------------------------------

@pytest.mark.parametrize("still", ["queued", "running"])
def test_a_schedule_due_while_its_previous_run_is_still_going_records_a_skipped_job(
        schedules, admin, definition, container, clock, job_runner, still):
    nightly(schedules, admin, definition)
    previous = schedules.run_now(admin, definition.id)
    if still == "running":
        job_runner.emit(WorkerStarted(previous.id, pid=1, running_jobs=1))
    at_two_tomorrow(clock)

    [skipped] = schedules.poll()

    assert (skipped.status, skipped.error_message) == (JobStatus.SKIPPED, "previous run still in progress")
    assert skipped.finished_at == clock.now()
    assert [request.job_id for request in job_runner.pending] == ([previous.id] if still == "queued" else [])
    schedule = schedules.get(definition.id)
    assert schedule.next_run_at == datetime(2026, 12, 19, 2, 0, tzinfo=BANGKOK)
    assert schedule.last_job_id == previous.id, "the run still going is still the one to wait for"
    assert container.jobs.last_runs()[definition.id].id == previous.id, "the list's Last run isn't the skip"


def test_once_the_previous_run_ends_the_next_due_time_runs_again(schedules, admin, definition, clock, job_runner):
    nightly(schedules, admin, definition)
    schedules.run_now(admin, definition.id)
    job_runner.run_all()
    at_two_tomorrow(clock)

    [job] = schedules.poll()

    assert (job.status, job.is_catch_up) == (JobStatus.QUEUED, False)


def test_after_downtime_exactly_one_catch_up_run_starts_then_the_schedule_carries_on(
        schedules, admin, definition, container, clock, job_runner):
    nightly(schedules, admin, definition)
    clock.advance(timedelta(days=3, hours=1))  # down through the 02:00 runs of 18, 19 and 20 December
    schedules.recover_after_restart()

    [catch_up] = schedules.poll() + schedules.poll()

    assert catch_up.is_catch_up
    assert schedules.get(definition.id).next_run_at == datetime(2026, 12, 21, 2, 0, tzinfo=BANGKOK)
    job_runner.run_all()
    clock.advance(timedelta(days=1))  # 03:00 on 21 December: the next run is on time
    [on_time] = schedules.poll()
    assert not on_time.is_catch_up


def test_the_job_page_says_which_runs_were_catch_ups_or_skipped(schedules, admin, definition, container, clock,
                                                                client, job_runner):
    nightly(schedules, admin, definition)
    clock.advance(timedelta(days=2))
    schedules.recover_after_restart()
    [catch_up] = schedules.poll()
    clock.advance(timedelta(days=1))
    [skipped] = schedules.poll()
    act_as(client, container, admin)

    assert "catch-up run" in client.get(f"/jobs/{catch_up.id}").text
    page = client.get(f"/jobs/{skipped.id}").text
    assert "Skipped" in page and "previous run still in progress" in page


# Failures ------------------------------------------------------------------------------------------

def test_not_enough_disk_space_fails_the_run_and_keeps_the_latest_output(schedules, admin, definition, container,
                                                                        job_runner):
    nightly(schedules, admin, definition)
    first = schedules.run_now(admin, definition.id)
    job_runner.run_all()
    second = schedules.run_now(admin, definition.id)
    job_runner.disk.free = 1_000  # bytes: far less than the workbook

    job_runner.run_all()

    failed = container.jobs.get(admin, second.id)
    assert failed.status is JobStatus.FAILED_DISK
    assert "not enough disk space" in failed.error_message
    assert latest_job_ids(container, definition) == {first.id}
    folder = container.latest_outputs.folder_for(definition.id)
    assert sorted(path.name for path in folder.iterdir()) == [f"job-{first.id}.json", f"job-{first.id}.xlsx"]


def test_the_definitions_list_and_dashboard_say_when_the_last_scheduled_run_failed(
        schedules, admin, definition, container, client, job_runner):
    nightly(schedules, admin, definition)
    act_as(client, container, admin)
    job = schedules.run_now(admin, definition.id)
    job_runner.emit(WorkerStarted(job.id, pid=1, running_jobs=1))
    job_runner.emit(WorkerFailed(job.id, JobStatus.FAILED_OOM, "MemoryError", "Out of memory."))

    for page in (client.get("/definitions").text, client.get("/").text):
        assert '<span class="error">last scheduled run failed</span>' in page
        assert f'href="/jobs/{job.id}"' in page

    schedules.run_now(admin, definition.id)
    job_runner.run_all()
    assert "last scheduled run failed" not in client.get("/definitions").text
    assert "last scheduled run failed" not in client.get("/").text


# Cleanup -------------------------------------------------------------------------------------------

def test_deleting_a_definition_turns_its_schedule_off_and_deletes_its_files(schedules, admin, definition, container,
                                                                           job_runner):
    nightly(schedules, admin, definition)
    job = schedules.run_now(admin, definition.id)
    job_runner.run_all()
    folder = container.latest_outputs.folder_for(definition.id)

    container.definitions.delete(admin, definition.id)

    schedule = schedules.get(definition.id)
    assert (schedule.enabled, schedule.next_run_at) == (False, None)
    assert container.latest_outputs.latest(definition.id) == {}
    assert not folder.exists() or not list(folder.iterdir())
    assert container.jobs.get(admin, job.id) is not None, "the Job Log is kept"


def test_a_run_that_ends_after_its_definition_was_deleted_leaves_nothing_behind(schedules, admin, definition,
                                                                               container, job_runner):
    nightly(schedules, admin, definition)
    schedules.run_now(admin, definition.id)
    container.definitions.delete(admin, definition.id)

    job_runner.run_all()

    assert container.latest_outputs.latest(definition.id) == {}
    folder = container.latest_outputs.folder_for(definition.id)
    assert not folder.exists() or not list(folder.iterdir())


def test_startup_deletes_output_files_nothing_points_to_and_nothing_else(schedules, admin, definition, container,
                                                                        job_runner):
    nightly(schedules, admin, definition)
    job = schedules.run_now(admin, definition.id)
    job_runner.run_all()
    root = container.paths.outputs_dir
    folder = container.latest_outputs.folder_for(definition.id)
    leftovers = [folder / "job-98.xlsx", folder / "job-99.json.partial", root / "77" / "job-5.xlsx"]
    strangers = [root / "notes.txt", folder / "readme.txt"]
    for path in leftovers + strangers:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")

    container.latest_outputs.recover_after_restart()

    assert [path for path in leftovers if path.exists()] == []
    assert all(path.exists() for path in strangers), "files this service didn't write are left alone"
    assert not (root / "77").exists(), "an emptied folder goes too"
    assert latest_job_ids(container, definition) == {job.id}
    assert all(container.latest_outputs.path_of(output).is_file()
               for output in container.latest_outputs.latest(definition.id).values())
    assert OutputKind.XLSX in container.latest_outputs.latest(definition.id)
