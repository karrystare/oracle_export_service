"""Errors come back in one shape, JSON for /api and a page for HTML, and both carry the request ID."""

import logging

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from conftest import act_as, add_ldap_account
from export_service.domain.accounts import Role
from export_service.main import create_app


@pytest.fixture
def app(settings, container):
    app = create_app(settings, container)

    @app.get("/boom")
    def boom():
        raise RuntimeError("kaboom: secret detail")

    @app.get("/api/boom")
    def api_boom():
        raise RuntimeError("kaboom: secret detail")

    @app.get("/api/teapot")
    def api_teapot():
        raise HTTPException(418, "I'm a teapot.")

    @app.get("/needs-a-number")
    def needs_a_number(n: int):
        return {"n": n}

    @app.get("/api/needs-a-number")
    def api_needs_a_number(n: int):
        return {"n": n}

    return app


@pytest.fixture
def quiet_client(app):
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client


def test_an_unexpected_page_error_shows_an_error_page_with_the_request_id(quiet_client, caplog):
    with caplog.at_level(logging.ERROR, logger="export_service"):
        response = quiet_client.get("/boom", headers={"X-Request-ID": "req-page-1"})

    assert response.status_code == 500
    assert response.headers["content-type"].startswith("text/html")
    assert response.headers["X-Request-ID"] == "req-page-1"
    assert "req-page-1" in response.text
    assert "secret detail" not in response.text, "internals stay in the log"
    [record] = [r for r in caplog.records if r.getMessage() == "unhandled error"]
    assert record.exc_info is not None and "kaboom" in str(record.exc_info[1]), "logged with its stack trace"
    assert record.request_id == "req-page-1"


def test_an_unexpected_api_error_returns_json_with_the_request_id(quiet_client):
    response = quiet_client.get("/api/boom", headers={"X-Request-ID": "req-api-1"})

    assert response.status_code == 500
    assert response.json() == {"detail": "Something went wrong on the server.", "request_id": "req-api-1"}
    assert response.headers["X-Request-ID"] == "req-api-1"


def test_api_errors_raised_on_purpose_keep_their_status_and_message(quiet_client):
    response = quiet_client.get("/api/teapot", headers={"X-Request-ID": "req-api-2"})

    assert response.status_code == 418
    assert response.json() == {"detail": "I'm a teapot.", "request_id": "req-api-2"}


def test_an_unknown_api_path_is_a_json_404(quiet_client):
    response = quiet_client.get("/api/nothing-here", headers={"X-Request-ID": "req-api-3"})

    assert response.status_code == 404
    assert response.json()["request_id"] == "req-api-3"


def test_page_errors_raised_on_purpose_show_the_error_page(client, container, clock):
    act_as(client, container, add_ldap_account(container, clock, Role.ADMIN, username="ana"))

    response = client.get("/definitions/999999/edit", headers={"X-Request-ID": "req-page-2"})

    assert response.status_code == 404
    assert response.headers["content-type"].startswith("text/html")
    assert "req-page-2" in response.text
    assert "Not found" in response.text


def test_an_unknown_page_is_an_html_404(client):
    response = client.get("/no/such/page", headers={"X-Request-ID": "req-page-3"})

    assert response.status_code == 404
    assert response.headers["content-type"].startswith("text/html")
    assert "req-page-3" in response.text


def test_a_request_that_fails_validation_gets_the_same_shape(quiet_client):
    page = quiet_client.get("/needs-a-number?n=lots", headers={"X-Request-ID": "req-422"})
    api = quiet_client.get("/api/needs-a-number?n=lots", headers={"X-Request-ID": "req-422-api"})

    assert (page.status_code, api.status_code) == (422, 422)
    assert page.headers["content-type"].startswith("text/html") and "req-422" in page.text
    assert api.json()["request_id"] == "req-422-api"
    assert api.json()["detail"][0]["loc"] == ["query", "n"], "the API says which field"


def test_a_wrong_method_keeps_its_allow_header(quiet_client):
    response = quiet_client.post("/health/live")

    assert response.status_code == 405
    assert response.headers["allow"] == "GET"
