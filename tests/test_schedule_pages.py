"""The Schedule section of the editor (Admins), and the Latest column of the Definitions list (everyone)."""

import html

import pytest

from conftest import act_as, add_ldap_account, make_settings
from export_service.domain.accounts import Role
from export_service.domain.jobs import JobKind
from test_ramp_service import draft


@pytest.fixture
def settings(var_dir):
    return make_settings(var_dir, schedule_timezone="Asia/Bangkok")  # the clock starts at 16:00 there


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


def nightly(container, admin, definition):
    return container.schedules.save(admin, definition.id, True, "0 2 * * *", {"period": "{prev_month:%Y-%m}"})


def test_the_editor_has_a_schedule_section(client, container, admin, definition):
    act_as(client, container, admin)

    page = text(client.get(f"/definitions/{definition.id}/edit"))

    assert f'action="/definitions/{definition.id}/schedule"' in page
    for field in ('name="enabled"', 'name="cron_expr"', 'name="value:period"'):
        assert field in page
    assert "{prev_month:%Y-%m}" in page, "the date tokens are explained"


def test_an_admin_saves_a_schedule_and_sees_when_it_runs_next(client, container, admin, definition):
    act_as(client, container, admin)

    response = client.post(f"/definitions/{definition.id}/schedule", follow_redirects=False,
                           data={"enabled": "on", "cron_expr": "0 2 * * *", "value:period": "{prev_month:%Y-%m}"})

    assert response.status_code == 303
    schedule = container.schedules.get(definition.id)
    assert (schedule.enabled, schedule.cron_expr, schedule.param_values) == (
        True, "0 2 * * *", {"period": "{prev_month:%Y-%m}"})
    page = text(client.get(f"/definitions/{definition.id}/edit"))
    assert 'value="0 2 * * *"' in page
    assert "2026-12-18 02:00" in page
    assert "Asia/Bangkok" in page


def test_a_schedule_that_makes_no_sense_is_explained_on_the_editor(client, container, admin, definition):
    act_as(client, container, admin)

    response = client.post(f"/definitions/{definition.id}/schedule",
                           data={"enabled": "on", "cron_expr": "0 2 * *", "value:period": "x"})

    assert response.status_code == 400
    assert "5 fields" in text(response)
    assert 'value="0 2 * *"' in text(response), "what was typed is kept"
    assert container.schedules.get(definition.id) is None


def test_the_preview_shows_the_next_three_runs_and_the_values_they_bind(client, container, admin, definition):
    act_as(client, container, admin)

    page = text(client.post(f"/definitions/{definition.id}/schedule/preview",
                            data={"cron_expr": "0 2 1 * *", "value:period": "{prev_month:%Y-%m}"}))

    for when in ("2027-01-01 02:00", "2027-02-01 02:00", "2027-03-01 02:00"):
        assert when in page
    assert "2026-12" in page
    broken = text(client.post(f"/definitions/{definition.id}/schedule/preview", data={"cron_expr": "nope"}))
    assert "isn't a cron expression" in broken


def test_users_cannot_change_or_run_schedules(client, container, admin, user, definition):
    nightly(container, admin, definition)
    act_as(client, container, user)

    assert client.post(f"/definitions/{definition.id}/schedule", data={"cron_expr": "* * * * *"}).status_code == 403
    assert client.post(f"/definitions/{definition.id}/schedule/preview", data={}).status_code == 403
    assert client.post(f"/definitions/{definition.id}/schedule/run-now").status_code == 403
    assert "run-now" not in client.get("/definitions").text


def test_copying_a_definition_does_not_copy_its_schedule(client, container, admin, definition):
    nightly(container, admin, definition)
    act_as(client, container, admin)

    page = text(client.get(f"/definitions/{definition.id}/copy"))

    assert 'name="cron_expr"' not in page
    assert "Save the Definition first" in page


def test_the_list_shows_the_next_run_and_admins_can_run_the_schedule_now(client, container, admin, user, definition,
                                                                       job_runner):
    nightly(container, admin, definition)
    act_as(client, container, admin)
    page = text(client.get("/definitions"))
    assert "next 2026-12-18 02:00" in page

    response = client.post(f"/definitions/{definition.id}/schedule/run-now", follow_redirects=False)

    assert response.status_code == 303
    job_id = int(response.headers["location"].rsplit("/", 1)[1])
    assert container.jobs.get(admin, job_id).kind is JobKind.SCHEDULED
    act_as(client, container, user)
    assert "next 2026-12-18 02:00" in text(client.get("/definitions"))


def test_everyone_downloads_the_latest_output_named_after_its_run_time(client, container, admin, user, definition,
                                                                      job_runner):
    nightly(container, admin, definition)
    job = container.schedules.run_now(admin, definition.id)
    job_runner.run_all()
    act_as(client, container, user)

    page = text(client.get("/definitions"))
    assert f'href="/definitions/{definition.id}/latest/xlsx"' in page
    assert f'href="/definitions/{definition.id}/latest/json"' in page
    assert "2026-12-17 16:00" in page, "when it was produced, in the Schedule's time zone"

    response = client.get(f"/definitions/{definition.id}/latest/xlsx")
    latest = container.latest_outputs.latest(definition.id)
    assert response.status_code == 200
    assert response.content == container.latest_outputs.path_of(next(iter(
        output for output in latest.values() if output.kind.value == "xlsx"))).read_bytes()
    assert 'filename="GL_2026-12-17_1600.xlsx"' in response.headers["content-disposition"]
    assert client.get(f"/definitions/{definition.id}/latest/json").status_code == 200

    job_page = text(client.get(f"/jobs/{job.id}"))
    assert f'href="/definitions/{definition.id}/latest/xlsx"' in job_page
    assert "expired" not in job_page


def test_a_definition_without_a_latest_output_has_nothing_to_download(client, container, admin, definition):
    act_as(client, container, admin)

    assert client.get(f"/definitions/{definition.id}/latest/xlsx").status_code == 404
    assert client.get(f"/definitions/{definition.id}/latest/csv").status_code == 404
