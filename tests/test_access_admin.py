"""Managing access through the access service: the rules hold even when the UI is bypassed."""

import pytest
from conftest import LOCAL_ADMIN, add_ldap_account

from export_service.domain.accounts import AccountStatus, Role
from export_service.services.access import AccessChangeRefused


@pytest.fixture
def access(client, container):
    # The client fixture starts the app: migrations run and the Local Admin exists.
    return container.access


@pytest.fixture
def admin(client, container, clock):
    return add_ldap_account(container, clock, Role.ADMIN, username="ana")


def request_from(container, clock, username="jdoe"):
    return add_ldap_account(container, clock, None, username=username, status=AccountStatus.PENDING)


def reload(container, account):
    return container.accounts.get(account.id)


def test_an_admin_approves_a_request_with_a_role(access, admin, container, clock):
    person = request_from(container, clock)

    access.approve(admin, person.id, Role.USER)

    approved = reload(container, person)
    assert (approved.status, approved.role) == (AccountStatus.APPROVED, Role.USER)
    assert approved.decided_by == admin.id
    assert approved.decided_at == clock.now()


def test_a_rejected_person_can_be_approved_later(access, admin, container, clock):
    person = request_from(container, clock)
    access.reject(admin, person.id)
    assert reload(container, person).status is AccountStatus.REJECTED

    access.approve(admin, person.id, Role.ADMIN)

    assert reload(container, person).is_admin


def test_a_disabled_account_comes_back_with_its_role(access, admin, container, clock):
    person = request_from(container, clock)
    access.approve(admin, person.id, Role.USER)
    access.change_role(admin, person.id, Role.ADMIN)

    access.disable(admin, person.id)
    assert reload(container, person).status is AccountStatus.DISABLED

    access.re_enable(admin, person.id)
    assert (reload(container, person).status, reload(container, person).role) == (AccountStatus.APPROVED, Role.ADMIN)


@pytest.mark.parametrize(
    "change",
    [
        lambda access, admin, target: access.reject(admin, target),
        lambda access, admin, target: access.change_role(admin, target, Role.USER),
        lambda access, admin, target: access.disable(admin, target),
        lambda access, admin, target: access.approve(admin, target, Role.USER),
        lambda access, admin, target: access.re_enable(admin, target),
    ],
    ids=["reject", "demote", "disable", "approve", "re-enable"],
)
def test_the_local_admin_cannot_be_changed(access, admin, container, change):
    local_admin = container.accounts.get_by_username(LOCAL_ADMIN)

    with pytest.raises(AccessChangeRefused):
        change(access, admin, local_admin.id)

    after = container.accounts.get(local_admin.id)
    assert (after.status, after.role) == (AccountStatus.APPROVED, Role.ADMIN)


def test_an_admin_cannot_change_their_own_access(access, admin):
    with pytest.raises(AccessChangeRefused):
        access.change_role(admin, admin.id, Role.USER)


def test_only_admins_can_change_access(access, container, clock):
    user = add_ldap_account(container, clock, Role.USER, username="uma")
    person = request_from(container, clock)

    with pytest.raises(AccessChangeRefused):
        access.approve(user, person.id, Role.ADMIN)

    assert reload(container, person).status is AccountStatus.PENDING


@pytest.mark.parametrize(
    ("status", "change"),
    [
        (AccountStatus.PENDING, lambda access, admin, target: access.disable(admin, target)),
        (AccountStatus.PENDING, lambda access, admin, target: access.change_role(admin, target, Role.ADMIN)),
        (AccountStatus.APPROVED, lambda access, admin, target: access.reject(admin, target)),
        (AccountStatus.APPROVED, lambda access, admin, target: access.re_enable(admin, target)),
        (AccountStatus.DISABLED, lambda access, admin, target: access.approve(admin, target, Role.USER)),
    ],
    ids=["disable-pending", "role-for-pending", "reject-approved", "re-enable-approved", "approve-disabled"],
)
def test_changes_that_do_not_fit_the_accounts_status_are_refused(access, admin, container, clock, status, change):
    person = add_ldap_account(container, clock, Role.USER if status is not AccountStatus.PENDING else None, status=status)

    with pytest.raises(AccessChangeRefused):
        change(access, admin, person.id)

    assert reload(container, person).status is status


def test_pending_requests_are_counted_and_listed(access, admin, container, clock):
    request_from(container, clock, "jdoe")
    request_from(container, clock, "jsmith")

    assert access.pending_count() == 2
    assert [a.username for a in access.accounts_with_status(AccountStatus.PENDING)] == ["jdoe", "jsmith"]


def test_every_access_change_is_audited(access, admin, container, clock):
    person = request_from(container, clock)

    access.approve(admin, person.id, Role.USER)
    access.change_role(admin, person.id, Role.ADMIN)
    access.disable(admin, person.id)
    access.re_enable(admin, person.id)
    other = request_from(container, clock, "jsmith")
    access.reject(admin, other.id)

    entries = list(reversed(container.audit.recent(limit=5)))
    assert [e.action for e in entries] == [
        "access_approved",
        "role_changed",
        "account_disabled",
        "account_re_enabled",
        "access_rejected",
    ]
    assert {e.actor_account_id for e in entries} == {admin.id}
    assert [e.target_id for e in entries] == [person.id] * 4 + [other.id]
    assert entries[1].details["from_role"] == "user" and entries[1].details["to_role"] == "admin"
