"""Memory, cancelling, restarts and shutdown, through the job service."""

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from conftest import CHEAP_HASHER, GB, InlineJobRunner, add_ldap_account, make_template
from export_service.adapters.fakes.system_monitor import FakeSystemMonitor
from export_service.container import build_container
from export_service.domain.accounts import Role
from export_service.domain.audit import AuditAction
from export_service.domain.definitions import DefinitionDraft, TemplateFile
from export_service.domain.jobs import JobStage, JobStatus
from export_service.main import create_app
from export_service.ports.jobs import MemorySampled, StageReached, WorkerFailed, WorkerFinished, WorkerStarted
from export_service.services.jobs import JobChangeRefused, JobsStopping

MB = 1024 * 1024


@pytest.fixture
def jobs(client, container):
    return container.jobs


@pytest.fixture
def admin(client, container, clock):
    return add_ldap_account(container, clock, Role.ADMIN, username="ana", display_name="Ana")


@pytest.fixture
def user(client, container, clock):
    return add_ldap_account(container, clock, Role.USER, username="jdoe")


@pytest.fixture
def definition(container, admin):
    return container.definitions.create(
        admin,
        DefinitionDraft(
            name="Monthly sales", description="", connection_name="DWH", sql_text="select * from sales",
            output_xlsx=True, output_json=False, template=TemplateFile("sales.xlsx", make_template("Data")),
            target_sheet="Data", start_cell="A2", write_headers=False,
        ),
    )


def test_each_job_gets_the_default_memory_cap_of_server_ram_minus_the_reserve(jobs, user, definition, job_runner):
    # conftest: a server with 16 GB of RAM, and the default 4 GB reserve.
    job = jobs.run_export(user, definition.id, {})

    assert job.memory_cap_bytes == 12 * GB
    assert job_runner.pending[0].memory_cap_bytes == 12 * GB


def test_a_job_records_the_server_memory_when_it_started(jobs, user, definition, job_runner):
    job = jobs.run_export(user, definition.id, {})

    job_runner.emit(WorkerStarted(job.id, pid=7, running_jobs=3, host_total_mem=16 * GB, host_avail_mem=9 * GB))

    started = jobs.get(user, job.id)
    assert (started.host_total_mem, started.host_avail_mem_at_start, started.concurrent_jobs_at_start) == (
        16 * GB, 9 * GB, 2)


def test_peak_memory_is_the_higher_of_the_watchdog_and_the_workers_own_reading(jobs, user, definition, job_runner):
    job = jobs.run_export(user, definition.id, {})
    job_runner.emit(WorkerStarted(job.id, pid=7, running_jobs=1))

    job_runner.emit(MemorySampled(job.id, 300 * MB))
    job_runner.emit(MemorySampled(job.id, 700 * MB))
    job_runner.emit(MemorySampled(job.id, 500 * MB))
    running = jobs.get(user, job.id)
    assert (running.memory_now_bytes, running.peak_rss_bytes) == (500 * MB, 700 * MB)

    job_runner.emit(WorkerFinished(job.id, peak_bytes=650 * MB))
    assert jobs.get(user, job.id).peak_rss_bytes == 700 * MB

    second = jobs.run_export(user, definition.id, {})
    job_runner.emit(MemorySampled(second.id, 300 * MB))
    job_runner.emit(WorkerFailed(second.id, JobStatus.FAILED_OOM, "MemoryError", "out of memory", peak_bytes=900 * MB))
    assert jobs.get(user, second.id).peak_rss_bytes == 900 * MB


def test_memory_samples_are_logged_about_once_a_second(jobs, container, user, definition, job_runner, clock):
    job = jobs.run_export(user, definition.id, {})
    job_runner.emit(WorkerStarted(job.id, pid=7, running_jobs=1))
    job_runner.emit(StageReached(job.id, JobStage.BUILDING_EXCEL, 250))

    for megabytes in (100, 110, 120, 130, 140):  # every 0.25 s
        job_runner.emit(MemorySampled(job.id, megabytes * MB))
        clock.advance(timedelta(milliseconds=250))

    logged = container.jobs.events(job.id)
    assert [(event.rss_bytes // MB, event.stage, event.rows_done) for event in logged] == [
        (100, JobStage.BUILDING_EXCEL, 250),
        (140, JobStage.BUILDING_EXCEL, 250),
    ]


def test_a_failure_keeps_the_rows_done_and_the_cap(jobs, user, definition, job_runner):
    job = jobs.run_export(user, definition.id, {})
    job_runner.emit(WorkerStarted(job.id, pid=7, running_jobs=1))
    job_runner.emit(StageReached(job.id, JobStage.BUILDING_EXCEL, 4000))

    job_runner.emit(WorkerFailed(job.id, JobStatus.FAILED_OOM, "MemoryCapExceeded", "Used 13 GB, over the memory cap of 12 GB."))

    failed = jobs.get(user, job.id)
    assert (failed.status, failed.stage, failed.rows_done_at_failure) == (JobStatus.FAILED_OOM, JobStage.BUILDING_EXCEL, 4000)
    assert failed.memory_cap_bytes == 12 * GB


def test_an_admin_cancels_a_job_and_the_audit_log_says_who(jobs, container, admin, user, definition, job_runner):
    job = jobs.run_export(user, definition.id, {})

    jobs.cancel(admin, job.id)

    cancelled = jobs.get(user, job.id)
    assert cancelled.status == JobStatus.CANCELLED
    assert cancelled.error_message == "Cancelled by Ana."
    assert not job_runner.pending
    [entry] = [e for e in container.audit.recent() if e.action == AuditAction.JOB_CANCELLED]
    assert (entry.actor_account_id, entry.details["job_id"]) == (admin.id, job.id)


def test_a_running_job_is_cancelled_when_its_worker_has_been_stopped(jobs, admin, user, definition, job_runner):
    job = jobs.run_export(user, definition.id, {})
    job_runner.emit(WorkerStarted(job.id, pid=7, running_jobs=1))

    jobs.cancel(admin, job.id)
    assert jobs.get(user, job.id).status == JobStatus.RUNNING, "until the Worker has really gone"
    assert job_runner.cancelled == [job.id]

    job_runner.emit(WorkerFailed(job.id, JobStatus.CANCELLED, "Cancelled", "Cancelled."))
    assert jobs.get(user, job.id).error_message == "Cancelled by Ana."


def test_only_admins_cancel_and_only_unfinished_jobs(jobs, admin, user, definition, job_runner):
    job = jobs.run_export(user, definition.id, {})

    with pytest.raises(JobChangeRefused):
        jobs.cancel(user, job.id)

    job_runner.run_all()
    with pytest.raises(JobChangeRefused):
        jobs.cancel(admin, job.id)
    assert jobs.get(user, job.id).status == JobStatus.SUCCEEDED


def test_jobs_left_unfinished_by_a_previous_run_of_the_service_are_failed_on_startup(
    jobs, container, user, definition, job_runner
):
    queued = jobs.run_export(user, definition.id, {})
    running = jobs.run_export(user, definition.id, {})
    job_runner.emit(WorkerStarted(running.id, pid=7, running_jobs=1))
    finished = jobs.run_export(user, definition.id, {})
    job_runner.emit(WorkerFinished(finished.id))

    assert container.jobs.recover_after_restart() == 2

    for job_id in (queued.id, running.id):
        job = jobs.get(user, job_id)
        assert (job.status, job.error_message) == (JobStatus.FAILED_RESTART, "Service restarted.")
        assert job.finished_at is not None
    assert jobs.get(user, finished.id).status == JobStatus.SUCCEEDED


def test_no_new_jobs_once_the_service_is_stopping(jobs, user, definition, job_runner):
    jobs.stop()

    assert job_runner.stopped_with_grace == 30
    with pytest.raises(JobsStopping):
        jobs.run_export(user, definition.id, {})


def test_disabling_an_account_cancels_its_queued_exports_but_lets_a_running_one_finish(
    jobs, container, admin, user, definition, job_runner
):
    running = jobs.run_export(user, definition.id, {})
    job_runner.emit(WorkerStarted(running.id, pid=7, running_jobs=1))
    queued = jobs.run_export(user, definition.id, {})
    someone_elses = jobs.run_export(admin, definition.id, {})

    container.access.disable(admin, user.id)

    assert jobs.get(admin, queued.id).status == JobStatus.CANCELLED
    assert jobs.get(admin, queued.id).error_message == "Cancelled by Ana: the account was disabled."
    assert jobs.get(admin, running.id).status == JobStatus.RUNNING
    assert jobs.get(admin, someone_elses.id).status == JobStatus.QUEUED


def test_a_server_with_no_more_ram_than_the_reserve_caps_jobs_at_half_its_ram(jobs, user, definition, monitor):
    monitor.total = 4 * GB  # the reserve is 4 GB too

    assert jobs.run_export(user, definition.id, {}).memory_cap_bytes == 2 * GB


def test_starting_the_service_fails_the_jobs_a_crash_left_behind(settings, clock, directory, user, definition, jobs):
    left_behind = jobs.run_export(user, definition.id, {})

    restarted = build_container(settings, clock=clock, authenticator=directory, hasher=CHEAP_HASHER,
                                job_runner=InlineJobRunner(), monitor=FakeSystemMonitor(16 * GB, 8 * GB))
    with TestClient(create_app(settings, restarted)):
        assert restarted.jobs.get(user, left_behind.id).status == JobStatus.FAILED_RESTART
