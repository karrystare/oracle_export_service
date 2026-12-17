from conftest import INITIAL_PASSWORD, LOCAL_ADMIN


def test_local_admin_password_is_stored_only_as_an_argon2_hash(client, container):
    admin = container.accounts.get_by_username(LOCAL_ADMIN)

    assert admin is not None
    assert admin.password_hash.startswith("$argon2id$")
    assert INITIAL_PASSWORD not in admin.password_hash


def test_usernames_match_whatever_their_case(client, container):
    assert container.accounts.get_by_username(LOCAL_ADMIN.upper()) is not None
