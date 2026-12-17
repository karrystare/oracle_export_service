import pytest
from conftest import INITIAL_PASSWORD, NEW_PASSWORD, log_in, make_settings
from fastapi.testclient import TestClient

from export_service.main import create_app


def test_visitor_is_sent_to_the_login_page(client):
    response = client.get("/", follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == "/login"


def test_login_page_shows_a_login_form(client):
    response = client.get("/login")

    assert response.status_code == 200
    assert 'name="username"' in response.text
    assert 'name="password"' in response.text


def test_wrong_password_is_refused(client):
    response = client.post(
        "/login", data={"username": "admin", "password": "not-the-password"}, follow_redirects=False
    )

    assert response.status_code == 401
    assert "Invalid username or password" in response.text
    assert "session" not in response.cookies


def test_first_login_forces_a_password_change(client):
    response = log_in(client)

    assert response.status_code == 303
    assert response.headers["location"] == "/change-password"
    assert client.get("/", follow_redirects=False).headers["location"] == "/change-password"


def change_password(client, new=NEW_PASSWORD, confirm=None):
    return client.post(
        "/change-password",
        data={"new_password": new, "confirm_password": new if confirm is None else confirm},
        follow_redirects=False,
    )


def test_after_changing_the_password_the_dashboard_opens(client):
    log_in(client)

    response = change_password(client)

    assert response.status_code == 303
    assert response.headers["location"] == "/"
    dashboard = client.get("/")
    assert dashboard.status_code == 200
    assert "Local Admin" in dashboard.text


@pytest.mark.parametrize(
    ("new", "confirm", "message"),
    [
        ("elevenchars", None, "at least 12 characters"),
        (INITIAL_PASSWORD, None, "different from your current password"),
        (NEW_PASSWORD, NEW_PASSWORD + "x", "do not match"),
    ],
)
def test_a_weak_or_mistyped_new_password_is_refused(client, new, confirm, message):
    log_in(client)

    response = change_password(client, new=new, confirm=confirm)

    assert response.status_code == 400
    assert message in response.text
    assert client.get("/", follow_redirects=False).headers["location"] == "/change-password"


def test_a_restart_never_resets_a_changed_password(client, var_dir):
    log_in(client)
    change_password(client)

    restarted = make_settings(var_dir, local_admin_initial_password="another-initial-pass")
    with TestClient(create_app(restarted)) as after_restart:
        assert log_in(after_restart, password="another-initial-pass").status_code == 401
        response = log_in(after_restart, password=NEW_PASSWORD)

    assert response.status_code == 303
    assert response.headers["location"] == "/"
