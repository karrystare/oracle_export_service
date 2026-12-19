"""Schedules: an Admin sets one up, the poller starts Scheduled Runs, and each success becomes the Latest Output."""

import hashlib
import json
from datetime import datetime, timedelta
from io import BytesIO
from zoneinfo import ZoneInfo

import openpyxl
import pytest

from conftest import GB, add_ldap_account, make_settings
from export_service.domain.accounts import Role
from export_service.domain.audit import AuditAction
from export_service.adapters.sqlite.schedules import SqliteScheduleRepository
from export_service.domain.jobs import JobKind, JobStatus, OutputKind
from export_service.ports.jobs import NewJob, WorkerFailed, WorkerStarted
from export_service.services.jobs import snapshot_of
from export_service.services.schedules import ScheduleRefused
from test_ramp_service import draft

BANGKOK = ZoneInfo("Asia/Bangkok")  # conftest's clock starts at 16:00 here, on 17 December 2026


@pytest.fixture
def settings(var_dir):
    return make_settings(var_dir, schedule_timezone="Asia/Bangkok")


@pytest.fixture
def admin(client, container, clock):
    return add_ldap_account(container, clock, Role.ADMIN, username="ana", display_name="Ana")


@pytest.fixture
def user(client, container, clock):
    return add_ldap_account(container, clock, Role.USER, username="jdoe")


@pytest.fixture
def definition(container, admin):
    return container.definitions.create(admin, draft())


@pytest.fixture
def schedules(container):
    return container.schedules


def nightly(schedules, actor, definition, **changes):
    values = dict(enabled=True, cron_expr="0 2 * * *", param_values={"period": "{prev_month:%Y-%m}"})
    values.update(changes)
    return schedules.save(actor, definition.id, **values)


def at_two_tomorrow(clock):
    clock.advance(timedelta(hours=10, seconds=10))  # 02:00:10 on 18 December, Bangkok time


# Setting one up ------------------------------------------------------------------------------------

def test_an_admin_schedules_a_definition_and_its_next_run_is_worked_out(schedules, admin, definition, container):
    schedule = nightly(schedules, admin, definition)

    assert schedule.next_run_at == datetime(2026, 12, 18, 2, 0, tzinfo=BANGKOK)
    assert (schedule.cron_expr, schedule.enabled, schedule.param_values, schedule.updated_by) == (
        "0 2 * * *", True, {"period": "{prev_month:%Y-%m}"}, admin.id)
    assert schedules.get(definition.id).id == schedule.id
    [entry] = [e for e in container.audit.recent() if e.action == AuditAction.SCHEDULE_CHANGED]
    assert (entry.actor_account_id, entry.target_id, entry.details["cron_expr"]) == (admin.id, definition.id,
                                                                                      "0 2 * * *")


def test_a_definition_has_one_schedule_and_saving_again_changes_it(schedules, admin, definition):
    first = nightly(schedules, admin, definition)

    again = nightly(schedules, admin, definition, cron_expr="30 6 * * mon", enabled=False)

    assert again.id == first.id
    assert (again.cron_expr, again.enabled, again.next_run_at) == ("30 6 * * mon", False, None)


def test_schedules_that_make_no_sense_are_refused(schedules, admin, user, definition):
    with pytest.raises(ScheduleRefused, match="Only Admins"):
        nightly(schedules, user, definition)
    with pytest.raises(ScheduleRefused, match="5 fields"):
        nightly(schedules, admin, definition, cron_expr="0 2 * *")
    with pytest.raises(ScheduleRefused, match="isn't a date token"):
        nightly(schedules, admin, definition, param_values={"period": "{tomorrow}"})
    with pytest.raises(ScheduleRefused, match="period"):
        nightly(schedules, admin, definition, param_values={"period": " "})
    assert schedules.get(definition.id) is None


def test_the_preview_shows_the_next_three_runs_and_the_values_the_next_one_will_use(schedules, definition):
    preview = schedules.preview(definition.id, "0 2 1 * *", {"period": "{prev_month:%Y-%m}"})

    assert preview.times == [datetime(2027, 1, 1, 2, 0, tzinfo=BANGKOK), datetime(2027, 2, 1, 2, 0, tzinfo=BANGKOK),
                             datetime(2027, 3, 1, 2, 0, tzinfo=BANGKOK)]
    assert preview.values == {"period": "2026-12"}


# The poller ----------------------------------------------------------------------------------------

def test_a_due_schedule_starts_one_scheduled_run_and_moves_to_its_next_time(schedules, admin, definition, clock,
                                                                            job_runner, container):
    schedule = nightly(schedules, admin, definition)
    at_two_tomorrow(clock)

    [job] = schedules.poll()

    [request] = job_runner.pending
    assert (request.job_id, request.params, request.keep_outputs) == (job.id, {"period": "2026-11"}, False)
    assert request.memory_cap_bytes == 12 * GB, "the same Memory Cap as any Job"
    assert request.output_dir == str(container.paths.outputs_dir / str(definition.id))
    assert (job.kind, job.requested_by, job.schedule_id, job.schedule_edited_by) == (
        JobKind.SCHEDULED, None, schedule.id, admin.id)
    moved = schedules.get(definition.id)
    assert (moved.next_run_at, moved.last_job_id) == (datetime(2026, 12, 19, 2, 0, tzinfo=BANGKOK), job.id)


def test_nothing_runs_before_it_is_due_or_while_switched_off(schedules, admin, definition, clock, job_runner):
    nightly(schedules, admin, definition)
    clock.advance(timedelta(hours=9, minutes=59))
    assert schedules.poll() == []

    nightly(schedules, admin, definition, enabled=False)
    clock.advance(timedelta(days=2))
    assert schedules.poll() == []
    assert job_runner.pending == []


def test_after_downtime_one_run_starts_and_the_next_one_is_after_now(schedules, admin, definition, clock,
                                                                    job_runner):
    nightly(schedules, admin, definition)
    clock.advance(timedelta(days=3, hours=1))  # the service was off for the 02:00 runs of 18, 19 and 20 December

    started = schedules.poll() + schedules.poll()

    assert len(started) == 1
    assert schedules.get(definition.id).next_run_at == datetime(2026, 12, 21, 2, 0, tzinfo=BANGKOK)


def test_a_long_run_is_never_picked_up_twice(schedules, admin, definition, clock, job_runner):
    nightly(schedules, admin, definition)
    at_two_tomorrow(clock)
    [job] = schedules.poll()

    for _ in range(20):  # ten minutes of polls while the run is still going
        clock.advance(timedelta(seconds=30))
        assert schedules.poll() == []

    assert [request.job_id for request in job_runner.pending] == [job.id]


def test_run_schedule_now_starts_a_run_at_once_and_is_audited(schedules, admin, user, definition, container,
                                                               job_runner):
    schedule = nightly(schedules, admin, definition)

    job = schedules.run_now(admin, definition.id)

    assert job.kind is JobKind.SCHEDULED
    assert job_runner.pending[-1].job_id == job.id
    assert schedules.get(definition.id).next_run_at == schedule.next_run_at, "the timing doesn't change"
    [entry] = [e for e in container.audit.recent() if e.action == AuditAction.SCHEDULE_RUN_NOW]
    assert (entry.actor_account_id, entry.target_id, entry.details["job_id"]) == (admin.id, definition.id, job.id)
    with pytest.raises(ScheduleRefused, match="Only Admins"):
        schedules.run_now(user, definition.id)


def test_run_schedule_now_needs_a_schedule(schedules, admin, definition):
    with pytest.raises(ScheduleRefused, match="no Schedule"):
        schedules.run_now(admin, definition.id)


def test_every_approved_account_can_see_a_scheduled_run(schedules, admin, user, definition, container):
    nightly(schedules, admin, definition)

    job = schedules.run_now(admin, definition.id)

    assert container.jobs.get(user, job.id) is not None


# The Latest Output ---------------------------------------------------------------------------------

def test_a_successful_run_becomes_the_latest_output_and_replaces_the_one_before(schedules, admin, definition,
                                                                               container, job_runner):
    nightly(schedules, admin, definition)
    first = schedules.run_now(admin, definition.id)
    job_runner.run_all()

    latest = container.latest_outputs.latest(definition.id)
    assert set(latest) == {OutputKind.XLSX, OutputKind.JSON}
    xlsx = latest[OutputKind.XLSX]
    data = container.latest_outputs.path_of(xlsx).read_bytes()
    assert (xlsx.job_id, xlsx.size_bytes, xlsx.sha256) == (first.id, len(data), hashlib.sha256(data).hexdigest())
    assert data[:2] == b"PK", "a real workbook"

    second = schedules.run_now(admin, definition.id)
    job_runner.run_all()

    assert {output.job_id for output in container.latest_outputs.latest(definition.id).values()} == {second.id}
    folder = container.paths.outputs_dir / str(definition.id)
    assert sorted(path.name for path in folder.iterdir()) == [f"job-{second.id}.json", f"job-{second.id}.xlsx"], (
        "the old files are gone, and no temporary ones are left")


def test_a_definition_without_a_template_gets_a_plain_workbook_as_its_latest_output(schedules, admin, container,
                                                                                    job_runner):
    plain = container.definitions.create(admin, draft(name="GL plain", use_template=False, template=None,
                                                      output_json=False))
    nightly(schedules, admin, plain)
    schedules.run_now(admin, plain.id)
    job_runner.run_all()

    xlsx = container.latest_outputs.latest(plain.id)[OutputKind.XLSX]
    workbook = openpyxl.load_workbook(BytesIO(container.latest_outputs.path_of(xlsx).read_bytes()))
    assert workbook.sheetnames == ["Data"] and workbook["Data"]["A2"].value is not None


def test_a_failed_run_keeps_the_latest_output_and_leaves_no_partial_files(schedules, admin, definition, container,
                                                                          job_runner):
    nightly(schedules, admin, definition)
    first = schedules.run_now(admin, definition.id)
    job_runner.run_all()
    second = schedules.run_now(admin, definition.id)
    folder = container.latest_outputs.folder_for(definition.id)
    for name in (f"job-{second.id}.xlsx.partial", f"job-{second.id}.json.partial"):
        (folder / name).write_bytes(b"written before the run failed")  # as a Worker may leave them

    job_runner.emit(WorkerStarted(second.id, pid=1, running_jobs=1))
    job_runner.emit(WorkerFailed(second.id, JobStatus.FAILED_OOM, "MemoryError", "Out of memory."))

    assert {output.job_id for output in container.latest_outputs.latest(definition.id).values()} == {first.id}
    assert sorted(path.name for path in folder.iterdir()) == [f"job-{first.id}.json", f"job-{first.id}.xlsx"]


def test_a_run_whose_files_cannot_be_swapped_in_fails_and_keeps_the_latest_output(schedules, admin, definition,
                                                                                  container, job_runner):
    nightly(schedules, admin, definition)
    first = schedules.run_now(admin, definition.id)
    job_runner.run_all()
    second = schedules.run_now(admin, definition.id)
    folder = container.latest_outputs.folder_for(definition.id)
    (folder / f"job-{second.id}.json").mkdir()  # something in the way of the finished file

    job_runner.run_all()

    failed = container.jobs.get(admin, second.id)
    assert failed.status is JobStatus.FAILED_ERROR
    assert "Latest Output" in failed.error_message
    assert {output.job_id for output in container.latest_outputs.latest(definition.id).values()} == {first.id}
    assert not list(folder.glob("*.partial"))
    assert (folder / f"job-{first.id}.xlsx").is_file()


def test_a_due_time_is_claimed_only_once(schedules, admin, definition, container):
    schedule = nightly(schedules, admin, definition)
    store = SqliteScheduleRepository(container.database)
    run = NewJob(kind=JobKind.SCHEDULED, definition_id=definition.id,
                 snapshot_json=json.dumps(snapshot_of(definition).to_dict()), params_json="{}",
                 requested_by=None, queued_at=schedule.updated_at, memory_cap_bytes=None, schedule_id=schedule.id)
    later = schedule.next_run_at + timedelta(days=1)

    first = store.claim(schedule.id, schedule.next_run_at, later, run)
    second = store.claim(schedule.id, schedule.next_run_at, later, run)  # a pass that read the old due time

    assert first is not None and second is None
    assert store.get(definition.id).last_job_id == first.id


def test_an_old_file_still_being_downloaded_does_not_stop_the_new_one(schedules, admin, definition, container,
                                                                      job_runner):
    nightly(schedules, admin, definition)
    first = schedules.run_now(admin, definition.id)
    job_runner.run_all()
    old = container.latest_outputs.path_of(container.latest_outputs.latest(definition.id)[OutputKind.XLSX])
    second = schedules.run_now(admin, definition.id)

    with old.open("rb"):  # on Windows, an open file can't be deleted
        job_runner.run_all()

    assert container.jobs.get(admin, second.id).status is JobStatus.SUCCEEDED
    assert {output.job_id for output in container.latest_outputs.latest(definition.id).values()} == {second.id}
    assert first.id != second.id


def test_a_manual_export_of_a_scheduled_definition_leaves_the_latest_output_alone(schedules, admin, definition,
                                                                                 container, job_runner):
    nightly(schedules, admin, definition)
    scheduled = schedules.run_now(admin, definition.id)
    job_runner.run_all()

    manual = container.jobs.run_export(admin, definition.id, {"period": "2026-10"})
    job_runner.run_all()

    assert container.jobs.get(admin, manual.id).status is JobStatus.SUCCEEDED
    assert {output.job_id for output in container.latest_outputs.latest(definition.id).values()} == {scheduled.id}
