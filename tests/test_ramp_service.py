"""Running a Ramp Test through the service: each Ramp Step is a Job, run one after another."""

import pytest
from fastapi.testclient import TestClient

from conftest import CHEAP_HASHER, GB, InlineJobRunner, add_ldap_account, make_settings, make_template
from export_service.container import build_container
from export_service.domain.accounts import Role
from export_service.domain.audit import AuditAction
from export_service.domain.definitions import DefinitionDraft, TemplateFile
from export_service.domain.jobs import JobKind, JobStatus, OutputKind
from export_service.domain.ramp import RampStatus
from export_service.main import create_app
from export_service.ports.jobs import RowsFetched, WorkerFailed, WorkerFinished, WorkerStarted
from export_service.services.ramp import RampRefused


def draft(**changes) -> DefinitionDraft:
    values = dict(
        name="GL", description="", connection_name="DWH", sql_text="select * from gl where period = :period",
        output_xlsx=True, output_json=True, template=TemplateFile("gl.xlsx", make_template("Data")),
        target_sheet="Data", start_cell="A2", write_headers=False,
    )
    values.update(changes)
    return DefinitionDraft(**values)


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
def ramps(container):
    return container.ramps


def start(ramps, admin, definition, steps=(100_000, 250_000, 500_000), **options):
    return ramps.start(admin, definition.id, {"period": "2026-01"}, list(steps), **options)


def current_step(ramps, ramp):
    return ramps.steps(ramp.id)[-1]


def pass_step(job_runner, job, rows=None):
    job_runner.emit(WorkerStarted(job.id, pid=1, running_jobs=1))
    job_runner.emit(RowsFetched(job.id, rows=job.row_limit if rows is None else rows, columns=4, fetch_ms=5,
                                fetch_method="fake"))
    job_runner.emit(WorkerFinished(job.id, peak_bytes=GB))


def fail_step(job_runner, job, status, message="failed"):
    job_runner.emit(WorkerStarted(job.id, pid=1, running_jobs=1))
    job_runner.emit(WorkerFailed(job.id, status, "Error", message))


def test_starting_a_ramp_test_queues_its_first_step_as_a_measured_job(ramps, admin, definition, job_runner):
    ramp = start(ramps, admin, definition, memory_cap_bytes=6 * GB)

    assert ramp.status is RampStatus.WAITING_FOR_IDLE
    assert (ramp.steps, ramp.memory_cap_bytes, ramp.params) == ([100_000, 250_000, 500_000], 6 * GB, {"period": "2026-01"})
    [request] = job_runner.pending
    assert (request.row_limit, request.memory_cap_bytes, request.keep_outputs) == (100_000, 6 * GB, False)
    assert request.params == {"period": "2026-01"}
    [step] = ramps.steps(ramp.id)
    assert (step.kind, step.ramp_test_id, step.ramp_step_no, step.row_limit) == (JobKind.RAMP_STEP, ramp.id, 1, 100_000)


def test_excel_only_is_measured_unless_asked_otherwise(ramps, admin, definition, job_runner):
    ramp = start(ramps, admin, definition)
    assert (ramp.snapshot.output_xlsx, ramp.snapshot.output_json) == (True, False)
    assert (job_runner.pending[0].snapshot.output_xlsx, job_runner.pending[0].snapshot.output_json) == (True, False)
    ramps.cancel(admin, ramp.id)  # one Ramp Test at a time

    both = start(ramps, admin, definition, outputs={OutputKind.XLSX, OutputKind.JSON})
    assert (both.snapshot.output_xlsx, both.snapshot.output_json) == (True, True)


def test_steps_run_one_after_another_until_the_table_runs_out(ramps, admin, definition, job_runner, container):
    job_runner.source.rows = 3  # a three-row table
    ramp = start(ramps, admin, definition, steps=[2, 3, 5])

    job_runner.run_all()

    done = ramps.get(ramp.id)
    assert done.status is RampStatus.TABLE_EXHAUSTED
    assert done.outcome_text == "Table exhausted at 3 rows; ceiling not reached."
    assert done.finished_at is not None
    steps = ramps.steps(ramp.id)
    assert [(job.ramp_step_no, job.row_limit, job.rows) for job in steps] == [(1, 2, 2), (2, 3, 3), (3, 5, 3)]
    assert all(job.xlsx_bytes for job in steps), "each Output is measured"
    assert all(container.jobs.output(admin, job.id, OutputKind.XLSX) is None for job in steps), "and thrown away"


def test_a_definition_without_a_template_is_ramp_tested_on_plain_workbooks(ramps, admin, container, job_runner):
    plain = container.definitions.create(admin, draft(name="GL plain", use_template=False, template=None))
    job_runner.source.rows = 3
    ramp = start(ramps, admin, plain, steps=[2, 3, 5])
    assert not ramp.snapshot.uses_template and job_runner.pending[0].template is None

    job_runner.run_all()

    assert ramps.get(ramp.id).status is RampStatus.TABLE_EXHAUSTED
    assert all(job.xlsx_bytes for job in ramps.steps(ramp.id)), "each plain workbook is measured"


def test_a_ceiling_failure_ends_the_test_with_the_range(ramps, admin, definition, job_runner):
    ramp = start(ramps, admin, definition, memory_cap_bytes=6 * GB)
    pass_step(job_runner, current_step(ramps, ramp))

    fail_step(job_runner, current_step(ramps, ramp), JobStatus.FAILED_OOM)

    done = ramps.get(ramp.id)
    assert (done.status, done.last_pass_rows, done.first_fail_rows) == (RampStatus.CEILING_FOUND, 100_000, 250_000)
    assert done.outcome_text == "Can export up to 100,000 rows. Fails by 250,000 (out of memory at 6.0 GB)."
    assert len(ramps.steps(ramp.id)) == 2
    assert not job_runner.pending


def test_another_failure_is_retried_once_as_a_linked_job(ramps, admin, definition, job_runner):
    ramp = start(ramps, admin, definition)
    first_try = current_step(ramps, ramp)

    fail_step(job_runner, first_try, JobStatus.FAILED_ERROR, "ORA-12541: TNS:no listener")

    retry = current_step(ramps, ramp)
    assert (retry.id != first_try.id, retry.ramp_step_no, retry.retry_of_job_id) == (True, 1, first_try.id)
    fail_step(job_runner, retry, JobStatus.FAILED_ERROR, "ORA-12541: TNS:no listener")
    assert ramps.get(ramp.id).status is RampStatus.INCONCLUSIVE


def test_every_step_uses_the_snapshot_taken_at_the_start(ramps, admin, definition, job_runner, container):
    ramp = start(ramps, admin, definition)
    container.definitions.update(admin, definition.id, draft(sql_text="select * from other_table"))

    pass_step(job_runner, current_step(ramps, ramp))

    assert job_runner.pending[-1].snapshot.sql_text == "select * from gl where period = :period"


def test_only_admins_start_ramp_tests_and_the_audit_log_records_it(ramps, admin, user, definition, container):
    with pytest.raises(RampRefused):
        start(ramps, user, definition)

    ramp = start(ramps, admin, definition)
    [entry] = [e for e in container.audit.recent() if e.action == AuditAction.RAMP_TEST_STARTED]
    assert (entry.actor_account_id, entry.target_id, entry.details["definition"]) == (admin.id, ramp.id, "GL")


def test_the_memory_cap_defaults_to_ram_less_the_reserve_and_can_only_go_lower(ramps, admin, definition):
    assert start(ramps, admin, definition).memory_cap_bytes == 12 * GB  # conftest: 16 GB server, 4 GB reserve

    with pytest.raises(RampRefused, match="12.0 GB"):
        start(ramps, admin, definition, memory_cap_bytes=13 * GB)


def test_something_must_be_measured(ramps, admin, container):
    json_only = container.definitions.create(admin, draft(name="JSON only", output_xlsx=False, template=None,
                                                          target_sheet=None))
    with pytest.raises(RampRefused):
        start(ramps, admin, json_only, outputs=set())
    with pytest.raises(RampRefused, match="Excel"):
        start(ramps, admin, json_only, outputs={OutputKind.XLSX})
    assert start(ramps, admin, json_only, outputs={OutputKind.JSON}).snapshot.output_json


def test_cancelling_a_ramp_test_cancels_its_step(ramps, admin, definition, job_runner):
    ramp = start(ramps, admin, definition)

    ramps.cancel(admin, ramp.id)

    done = ramps.get(ramp.id)
    assert (done.status, done.outcome_text) == (RampStatus.CANCELLED, "Cancelled by Ana.")


def test_an_unfinished_ramp_test_is_interrupted_by_a_restart(ramps, admin, definition, container):
    ramp = start(ramps, admin, definition)

    assert ramps.recover_after_restart() == 1

    assert ramps.get(ramp.id).status is RampStatus.INTERRUPTED


def test_a_ramp_test_on_made_up_data_is_flagged_as_a_demo(var_dir, clock, directory, monitor):
    settings = make_settings(var_dir, data_source="fake")
    container = build_container(settings, clock=clock, authenticator=directory, hasher=CHEAP_HASHER,
                                job_runner=InlineJobRunner(), monitor=monitor)
    with TestClient(create_app(settings, container)):
        admin = add_ldap_account(container, clock, Role.ADMIN, username="ana")
        definition = container.definitions.create(admin, draft())

        ramp = container.ramps.start(admin, definition.id, {}, [10])

    assert (ramp.is_demo, ramp.fetch_method) == (True, "fake")




def test_only_one_ramp_test_runs_at_a_time(ramps, admin, definition, job_runner):
    first = start(ramps, admin, definition)

    with pytest.raises(RampRefused, match=f"Ramp Test {first.id} is still running"):
        start(ramps, admin, definition)

    ramps.cancel(admin, first.id)
    assert start(ramps, admin, definition).id != first.id


def test_each_step_waits_for_an_idle_server_then_has_it_to_itself(ramps, admin, definition, job_runner, container,
                                                                   user):
    ramp = start(ramps, admin, definition)
    [request] = job_runner.pending
    assert request.exclusive, "the runner holds other Jobs back for it"
    assert ramps.get(ramp.id).status is RampStatus.WAITING_FOR_IDLE

    step = current_step(ramps, ramp)
    job_runner.emit(WorkerStarted(step.id, pid=1, running_jobs=1))
    assert ramps.get(ramp.id).status is RampStatus.RUNNING

    job_runner.emit(RowsFetched(step.id, rows=step.row_limit, columns=4, fetch_ms=5, fetch_method="fake"))
    job_runner.emit(WorkerFinished(step.id, peak_bytes=GB))
    assert ramps.get(ramp.id).status is RampStatus.WAITING_FOR_IDLE, "the next step waits again"

    container.jobs.run_export(user, definition.id, {"period": "2026-01"})
    assert not job_runner.pending[-1].exclusive, "an ordinary Export shares the server"


# Narrowing down ------------------------------------------------------------------------------------

def ceiling_at_one_and_a_half_million(ramps, ramp, job_runner):
    """Plays steps 1M (passes) and 1.5M (out of memory)."""
    pass_step(job_runner, current_step(ramps, ramp))
    fail_step(job_runner, current_step(ramps, ramp), JobStatus.FAILED_OOM)


def test_narrowing_ticked_at_setup_runs_a_step_halfway_after_the_first_ceiling_failure(ramps, admin, definition,
                                                                                        job_runner):
    ramp = start(ramps, admin, definition, steps=[1_000_000, 1_500_000], narrow_down=True)

    ceiling_at_one_and_a_half_million(ramps, ramp, job_runner)

    [request] = job_runner.pending
    assert (request.row_limit, request.exclusive) == (1_250_000, True)
    assert current_step(ramps, ramp).ramp_step_no == 3
    assert ramps.get(ramp.id).status is RampStatus.WAITING_FOR_IDLE


def test_narrowing_can_be_started_later_and_keeps_the_original_snapshot(ramps, admin, definition, job_runner,
                                                                        container, settings, clock, directory,
                                                                        monitor):
    original_template = container.definitions.template(definition.id).data
    ramp = start(ramps, admin, definition, steps=[1_000_000, 1_500_000])
    ceiling_at_one_and_a_half_million(ramps, ramp, job_runner)
    assert ramps.get(ramp.id).status is RampStatus.CEILING_FOUND
    container.definitions.update(admin, definition.id, draft(sql_text="select * from gl_v2",
                                                              template=TemplateFile("v2.xlsx", make_template("Data"))))

    # A fresh container on the same database, as after a restart: nothing held in memory.
    later_runner = InlineJobRunner()
    later = build_container(settings, clock=clock, authenticator=directory, hasher=CHEAP_HASHER,
                            job_runner=later_runner, monitor=monitor)
    later.jobs.start()
    later.ramps.narrow_down(admin, ramp.id)

    [request] = later_runner.pending
    assert request.row_limit == 1_250_000
    assert request.snapshot.sql_text == "select * from gl where period = :period"
    assert request.template == original_template
    narrowed = later.ramps.get(ramp.id)
    assert (narrowed.status, narrowed.narrow_down, narrowed.finished_at) == (RampStatus.WAITING_FOR_IDLE, True, None)
    [entry] = [e for e in later.audit.recent() if e.action is AuditAction.RAMP_TEST_NARROWED]
    assert (entry.actor_account_id, entry.target_id) == (admin.id, ramp.id)


def test_narrowing_later_is_refused_when_it_makes_no_sense(ramps, admin, user, definition, job_runner):
    exhausted = start(ramps, admin, definition, steps=[10])
    pass_step(job_runner, current_step(ramps, exhausted), rows=3)
    with pytest.raises(RampRefused, match="only after a Ceiling Failure"):
        ramps.narrow_down(admin, exhausted.id)

    ramp = start(ramps, admin, definition, steps=[1_000_000, 1_500_000])
    ceiling_at_one_and_a_half_million(ramps, ramp, job_runner)
    with pytest.raises(RampRefused, match="Only Admins"):
        ramps.narrow_down(user, ramp.id)

    close = start(ramps, admin, definition, steps=[1_000_000, 1_040_000])
    ceiling = current_step(ramps, close)
    pass_step(job_runner, ceiling)
    fail_step(job_runner, current_step(ramps, close), JobStatus.FAILED_OOM)
    with pytest.raises(RampRefused, match="already within 50,000 rows"):
        ramps.narrow_down(admin, close.id)

    ramps.narrow_down(admin, ramp.id)
    with pytest.raises(RampRefused, match=f"Ramp Test {ramp.id} is still running"):
        ramps.narrow_down(admin, close.id)  # checked before anything else about the test
    fail_step(job_runner, current_step(ramps, ramp), JobStatus.FAILED_ERROR)
    fail_step(job_runner, current_step(ramps, ramp), JobStatus.FAILED_ERROR)
    with pytest.raises(RampRefused, match="already narrowed down"):
        ramps.narrow_down(admin, ramp.id)


def test_a_restart_while_narrowing_keeps_the_ceiling_already_found(ramps, admin, definition, job_runner, container):
    ramp = start(ramps, admin, definition, steps=[1_000_000, 1_500_000], narrow_down=True)
    ceiling_at_one_and_a_half_million(ramps, ramp, job_runner)

    container.jobs.recover_after_restart()
    ramps.recover_after_restart()

    done = ramps.get(ramp.id)
    assert (done.status, done.last_pass_rows, done.first_fail_rows) == (RampStatus.CEILING_FOUND, 1_000_000, 1_500_000)
    assert done.outcome_text.endswith("Narrowing incomplete: the service restarted.")
