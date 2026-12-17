import pytest


def test_liveness_check_answers_ok(client):
    response = client.get("/health/live")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_each_response_gets_its_own_request_id(client):
    first = client.get("/health/live").headers.get("X-Request-ID")
    second = client.get("/health/live").headers.get("X-Request-ID")

    assert first
    assert second
    assert first != second


def test_callers_request_id_is_passed_back(client):
    response = client.get("/health/live", headers={"X-Request-ID": "trace-42.a_b"})

    assert response.headers["X-Request-ID"] == "trace-42.a_b"


@pytest.mark.parametrize("unsafe", ["x" * 129, "id with spaces", '"},{"level":"CRITICAL'])
def test_unsafe_request_id_is_replaced(client, unsafe):
    returned = client.get("/health/live", headers={"X-Request-ID": unsafe}).headers["X-Request-ID"]

    assert returned
    assert returned != unsafe
