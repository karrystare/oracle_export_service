from conftest import act_as, add_ldap_account

from export_service.domain.accounts import AccountStatus, Role


def test_api_answers_401_when_not_logged_in(client):
    response = client.get("/api/me")

    assert response.status_code == 401
    assert response.json() == {"detail": "login required"}


def test_user_role_is_refused_admin_pages(client, container, clock):
    act_as(client, container, add_ldap_account(container, clock, Role.USER))

    assert client.get("/").status_code == 200
    assert client.get("/users").status_code == 403


def test_role_and_status_changes_apply_to_a_live_session(client, container, clock):
    account = add_ldap_account(container, clock, Role.ADMIN)
    act_as(client, container, account)
    assert client.get("/users").status_code == 200

    container.accounts.set_access(account.id, AccountStatus.APPROVED, Role.USER)
    assert client.get("/users").status_code == 403

    container.accounts.set_access(account.id, AccountStatus.DISABLED, Role.USER)
    response = client.get("/", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/login"
