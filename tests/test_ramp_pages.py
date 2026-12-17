"""Ramp Test setup (Admin), the printable result page (B) and the Ramp Tests list."""

import html
import re

import pytest
from fastapi.testclient import TestClient

from conftest import CHEAP_HASHER, GB, InlineJobRunner, act_as, add_ldap_account, make_settings
from export_service.container import build_container
from export_service.domain.accounts import Role
from export_service.domain.jobs import JobStatus
from export_service.domain.ramp import RampStatus
from export_service.main import create_app
from export_service.ports.jobs import WorkerStarted
from test_ramp_service import draft, fail_step, pass_step


@pytest.fixture
def admin(client, container, clock):
    return add_ldap_account(container, clock, Role.ADMIN, username="ana", display_name="Ana")


@pytest.fixture
def user(client, container, clock):
    return add_ldap_account(container, clock, Role.USER, username="jdoe")


@pytest.fixture
def definition(container, admin):
    return container.definitions.create(admin, draft())


def text(response) -> str:
    return html.unescape(response.text)


def start_from_page(client, definition, **form):
    data = {"steps": "100k, 250k, 500k", "memory_cap_gb": "6", "output": "xlsx", "param:period": "2026-01"}
    data.update(form)
    return client.post(f"/definitions/{definition.id}/ramp-test", data=data, follow_redirects=False)


def ramp_id_from(response) -> int:
    assert response.status_code == 303, response.text
    return int(response.headers["location"].rsplit("/", 1)[1])


def test_admins_open_the_setup_from_the_definitions_list_with_the_defaults(client, container, admin, definition):
    act_as(client, container, admin)
    assert f'href="/definitions/{definition.id}/ramp-test"' in client.get("/definitions").text

    page = text(client.get(f"/definitions/{definition.id}/ramp-test"))
    assert 'value="100k, 250k, 500k, 1M, 1.5M, 2M, 3M, 5M"' in page
    assert 'name="memory_cap_gb" value="12.0"' in page  # 16 GB server less the 4 GB reserve
    assert re.search(r'name="output" value="xlsx"[^>]*checked', page)
    assert not re.search(r'name="output" value="json"[^>]*checked', page)
    assert 'name="param:period"' in page


def test_users_cannot_set_up_a_ramp_test(client, container, user, definition):
    act_as(client, container, user)

    assert f"/definitions/{definition.id}/ramp-test" not in client.get("/definitions").text
    assert client.get(f"/definitions/{definition.id}/ramp-test").status_code == 403
    assert start_from_page(client, definition).status_code == 403


def test_starting_runs_the_first_step_and_opens_the_result_page(client, container, admin, definition, job_runner):
    act_as(client, container, admin)

    ramp_id = ramp_id_from(start_from_page(client, definition, steps="1M 250k 100k", memory_cap_gb="6"))

    ramp = container.ramps.get(ramp_id)
    assert (ramp.steps, ramp.memory_cap_bytes, ramp.params) == ([100_000, 250_000, 1_000_000], 6 * GB,
                                                                 {"period": "2026-01"})
    page = text(client.get(f"/ramp-tests/{ramp_id}"))
    assert "Step 1 of 3 (100,000 rows): waiting for an idle server" in page
    assert 'hx-trigger="every 2s"' in page

    job_runner.emit(WorkerStarted(container.ramps.steps(ramp_id)[-1].id, pid=1, running_jobs=1))
    assert "Running step 1 of 3 (100,000 rows)" in text(client.get(f"/ramp-tests/{ramp_id}/progress"))


@pytest.mark.parametrize(("form", "message"), [
    ({"steps": "lots"}, "isn't a row count"),
    ({"memory_cap_gb": "13"}, "at most 12.0 GB"),
    ({"memory_cap_gb": "zero"}, "Memory Cap"),
    ({"output": ""}, "at least one Output"),
])
def test_settings_that_make_no_sense_are_explained_on_the_form(client, container, admin, definition, form, message):
    act_as(client, container, admin)

    response = start_from_page(client, definition, **form)

    assert response.status_code == 400
    assert message in text(response)
    assert container.ramps.list() == []


def test_the_result_page_states_the_ceiling_and_shows_the_evidence(client, container, admin, user, definition,
                                                                   job_runner):
    act_as(client, container, admin)
    ramp_id = ramp_id_from(start_from_page(client, definition))
    pass_step(job_runner, container.ramps.steps(ramp_id)[-1])
    fail_step(job_runner, container.ramps.steps(ramp_id)[-1], JobStatus.FAILED_OOM, "out of memory")

    act_as(client, container, user)  # every approved Account can read it
    page = text(client.get(f"/ramp-tests/{ramp_id}"))

    assert "Can export up to 100,000 rows. Fails by 250,000 (out of memory at 6.0 GB)." in page
    assert "hx-trigger" not in page
    rows = re.findall(r"<tr data-step=\"(\d+)\"", page)
    assert rows == ["1", "2"]
    assert "Failed: out of memory" in page
    # The chart: one point per step, the cap line and the failure marker.
    assert page.count('data-point="pass"') == 1 and page.count('data-point="fail"') == 1
    assert 'data-cap="6.0 GB"' in page
    # What was measured, and on what.
    for fact in ("select * from gl where period = :period", "gl.xlsx", "Data!A2", "Excel", "2026-01", "read_sql",
                 "6.0 GB"):
        assert fact in page, fact
    assert "@media print" in client.get("/static/app.css").text


def test_a_ramp_test_on_made_up_data_says_so_on_screen_and_on_paper(var_dir, clock, directory, monitor):
    settings = make_settings(var_dir, data_source="fake")
    container = build_container(settings, clock=clock, authenticator=directory, hasher=CHEAP_HASHER,
                                job_runner=InlineJobRunner(), monitor=monitor)
    with TestClient(create_app(settings, container)) as client:
        admin = add_ldap_account(container, clock, Role.ADMIN, username="ana")
        definition = container.definitions.create(admin, draft())
        act_as(client, container, admin)

        ramp_id = ramp_id_from(start_from_page(client, definition))

        page = client.get(f"/ramp-tests/{ramp_id}").text
        assert '<div class="demo-banner"' in page and "DEMO DATA" in page


def test_the_list_shows_each_ramp_test_and_its_outcome(client, container, admin, definition, job_runner):
    act_as(client, container, admin)
    ramp_id = ramp_id_from(start_from_page(client, definition, steps="100k"))
    pass_step(job_runner, container.ramps.steps(ramp_id)[-1])

    page = text(client.get("/ramp-tests"))

    assert f'href="/ramp-tests/{ramp_id}"' in page
    assert "Can export at least 100,000 rows" in page
    assert 'href="/ramp-tests"' in client.get("/jobs").text, "the nav links the list"


def test_an_admin_cancels_a_running_ramp_test(client, container, admin, definition, job_runner):
    act_as(client, container, admin)
    ramp_id = ramp_id_from(start_from_page(client, definition))
    assert f'action="/ramp-tests/{ramp_id}/cancel"' in client.get(f"/ramp-tests/{ramp_id}").text

    response = client.post(f"/ramp-tests/{ramp_id}/cancel", follow_redirects=False)

    assert (response.status_code, response.headers["location"]) == (303, f"/ramp-tests/{ramp_id}")
    assert container.ramps.get(ramp_id).status is RampStatus.CANCELLED
    assert "Cancelled by Ana." in text(client.get(f"/ramp-tests/{ramp_id}"))


def test_a_ramp_test_of_a_deleted_definition_stays_readable(client, container, admin, definition, job_runner):
    act_as(client, container, admin)
    ramp_id = ramp_id_from(start_from_page(client, definition, steps="100k"))
    container.definitions.delete(admin, definition.id)

    page = text(client.get(f"/ramp-tests/{ramp_id}"))
    assert "definition deleted" in page
    assert "definition deleted" in text(client.get("/ramp-tests"))


def test_a_ramp_steps_job_page_points_back_to_its_ramp_test(client, container, admin, definition, job_runner):
    act_as(client, container, admin)
    ramp_id = ramp_id_from(start_from_page(client, definition, steps="100k"))
    step = container.ramps.steps(ramp_id)[-1]
    pass_step(job_runner, step)

    page = text(client.get(f"/jobs/{step.id}"))

    assert f'href="/ramp-tests/{ramp_id}"' in page
    assert "Ramp Step 1" in page
    assert "expired" not in page
    assert "measured and discarded" in page
    assert client.get(f"/jobs/{step.id}/download/xlsx").status_code == 404


def test_a_second_ramp_test_is_refused_while_one_runs(client, container, admin, definition, job_runner):
    act_as(client, container, admin)
    first = ramp_id_from(start_from_page(client, definition))

    response = start_from_page(client, definition)

    assert response.status_code == 400
    assert f"Ramp Test {first} is still running" in text(response)


def test_an_export_queued_during_a_ramp_test_says_why_it_waits(client, container, admin, user, definition, job_runner):
    act_as(client, container, admin)
    ramp_id = ramp_id_from(start_from_page(client, definition))
    job_runner.emit(WorkerStarted(container.ramps.steps(ramp_id)[-1].id, pid=1, running_jobs=1))
    export = container.jobs.run_export(user, definition.id, {"period": "2026-01"})

    page = text(client.get(f"/jobs/{export.id}"))

    assert "Queued: ramp test in progress" in page
    assert f'href="/ramp-tests/{ramp_id}"' in page


def test_every_step_shows_it_ran_with_no_other_job(client, container, admin, definition, job_runner):
    act_as(client, container, admin)
    ramp_id = ramp_id_from(start_from_page(client, definition, steps="100k"))
    [step] = container.ramps.steps(ramp_id)
    job_runner.emit(WorkerStarted(step.id, pid=1, running_jobs=1))

    row = re.search(r'<tr data-step="1">(.*?)</tr>', text(client.get(f"/ramp-tests/{ramp_id}")), re.S).group(1)

    assert re.search(r"<td[^>]*>\s*0\s*</td>", row), "Other jobs running: 0"


def test_narrow_down_can_be_ticked_at_setup(client, container, admin, definition, job_runner):
    act_as(client, container, admin)
    assert 'name="narrow_down"' in text(client.get(f"/definitions/{definition.id}/ramp-test"))

    ramp_id = ramp_id_from(start_from_page(client, definition, narrow_down="on"))

    assert container.ramps.get(ramp_id).narrow_down


def chart_row_labels(page: str) -> list[str]:
    """The row counts under the chart's points, left to right."""
    found = re.findall(r'<text x="([\d.]+)" y="[\d.]+" text-anchor="middle" class="axis">([^<]+)</text>', page)
    return [label for _, label in sorted((float(x), label) for x, label in found) if label != "rows exported"]


def test_a_ceiling_can_be_narrowed_down_later_from_the_result_page(client, container, admin, user, definition,
                                                                   job_runner):
    act_as(client, container, admin)
    ramp_id = ramp_id_from(start_from_page(client, definition, steps="1M 1.5M"))
    pass_step(job_runner, container.ramps.steps(ramp_id)[-1])
    fail_step(job_runner, container.ramps.steps(ramp_id)[-1], JobStatus.FAILED_OOM)
    assert f'action="/ramp-tests/{ramp_id}/narrow-down"' in client.get(f"/ramp-tests/{ramp_id}").text

    act_as(client, container, user)
    assert "/narrow-down" not in client.get(f"/ramp-tests/{ramp_id}").text
    assert client.post(f"/ramp-tests/{ramp_id}/narrow-down", follow_redirects=False).status_code == 403

    act_as(client, container, admin)
    response = client.post(f"/ramp-tests/{ramp_id}/narrow-down", follow_redirects=False)
    assert response.status_code == 303
    assert client.post(f"/ramp-tests/{ramp_id}/narrow-down", follow_redirects=False).status_code == 409
    pass_step(job_runner, container.ramps.steps(ramp_id)[-1])  # step 3: 1.25M passes

    page = text(client.get(f"/ramp-tests/{ramp_id}"))
    assert "narrowing" in re.search(r'<tr data-step="3">(.*?)</tr>', page, re.S).group(1)
    assert "narrowing" not in re.search(r'<tr data-step="2">(.*?)</tr>', page, re.S).group(1)
    assert "Narrowing: step 4 (1,375,000 rows): waiting for an idle server" in page
    assert chart_row_labels(page) == ["1M", "1.25M", "1.5M"], "points stand in row order"
