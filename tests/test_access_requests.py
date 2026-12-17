"""LDAP login, Access Requests and the Users screen, through HTTP."""

import re
from html import unescape

import pytest
from conftest import act_as, add_ldap_account, another_browser, log_in, make_settings
from fastapi.testclient import TestClient

from export_service.domain.accounts import AccountStatus, Role
from export_service.main import create_app

WAITING = "Your access request is waiting for approval"
DENIED = "Access denied"


@pytest.fixture
def admin(client, container, clock):
    """The test client, logged in as an LDAP Admin."""
    act_as(client, container, add_ldap_account(container, clock, Role.ADMIN, username="ana", display_name="Ana"))
    return client


@pytest.fixture
def person(client):
    """Jane Doe's own browser."""
    return another_browser(client)


def account(container, username="jdoe"):
    return container.accounts.get_by_username(username)


def act(admin, action, target, **form):
    return admin.post(f"/users/{target.id}/{action}", data=form, follow_redirects=False)


def test_first_ldap_login_asks_for_access(person, container):
    response = log_in(person, "jdoe", "jdoe-pass")

    assert response.status_code == 403
    assert WAITING in response.text
    assert "session" not in response.cookies
    requested = account(container)
    assert (requested.status, requested.role) == (AccountStatus.PENDING, None)
    assert (requested.display_name, requested.email) == ("Jane Doe", "jane@corp.example")


def test_logging_in_again_does_not_ask_twice(person, container):
    log_in(person, "jdoe", "jdoe-pass")
    response = log_in(person, "jdoe", "jdoe-pass")

    assert WAITING in response.text
    assert container.access.pending_count() == 1
    assert [e.action for e in container.audit.recent(limit=10)].count("access_requested") == 1


def test_a_wrong_ldap_password_asks_for_nothing(person, container):
    response = log_in(person, "jdoe", "wrong-pass")

    assert response.status_code == 401
    assert "Invalid username or password" in response.text
    assert account(container) is None


def test_a_directory_that_is_down_is_explained(person, directory):
    directory.unavailable = True

    response = log_in(person, "jdoe", "jdoe-pass")

    assert response.status_code == 503
    assert "can't reach the login directory" in unescape(response.text)


def test_an_approved_person_gets_in_with_their_role(admin, person, container):
    log_in(person, "jdoe", "jdoe-pass")

    response = act(admin, "approve", account(container), role="user")
    assert response.status_code == 303

    login = log_in(person, "jdoe", "jdoe-pass")
    assert login.headers["location"] == "/"
    page = person.get("/")
    assert page.status_code == 200
    assert "Jane Doe · User" in page.text
    assert 'href="/users"' not in page.text


def test_a_rejected_person_sees_access_denied(admin, person, container):
    log_in(person, "jdoe", "jdoe-pass")

    act(admin, "reject", account(container))

    response = log_in(person, "jdoe", "jdoe-pass")
    assert response.status_code == 403
    assert DENIED in response.text


def test_disabling_logs_the_person_out_and_re_enabling_lets_them_back(admin, person, container):
    log_in(person, "jdoe", "jdoe-pass")
    act(admin, "approve", account(container), role="user")
    log_in(person, "jdoe", "jdoe-pass")
    assert person.get("/", follow_redirects=False).status_code == 200

    act(admin, "disable", account(container))
    assert person.get("/", follow_redirects=False).headers["location"] == "/login"
    assert DENIED in log_in(person, "jdoe", "jdoe-pass").text

    act(admin, "re-enable", account(container))
    assert log_in(person, "jdoe", "jdoe-pass").headers["location"] == "/"


def test_an_admin_can_make_someone_else_admin(admin, person, container):
    log_in(person, "jdoe", "jdoe-pass")
    act(admin, "approve", account(container), role="user")
    log_in(person, "jdoe", "jdoe-pass")

    act(admin, "role", account(container), role="admin")

    assert person.get("/users").status_code == 200


def test_the_users_screen_lists_each_status_on_its_own_tab(admin, person, container, clock):
    log_in(person, "jdoe", "jdoe-pass")
    add_ldap_account(container, clock, None, username="rex", status=AccountStatus.REJECTED)
    add_ldap_account(container, clock, Role.USER, username="dan", status=AccountStatus.DISABLED)

    def usernames(tab):
        return re.findall(r'data-username="([^"]+)"', admin.get(f"/users?tab={tab}").text)

    assert usernames("pending") == ["jdoe"]
    assert set(usernames("approved")) == {"admin", "ana"}
    assert usernames("rejected") == ["rex"]
    assert usernames("disabled") == ["dan"]


def test_the_local_admin_row_offers_no_changes(admin, container):
    page = admin.get("/users?tab=approved").text
    local_admin = container.accounts.get_by_username("admin")

    row = re.search(r'<tr data-username="admin".*?</tr>', page, re.S).group(0)
    assert "<form" not in row
    response = act(admin, "disable", local_admin)
    assert response.status_code == 409
    assert "The Local Admin can't be changed" in unescape(response.text)


def test_admins_see_how_many_requests_are_waiting(admin, client, container):
    for username, password in [("jdoe", "jdoe-pass"), ("jsmith", "jsmith-pass")]:
        log_in(another_browser(client), username, password)

    assert 'data-pending-count="2"' in admin.get("/").text


def test_the_user_role_cannot_change_access(client, container, clock):
    act_as(client, container, add_ldap_account(container, clock, Role.USER, username="uma"))
    log_in(another_browser(client), "jdoe", "jdoe-pass")

    response = act(client, "approve", account(container), role="admin")

    assert response.status_code == 403
    assert account(container).status is AccountStatus.PENDING


def test_demo_mode_lets_anyone_ask_for_access_with_the_demo_password(var_dir):
    settings = make_settings(var_dir, auth_backend="fake", demo_password="try-the-demo")
    with TestClient(create_app(settings)) as browser:
        assert WAITING in log_in(browser, "anyone", "try-the-demo").text
        assert log_in(browser, "anyone", "wrong").status_code == 401


def test_approving_offers_the_user_role_first(admin, person, container):
    log_in(person, "jdoe", "jdoe-pass")

    row = re.search(r'<tr data-username="jdoe".*?</tr>', admin.get("/users?tab=pending").text, re.S).group(0)

    assert re.search(r'<option value="user" selected>', row)
    assert not re.search(r'<option value="admin" selected>', row)
