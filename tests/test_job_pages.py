"""Run page, job page (D), downloads and the Jobs list, through the web app."""

import html
import json
import time
from datetime import timedelta
from io import BytesIO

import openpyxl
import psutil
import pytest
from fastapi.testclient import TestClient

from conftest import CHEAP_HASHER, act_as, add_ldap_account, make_settings, make_template
from export_service.container import build_container
from export_service.domain.accounts import Role
from export_service.domain.definitions import DefinitionDraft, TemplateFile
from export_service.domain.jobs import JobStage
from export_service.main import create_app
from export_service.domain.jobs import JobStatus, OutputKind
from export_service.ports.jobs import (
    MemorySampled,
    OutputBuilt,
    RowsFetched,
    StageReached,
    WorkerFailed,
    WorkerStarted,
)


def draft(**changes) -> DefinitionDraft:
    values = dict(
        name="Monthly sales",
        description="",
        connection_name="DWH",
        sql_text="select * from sales where period = :period",
        output_xlsx=True,
        output_json=True,
        template=TemplateFile("sales.xlsx", make_template("Data")),
        target_sheet="Data",
        start_cell="A2",
        write_headers=False,
        rows_per_sheet=1_000_000,
    )
    values.update(changes)
    return DefinitionDraft(**values)


@pytest.fixture
def admin(client, container, clock):
    return add_ldap_account(container, clock, Role.ADMIN, username="ana", display_name="Ana")


@pytest.fixture
def user(client, container, clock):
    return add_ldap_account(container, clock, Role.USER, username="jdoe", display_name="Jane Doe")


@pytest.fixture
def definition(container, admin):
    return container.definitions.create(admin, draft())


def run(client, definition, **params):
    return client.post(
        f"/definitions/{definition.id}/run",
        data={f"param:{name}": value for name, value in params.items()},
        follow_redirects=False,
    )


def job_id_from(response) -> int:
    assert response.status_code == 303, response.text
    return int(response.headers["location"].rsplit("/", 1)[1])


def text(response) -> str:
    return html.unescape(response.text)


def test_the_run_page_asks_for_each_parameter(client, container, user, definition):
    act_as(client, container, user)

    page = client.get(f"/definitions/{definition.id}/run")

    assert page.status_code == 200
    assert 'name="param:period"' in page.text
    assert "Monthly sales" in page.text


def test_running_queues_a_job_and_opens_its_page(client, container, user, definition, job_runner):
    act_as(client, container, user)

    job_id = job_id_from(run(client, definition, period="2026-01"))

    [request] = job_runner.pending
    assert (request.job_id, request.params) == (job_id, {"period": "2026-01"})
    page = client.get(f"/jobs/{job_id}")
    assert page.status_code == 200
    assert "Monthly sales" in page.text and "2026-01" in page.text
    assert 'data-stage="queued" aria-current="step"' in page.text
    assert 'hx-trigger="every 1s"' in page.text


def test_the_job_page_shows_excel_progress_while_it_builds(client, container, user, definition, job_runner):
    act_as(client, container, user)
    job_id = job_id_from(run(client, definition))

    job_runner.emit(WorkerStarted(job_id, pid=1, running_jobs=1))
    job_runner.emit(RowsFetched(job_id, rows=1000, columns=4, fetch_ms=5, fetch_method="fake"))
    job_runner.emit(StageReached(job_id, JobStage.BUILDING_EXCEL, 400))

    progress = text(client.get(f"/jobs/{job_id}/progress"))
    assert 'data-stage="building_excel" aria-current="step"' in progress
    assert "row 400 of 1,000" in progress
    assert 'hx-trigger="every 1s"' in progress

    # Writing the last row isn't the end: saving a big workbook takes a while longer.
    job_runner.emit(StageReached(job_id, JobStage.BUILDING_EXCEL, 1000))
    assert "saving the workbook" in text(client.get(f"/jobs/{job_id}/progress"))


def test_a_ready_job_offers_its_downloads_and_stops_polling(client, container, user, definition, job_runner):
    act_as(client, container, user)
    job_id = job_id_from(run(client, definition))

    job_runner.run_all()

    progress = client.get(f"/jobs/{job_id}/progress").text
    assert 'data-stage="ready" aria-current="step"' in progress
    assert f'href="/jobs/{job_id}/download/xlsx"' in progress
    assert f'href="/jobs/{job_id}/download/json"' in progress
    assert "hx-trigger" not in progress

    excel = client.get(f"/jobs/{job_id}/download/xlsx")
    assert excel.status_code == 200
    assert excel.headers["content-type"] == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    assert "Monthly sales" in excel.headers["content-disposition"]
    assert openpyxl.load_workbook(BytesIO(excel.content))["Data"]["A2"].value == 1

    data = client.get(f"/jobs/{job_id}/download/json")
    assert data.headers["content-type"].startswith("application/json")
    assert ".json" in data.headers["content-disposition"]
    assert len(json.loads(data.content)) == job_runner.source.rows


def test_a_download_name_keeps_non_ascii_definition_names(client, container, admin, job_runner):
    definition = container.definitions.create(admin, draft(name="Doanh số tháng"))
    act_as(client, container, admin)
    job_id = job_id_from(run(client, definition))
    job_runner.run_all()

    disposition = client.get(f"/jobs/{job_id}/download/json").headers["content-disposition"]

    assert "filename*=UTF-8''Doanh%20s%E1%BB%91%20th%C3%A1ng" in disposition


def test_a_failed_job_says_why(client, container, user, definition, job_runner):
    act_as(client, container, user)
    job_id = job_id_from(run(client, definition))
    job_runner.emit(WorkerStarted(job_id, pid=1, running_jobs=1))

    job_runner.emit(WorkerFailed(job_id, JobStatus.FAILED_ERROR, "DatabaseError", "ORA-00942: table or view does not exist"))

    progress = text(client.get(f"/jobs/{job_id}/progress"))
    assert "ORA-00942: table or view does not exist" in progress
    assert "hx-trigger" not in progress
    assert client.get(f"/jobs/{job_id}/download/xlsx").status_code == 404


def test_an_expired_result_asks_to_run_again(client, container, clock, user, definition, job_runner):
    act_as(client, container, user)
    job_id = job_id_from(run(client, definition))
    job_runner.run_all()

    clock.advance(timedelta(minutes=container.settings.result_ttl_minutes, seconds=1))

    assert "result expired; run again" in text(client.get(f"/jobs/{job_id}"))
    assert client.get(f"/jobs/{job_id}/download/xlsx").status_code == 410


def test_only_the_person_who_ran_it_and_admins_see_a_job(client, container, clock, admin, user, definition, job_runner):
    act_as(client, container, user)
    job_id = job_id_from(run(client, definition))
    job_runner.run_all()

    other = add_ldap_account(container, clock, Role.USER, username="jsmith")
    act_as(client, container, other)
    assert client.get(f"/jobs/{job_id}").status_code == 404
    assert client.get(f"/jobs/{job_id}/progress").status_code == 404
    assert client.get(f"/jobs/{job_id}/download/xlsx").status_code == 404

    act_as(client, container, admin)
    assert client.get(f"/jobs/{job_id}").status_code == 200
    assert client.get(f"/jobs/{job_id}/download/xlsx").status_code == 200


def test_the_jobs_list_shows_your_jobs_and_filters_them(client, container, clock, admin, user, definition, job_runner):
    second = container.definitions.create(admin, draft(name="Customers", output_xlsx=False, template=None))
    act_as(client, container, user)
    first_job = job_id_from(run(client, definition))
    job_runner.run_all()
    second_job = job_id_from(run(client, second))
    act_as(client, container, admin)
    admins_job = job_id_from(run(client, second))

    act_as(client, container, user)
    mine = client.get("/jobs").text
    assert f'data-job="{first_job}"' in mine and f'data-job="{second_job}"' in mine
    assert f'data-job="{admins_job}"' not in mine
    by_definition = client.get(f"/jobs?definition={second.id}").text
    assert f'data-job="{second_job}"' in by_definition and f'data-job="{first_job}"' not in by_definition
    succeeded = client.get("/jobs?status=succeeded").text
    assert f'data-job="{first_job}"' in succeeded and f'data-job="{second_job}"' not in succeeded

    act_as(client, container, admin)
    everyone = client.get("/jobs").text
    assert all(f'data-job="{job}"' in everyone for job in (first_job, second_job, admins_job))
    only_jane = client.get(f"/jobs?account={user.id}").text
    assert f'data-job="{admins_job}"' not in only_jane and f'data-job="{first_job}"' in only_jane


def test_the_definitions_list_shows_the_last_run(client, container, user, definition, job_runner):
    act_as(client, container, user)
    job_id_from(run(client, definition))
    job_runner.run_all()

    listing = client.get("/definitions").text

    assert f'href="/definitions/{definition.id}/run"' in listing
    row = listing.split(f'data-definition="{definition.name}"')[1].split("</tr>")[0]
    assert "succeeded" in row and f"{job_runner.source.rows} rows" in row


def test_a_job_of_a_deleted_definition_stays_readable_and_says_so(client, container, admin, user, definition):
    act_as(client, container, user)
    job_id = job_id_from(run(client, definition))

    container.definitions.delete(admin, definition.id)

    assert "definition deleted" in client.get(f"/jobs/{job_id}").text
    assert "definition deleted" in client.get("/jobs").text
    assert client.get(f"/definitions/{definition.id}/run").status_code == 404
    assert run(client, definition).status_code == 404


def test_an_export_end_to_end_in_a_real_worker_process(var_dir, clock):
    settings = make_settings(var_dir, data_source="fake", fake_rows=25, fake_columns=5)
    container = build_container(settings, clock=clock, hasher=CHEAP_HASHER)
    with TestClient(create_app(settings, container)) as client:
        admin = add_ldap_account(container, clock, Role.ADMIN, username="ana")
        definition = container.definitions.create(admin, draft())
        act_as(client, container, admin)

        job_id = job_id_from(run(client, definition, period="2026-01"))
        deadline = time.monotonic() + 60
        while 'data-stage="ready" aria-current="step"' not in client.get(f"/jobs/{job_id}/progress").text:
            assert time.monotonic() < deadline, client.get(f"/jobs/{job_id}/progress").text
            time.sleep(0.2)

        excel = client.get(f"/jobs/{job_id}/download/xlsx")
        assert openpyxl.load_workbook(BytesIO(excel.content))["Data"].max_row == 26
        job = container.jobs.get(admin, job_id)
        assert (job.rows, job.columns, job.fetch_method) == (25, 5, "fake")
        assert job.worker_pid and job.xlsx_bytes == len(excel.content)


def test_a_long_export_shows_which_sheet_is_being_filled(client, container, admin, job_runner):
    definition = container.definitions.create(admin, draft(rows_per_sheet=300))
    act_as(client, container, admin)
    job_id = job_id_from(run(client, definition))
    job_runner.emit(WorkerStarted(job_id, pid=1, running_jobs=1))
    job_runner.emit(RowsFetched(job_id, rows=1000, columns=4, fetch_ms=5, fetch_method="fake"))

    job_runner.emit(StageReached(job_id, JobStage.BUILDING_EXCEL, 400))

    assert "sheet 2 of 4 · row 400 of 1,000" in text(client.get(f"/jobs/{job_id}/progress"))


def test_the_job_page_says_what_was_cleaned_for_excel(client, container, user, definition, job_runner):
    act_as(client, container, user)
    job_id = job_id_from(run(client, definition))

    job_runner.emit(OutputBuilt(job_id, OutputKind.XLSX, size=5, build_ms=1, data=b"xlsx!", sheets=1,
                                cleaning_counts={"timezone": 2, "illegal_characters": 1, "long_text": 1}))

    page = text(client.get(f"/jobs/{job_id}/progress"))
    assert "2 values converted to UTC" in page
    assert "1 value had illegal characters removed" in page
    assert "1 value cut to 32,767 characters" in page


def test_an_admin_cancels_a_running_job_from_its_page(client, container, admin, user, definition, job_runner):
    act_as(client, container, user)
    job_id = job_id_from(run(client, definition))
    job_runner.emit(WorkerStarted(job_id, pid=1, running_jobs=1))
    assert "/cancel" not in client.get(f"/jobs/{job_id}").text
    assert client.post(f"/jobs/{job_id}/cancel", follow_redirects=False).status_code == 403

    act_as(client, container, admin)
    assert f'action="/jobs/{job_id}/cancel"' in client.get(f"/jobs/{job_id}").text
    response = client.post(f"/jobs/{job_id}/cancel", follow_redirects=False)
    assert (response.status_code, response.headers["location"]) == (303, f"/jobs/{job_id}")
    job_runner.emit(WorkerFailed(job_id, JobStatus.CANCELLED, "Cancelled", "Cancelled."))

    page = text(client.get(f"/jobs/{job_id}"))
    assert "Cancelled by Ana." in page
    assert "/cancel" not in page
    assert client.post(f"/jobs/{job_id}/cancel", follow_redirects=False).status_code == 409


def test_the_job_page_shows_memory_now_peak_and_the_cap(client, container, user, definition, job_runner):
    act_as(client, container, user)
    job_id = job_id_from(run(client, definition))
    job_runner.emit(WorkerStarted(job_id, pid=1, running_jobs=1))
    job_runner.emit(MemorySampled(job_id, 900 * 1024**2))
    job_runner.emit(MemorySampled(job_id, 600 * 1024**2))

    progress = text(client.get(f"/jobs/{job_id}/progress"))
    assert "600.0 MB now" in progress
    assert "peak 900.0 MB" in progress
    assert "cap 12.0 GB" in progress  # conftest's 16 GB server, less the 4 GB reserve

    job_runner.emit(WorkerFailed(job_id, JobStatus.FAILED_OOM, "MemoryCapExceeded", "Used 12.1 GB, over the memory cap of 12.0 GB."))
    progress = text(client.get(f"/jobs/{job_id}/progress"))
    assert "now" not in progress.split("Memory", 1)[1].split("</dd>", 1)[0]
    assert "peak 900.0 MB" in progress


def test_no_new_runs_while_the_service_shuts_down(client, container, user, definition):
    act_as(client, container, user)
    container.jobs.stop()

    response = run(client, definition)
    assert response.status_code == 503
    assert "shutting down" in text(response)


def test_the_service_keeps_answering_while_and_after_a_worker_runs_out_of_memory(var_dir, clock):
    total = psutil.virtual_memory().total
    # A Memory Cap of 300 MB, whatever this machine's RAM.
    settings = make_settings(var_dir, data_source="fake", fake_rows=25, fake_columns=5,
                             memory_reserve=total - 300 * 1024**2)
    container = build_container(settings, clock=clock, hasher=CHEAP_HASHER)
    with TestClient(create_app(settings, container)) as client:
        admin = add_ldap_account(container, clock, Role.ADMIN, username="ana")
        greedy = container.definitions.create(
            admin, draft(name="Greedy", sql_text="select 1 from dual\n-- fake: sleep 1\n-- fake: hold 1000MB"))
        modest = container.definitions.create(admin, draft(name="Modest", sql_text="select 1 from dual"))
        act_as(client, container, admin)

        greedy_job = job_id_from(run(client, greedy))
        deadline = time.monotonic() + 60
        while container.jobs.get(admin, greedy_job).status.value in ("queued", "running"):
            assert client.get("/jobs").status_code == 200
            assert time.monotonic() < deadline
            time.sleep(0.2)

        failed = container.jobs.get(admin, greedy_job)
        assert failed.status is JobStatus.FAILED_OOM
        assert "Failed: out of memory" in text(client.get(f"/jobs/{greedy_job}"))

        modest_job = job_id_from(run(client, modest))
        while container.jobs.get(admin, modest_job).status.value in ("queued", "running"):
            assert time.monotonic() < deadline
            time.sleep(0.2)
        assert container.jobs.get(admin, modest_job).status is JobStatus.SUCCEEDED
