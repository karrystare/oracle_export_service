import json

from conftest import LOCAL_ADMIN, log_in


def latest_entry(container):
    return container.audit.recent(limit=1)[0]


def test_a_successful_login_is_audited(client, container, clock):
    log_in(client)

    entry = latest_entry(container)
    assert entry.action == "login_succeeded"
    assert entry.actor_account_id == container.accounts.get_by_username(LOCAL_ADMIN).id
    assert entry.at == clock.now()


def test_a_failed_login_is_audited_without_the_password(client, container, clock):
    log_in(client, password="wrong-password-1")

    entry = latest_entry(container)
    assert entry.action == "login_failed"
    assert entry.actor_account_id is None
    assert entry.details["username"] == LOCAL_ADMIN
    assert entry.at == clock.now()
    assert "wrong-password-1" not in json.dumps(entry.details)


def test_a_login_with_an_unknown_username_is_audited(client, container):
    log_in(client, username="nobody")

    entry = latest_entry(container)
    assert entry.action == "login_failed"
    assert entry.details["username"] == "nobody"
