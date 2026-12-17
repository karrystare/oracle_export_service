"""Jobs through the job service: what a Run creates, what the Job Log records, who sees what."""

from datetime import timedelta

import pytest

from conftest import add_ldap_account, make_template
from export_service.domain.accounts import Role
from export_service.domain.definitions import DefinitionDraft, TemplateFile
from export_service.domain.jobs import JobKind, JobStage, JobStatus, OutputKind
from export_service.ports.jobs import OutputBuilt, RowsFetched, StageReached, WorkerFailed, WorkerFinished, WorkerStarted
from export_service.services.jobs import DefinitionNotRunnable

TEMPLATE = TemplateFile("sales.xlsx", make_template("Data"))


@pytest.fixture
def jobs(client, container):
    return container.jobs


@pytest.fixture
def admin(client, container, clock):
    return add_ldap_account(container, clock, Role.ADMIN, username="ana")


@pytest.fixture
def user(client, container, clock):
    return add_ldap_account(container, clock, Role.USER, username="jdoe")


@pytest.fixture
def definition(container, admin):
    return container.definitions.create(admin, draft())


def draft(**changes) -> DefinitionDraft:
    values = dict(
        name="Monthly sales",
        description="",
        connection_name="DWH",
        sql_text="select * from sales where period = :period and region = :region",
        output_xlsx=True,
        output_json=True,
        template=TEMPLATE,
        target_sheet="Data",
        start_cell="C5",
        write_headers=False,
        rows_per_sheet=1_000_000,
    )
    values.update(changes)
    return DefinitionDraft(**values)


def test_a_run_queues_a_job_with_a_snapshot_of_the_definition(jobs, user, definition, job_runner, clock):
    job = jobs.run_export(user, definition.id, {"period": "2026-01", "region": "North", "extra": "ignored"})

    assert (job.kind, job.status, job.stage) == (JobKind.EXPORT, JobStatus.QUEUED, JobStage.QUEUED)
    assert (job.definition_id, job.requested_by, job.queued_at) == (definition.id, user.id, clock.now())
    assert job.params == {"period": "2026-01", "region": "North"}
    assert job.snapshot.sql_text == definition.sql_text
    assert job.snapshot.template_sha256 == definition.template_sha256
    assert (job.snapshot.target_sheet, job.snapshot.start_cell) == ("Data", "C5")

    [request] = job_runner.pending
    assert (request.job_id, request.params, request.template) == (job.id, job.params, TEMPLATE.data)
    assert request.snapshot == job.snapshot


def test_a_parameter_left_out_is_bound_as_empty_text(jobs, user, definition):
    job = jobs.run_export(user, definition.id, {"period": "2026-01"})

    assert job.params == {"period": "2026-01", "region": ""}


def test_editing_the_definition_later_does_not_change_a_past_job(jobs, container, admin, user, definition):
    job = jobs.run_export(user, definition.id, {})

    container.definitions.update(admin, definition.id, draft(sql_text="select 1 from dual", template=None))

    assert jobs.get(user, job.id).snapshot.sql_text == definition.sql_text


def test_a_deleted_or_missing_definition_cannot_be_run(jobs, container, admin, user, definition):
    container.definitions.delete(admin, definition.id)

    with pytest.raises(DefinitionNotRunnable):
        jobs.run_export(user, definition.id, {})
    with pytest.raises(DefinitionNotRunnable):
        jobs.run_export(user, 999, {})


def test_the_job_log_follows_the_worker_through_to_ready(jobs, user, definition, job_runner, clock):
    job = jobs.run_export(user, definition.id, {})

    clock.advance(timedelta(seconds=2))
    job_runner.emit(WorkerStarted(job.id, pid=4242, running_jobs=3))
    started = jobs.get(user, job.id)
    assert (started.status, started.stage, started.started_at, started.worker_pid) == (
        JobStatus.RUNNING, JobStage.STARTING, clock.now(), 4242)

    job_runner.emit(StageReached(job.id, JobStage.FETCHING))
    job_runner.emit(RowsFetched(job.id, rows=1000, columns=12, fetch_ms=900, fetch_method="read_sql"))
    job_runner.emit(StageReached(job.id, JobStage.BUILDING_EXCEL, 400))
    building = jobs.get(user, job.id)
    assert (building.stage, building.rows_done, building.rows, building.columns) == (
        JobStage.BUILDING_EXCEL, 400, 1000, 12)

    job_runner.emit(OutputBuilt(job.id, OutputKind.XLSX, size=5, build_ms=1500, data=b"xlsx!", sheets=1,
                                cleaning_counts={"illegal_characters": 2}))
    job_runner.emit(StageReached(job.id, JobStage.BUILDING_JSON))
    job_runner.emit(OutputBuilt(job.id, OutputKind.JSON, size=4, build_ms=300, data=b"[{}]"))
    clock.advance(timedelta(seconds=5))
    job_runner.emit(WorkerFinished(job.id))

    done = jobs.get(user, job.id)
    assert (done.status, done.stage, done.finished_at) == (JobStatus.SUCCEEDED, JobStage.READY, clock.now())
    assert (done.fetch_ms, done.fetch_method, done.xlsx_ms, done.json_ms) == (900, "read_sql", 1500, 300)
    assert (done.xlsx_bytes, done.json_bytes, done.sheets) == (5, 4, 1)
    assert done.cleaning_counts == {"illegal_characters": 2}
    assert jobs.output(user, job.id, OutputKind.XLSX).data == b"xlsx!"
    assert jobs.output(user, job.id, OutputKind.JSON).data == b"[{}]"


def test_a_failed_job_records_why(jobs, user, definition, job_runner, clock):
    job = jobs.run_export(user, definition.id, {})
    job_runner.emit(WorkerStarted(job.id, pid=4242, running_jobs=1))

    job_runner.emit(WorkerFailed(job.id, JobStatus.FAILED_ERROR, "DatabaseError", "ORA-00942: table or view does not exist"))

    failed = jobs.get(user, job.id)
    assert (failed.status, failed.finished_at) == (JobStatus.FAILED_ERROR, clock.now())
    assert failed.stage == JobStage.STARTING, "the stage it failed in is kept"
    assert (failed.error_type, failed.error_message) == ("DatabaseError", "ORA-00942: table or view does not exist")


def test_a_real_run_end_to_end_in_the_test_thread(jobs, user, definition, job_runner):
    job = jobs.run_export(user, definition.id, {})

    job_runner.run_all()

    done = jobs.get(user, job.id)
    assert done.status == JobStatus.SUCCEEDED, done.error_message
    assert done.rows == job_runner.source.rows
    assert jobs.output(user, job.id, OutputKind.XLSX).data[:2] == b"PK"


def test_users_see_their_own_jobs_and_admins_see_everyones(jobs, container, clock, admin, user, definition):
    other = add_ldap_account(container, clock, Role.USER, username="jsmith")
    mine = jobs.run_export(user, definition.id, {})
    theirs = jobs.run_export(other, definition.id, {})

    assert [job.id for job in jobs.list(user)] == [mine.id]
    assert [job.id for job in jobs.list(admin)] == [theirs.id, mine.id]
    assert jobs.get(user, theirs.id) is None
    assert jobs.get(admin, theirs.id).id == theirs.id
    # A User can't widen the list by naming someone else.
    assert [job.id for job in jobs.list(user, requested_by=other.id)] == [mine.id]
    assert [job.id for job in jobs.list(admin, requested_by=other.id)] == [theirs.id]


def test_the_jobs_list_filters_by_definition_and_status(jobs, container, admin, user, definition, job_runner):
    second = container.definitions.create(admin, draft(name="Customers", output_xlsx=False, template=None))
    first_job = jobs.run_export(user, definition.id, {})
    second_job = jobs.run_export(user, second.id, {})
    job_runner.emit(WorkerFinished(first_job.id))

    assert [job.id for job in jobs.list(user, definition_id=second.id)] == [second_job.id]
    assert [job.id for job in jobs.list(user, status=JobStatus.SUCCEEDED)] == [first_job.id]
    assert [job.id for job in jobs.list(user, status=JobStatus.QUEUED)] == [second_job.id]


def test_only_the_runner_and_admins_can_download_and_only_until_it_expires(
    jobs, container, clock, admin, user, definition, job_runner
):
    other = add_ldap_account(container, clock, Role.USER, username="jsmith")
    job = jobs.run_export(user, definition.id, {})
    job_runner.emit(OutputBuilt(job.id, OutputKind.JSON, size=2, build_ms=1, data=b"[]"))
    job_runner.emit(WorkerFinished(job.id))

    assert jobs.output(user, job.id, OutputKind.JSON).data == b"[]"
    assert jobs.output(admin, job.id, OutputKind.JSON).data == b"[]"
    assert jobs.output(other, job.id, OutputKind.JSON) is None

    clock.advance(timedelta(minutes=container.settings.result_ttl_minutes))
    assert jobs.output(user, job.id, OutputKind.JSON) is None


def test_each_definition_shows_its_newest_run(jobs, container, admin, user, definition, job_runner):
    second = container.definitions.create(admin, draft(name="Customers", output_xlsx=False, template=None))
    jobs.run_export(user, definition.id, {})
    newest = jobs.run_export(admin, definition.id, {})

    last = jobs.last_runs()

    assert last[definition.id].id == newest.id
    assert second.id not in last


def test_a_job_whose_definition_was_deleted_stays_readable_and_says_so(jobs, container, admin, user, definition):
    job = jobs.run_export(user, definition.id, {})

    container.definitions.delete(admin, definition.id)

    kept = jobs.get(user, job.id)
    assert kept.definition_deleted
    assert kept.snapshot.name == "Monthly sales"
    assert jobs.list(user)[0].definition_deleted
