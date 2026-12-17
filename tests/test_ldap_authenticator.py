"""The LDAP adapter against ldap3's in-memory directory, and a local TLS server for certificate checks.
Real servers are checked by hand (docs/manual-checks.md)."""

import socket
import ssl
import threading
from pathlib import Path

import pytest
from ldap3 import MOCK_SYNC, OFFLINE_AD_2012_R2, Connection, Server

from export_service.adapters.ldap.authenticator import LdapAuthenticator, LdapConfig
from export_service.ports.directory import DirectoryPerson, DirectoryUnavailable

PEOPLE = "ou=people,dc=corp"
SERVICE_DN = f"cn=svc,{PEOPLE}"


@pytest.fixture
def server():
    server = Server("mock", get_info=OFFLINE_AD_2012_R2)
    seed = Connection(server, user=SERVICE_DN, password="svc-pass", client_strategy=MOCK_SYNC)
    seed.strategy.add_entry(SERVICE_DN, {"userPassword": "svc-pass", "sAMAccountName": "svc", "objectClass": "person"})
    seed.strategy.add_entry(
        f"cn=jdoe,{PEOPLE}",
        {"objectClass": "person", "userPassword": "jdoe-pass", "sAMAccountName": "jdoe", "displayName": "Jane Doe", "mail": "jane@corp.example"},
    )
    seed.strategy.add_entry(f"cn=jsmith,{PEOPLE}", {"userPassword": "jsmith-pass", "sAMAccountName": "jsmith", "objectClass": "person"})
    return server


def direct_bind(server):
    config = LdapConfig(url="ldap://mock", user_dn_template=f"cn={{username}},{PEOPLE}")
    return LdapAuthenticator(config, server=server, client_strategy=MOCK_SYNC)


def search_then_bind(server, bind_password="svc-pass"):
    config = LdapConfig(
        url="ldap://mock",
        bind_dn=SERVICE_DN,
        bind_password=bind_password,
        base_dn="dc=corp",
        user_filter="(sAMAccountName={username})",
    )
    return LdapAuthenticator(config, server=server, client_strategy=MOCK_SYNC)


BOTH_WAYS = pytest.mark.parametrize("make", [direct_bind, search_then_bind], ids=["direct-bind", "search-then-bind"])


@BOTH_WAYS
def test_the_right_password_returns_who_the_person_is(server, make):
    person = make(server).authenticate("jdoe", "jdoe-pass")

    assert person == DirectoryPerson(username="jdoe", display_name="Jane Doe", email="jane@corp.example")


@BOTH_WAYS
def test_a_person_without_name_or_email_still_logs_in(server, make):
    assert make(server).authenticate("jsmith", "jsmith-pass") == DirectoryPerson("jsmith", None, None)


@BOTH_WAYS
@pytest.mark.parametrize(
    ("username", "password"),
    [("jdoe", "wrong-pass"), ("nobody", "jdoe-pass"), ("jdoe", ""), ("", "jdoe-pass")],
    ids=["wrong-password", "unknown-person", "empty-password", "empty-username"],
)
def test_bad_credentials_are_refused(server, make, username, password):
    assert make(server).authenticate(username, password) is None


def test_a_wildcard_username_matches_nobody(server):
    # Unescaped, "jd*" would find jdoe and log in under a made-up username with jdoe's password.
    assert search_then_bind(server).authenticate("jd*", "jdoe-pass") is None


def test_a_service_account_that_cannot_bind_is_reported_as_unavailable(server):
    with pytest.raises(DirectoryUnavailable):
        search_then_bind(server, bind_password="wrong").authenticate("jdoe", "jdoe-pass")


def test_an_unreachable_server_is_reported_as_unavailable():
    config = LdapConfig(url="ldap://127.0.0.1:1", user_dn_template=f"cn={{username}},{PEOPLE}", timeout_seconds=1)
    authenticator = LdapAuthenticator(config, connect_attempts=1)

    with pytest.raises(DirectoryUnavailable):
        authenticator.authenticate("jdoe", "jdoe-pass")


def test_the_readiness_check_connects_without_logging_in(server):
    direct_bind(server).check()


def test_the_readiness_check_reports_an_unreachable_server():
    config = LdapConfig(url="ldap://127.0.0.1:1", user_dn_template=f"cn={{username}},{PEOPLE}", timeout_seconds=1)

    with pytest.raises(DirectoryUnavailable):
        LdapAuthenticator(config).check()


DATA = Path(__file__).parent / "data"


@pytest.fixture
def tls_server():
    """A local server that completes a TLS handshake with a self-signed certificate, then hangs up."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(DATA / "test-only-localhost.crt", DATA / "test-only-localhost.key")
    # Both IPv4 and IPv6, since "localhost" may resolve to either.
    listener = socket.create_server(("::", 0), family=socket.AF_INET6, dualstack_ipv6=True)
    listener.settimeout(5)

    def serve():
        while True:
            try:
                connection, _ = listener.accept()
            except OSError:
                return
            try:
                with context.wrap_socket(connection, server_side=True):
                    pass
            except (ssl.SSLError, OSError):
                pass

    threading.Thread(target=serve, daemon=True).start()
    yield f"ldaps://localhost:{listener.getsockname()[1]}"
    listener.close()


def test_ldaps_refuses_a_server_certificate_it_cannot_verify(tls_server):
    config = LdapConfig(url=tls_server, user_dn_template=f"cn={{username}},{PEOPLE}", timeout_seconds=2)

    with pytest.raises(DirectoryUnavailable):
        LdapAuthenticator(config, connect_attempts=1).check()


def test_ldaps_trusts_a_server_signed_by_the_configured_ca(tls_server):
    config = LdapConfig(url=tls_server, user_dn_template=f"cn={{username}},{PEOPLE}", timeout_seconds=2,
                        ca_certs_file=str(DATA / "test-only-localhost.crt"))

    LdapAuthenticator(config, connect_attempts=1).check()
