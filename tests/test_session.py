from datetime import timedelta

from conftest import NEW_PASSWORD, log_in, make_settings
from fastapi.testclient import TestClient

from export_service.main import create_app


def logged_in(client):
    log_in(client)
    client.post(
        "/change-password",
        data={"new_password": NEW_PASSWORD, "confirm_password": NEW_PASSWORD},
        follow_redirects=False,
    )
    return client


def goes_to_login(client):
    response = client.get("/", follow_redirects=False)
    return response.status_code == 303 and response.headers["location"] == "/login"


def test_logout_ends_the_session(client):
    logged_in(client)

    response = client.post("/logout", follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == "/login"
    assert goes_to_login(client)


def test_session_lasts_its_lifetime_and_no_longer(client, clock):
    logged_in(client)  # default lifetime: 480 minutes

    clock.advance(timedelta(minutes=479))
    assert client.get("/", follow_redirects=False).status_code == 200

    clock.advance(timedelta(minutes=1))
    assert goes_to_login(client)


def test_a_tampered_session_cookie_is_ignored(client):
    logged_in(client)
    payload, signature = client.cookies["session"].split(".", 1)
    tampered_payload = payload[:-1] + ("A" if payload[-1] != "A" else "B")
    client.cookies.clear()
    client.cookies.set("session", f"{tampered_payload}.{signature}")

    assert goes_to_login(client)


def test_session_cookie_is_http_only_and_same_site_lax(client):
    set_cookie = log_in(client).headers["set-cookie"].lower()

    assert "httponly" in set_cookie
    assert "samesite=lax" in set_cookie
    assert "secure" not in set_cookie.replace("samesite", "")


def test_session_cookie_is_secure_when_configured(var_dir):
    with TestClient(create_app(make_settings(var_dir, session_cookie_secure=True))) as client:
        set_cookie = log_in(client).headers["set-cookie"].lower()

    assert "; secure" in set_cookie
