"""Per-route request metrics in SQLite, and the daily cleanup of old metrics and Job events."""

import json
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from conftest import add_ldap_account
from export_service.domain.accounts import Role
from test_ramp_service import draft

from export_service.adapters.sqlite.http_metrics import SqliteHttpMetricsStore
from export_service.adapters.sqlite.jobs import SqliteJobRepository
from export_service.domain.http_metrics import HttpMetric, MinuteTotals
from export_service.domain.jobs import JobEvent, JobKind
from export_service.main import create_app
from export_service.ports.jobs import NewJob
from export_service.services.jobs import snapshot_of


def metrics(container):
    container.http_metrics.flush()
    return {(m.route, m.method, m.status_class): m for m in container.http_metrics.since(datetime(2000, 1, 1, tzinfo=UTC))}


def test_each_request_is_counted_per_minute_route_method_and_status_class(client, container, clock):
    clock.advance(timedelta(seconds=37))  # mid-minute: the row is for the minute it started
    for _ in range(3):
        client.get("/health/live")
    client.get("/jobs/12345")  # a route with a path parameter; redirected to login
    client.post("/login", data={"username": "nobody", "password": "wrong"})

    found = metrics(container)

    live = found[("/health/live", "GET", "2xx")]
    assert live.count == 3
    assert live.minute == clock.now().replace(second=0, microsecond=0)
    assert live.total_ms >= live.max_ms >= 0
    assert found[("/jobs/{job_id:int}", "GET", "3xx")].count == 1, "the route, not the path"
    assert found[("/login", "POST", "4xx")].count == 1, "a refused login is a 401"


def test_a_new_minute_starts_a_new_row(client, container, clock):
    client.get("/health/live")
    clock.advance(timedelta(minutes=1))
    client.get("/health/live")
    container.http_metrics.flush()

    rows = [m for m in container.http_metrics.since(datetime(2000, 1, 1, tzinfo=UTC)) if m.route == "/health/live"]

    assert [m.count for m in rows] == [1, 1]
    assert rows[1].minute - rows[0].minute == timedelta(minutes=1)


def test_flushing_twice_adds_to_the_same_minute(client, container):
    client.get("/health/live")
    container.http_metrics.flush()
    client.get("/health/live")

    assert metrics(container)[("/health/live", "GET", "2xx")].count == 2


def test_paths_no_route_matches_are_counted_together(client, container):
    client.get("/no/such/page")
    client.get("/another/missing")

    assert metrics(container)[("(unmatched)", "GET", "4xx")].count == 2


def test_unexpected_errors_are_counted_as_5xx(settings, container):
    app = create_app(settings, container)

    @app.get("/boom")
    def boom():
        raise RuntimeError("kaboom")

    with TestClient(app, raise_server_exceptions=False) as client:
        client.get("/boom")

    assert metrics(container)[("/boom", "GET", "5xx")].count == 1


def test_metrics_still_in_memory_are_written_at_shutdown(settings, container):
    with TestClient(create_app(settings, container)) as client:
        client.get("/health/live")

    rows = container.http_metrics.since(datetime(2000, 1, 1, tzinfo=UTC))
    assert [(m.route, m.count) for m in rows] == [("/health/live", 1)]


# Retention -----------------------------------------------------------------------------------------

def old_and_new_rows(container, clock):
    """An http_metrics row and a Job event from 31 days ago, and one of each from 29 days ago. Returns the Job."""
    admin = add_ldap_account(container, clock, Role.ADMIN, username="ana")
    definition = container.definitions.create(admin, draft())
    job_log = SqliteJobRepository(container.database)
    job = job_log.add(NewJob(kind=JobKind.EXPORT, definition_id=definition.id,
                             snapshot_json=json.dumps(snapshot_of(definition).to_dict()), params_json="{}",
                             requested_by=None, queued_at=clock.now())).id
    for days in (31, 29):
        at = clock.now() - timedelta(days=days)
        SqliteHttpMetricsStore(container.database).add(
            [HttpMetric(at.replace(second=0, microsecond=0), "/x", "GET", "2xx", 1, 5.0, 5.0)])
        job_log.add_event(JobEvent(job_id=job, ts=at, stage=None, message=f"{days} days ago",
                                   rss_bytes=None, rows_done=None))
    return job


def test_old_metrics_and_job_events_are_deleted_and_the_rest_kept(client, container, clock):
    job = old_and_new_rows(container, clock)

    container.housekeeping.tick()

    assert [m.minute.date() for m in container.http_metrics.since(datetime(2000, 1, 1, tzinfo=UTC))] == [
        (clock.now() - timedelta(days=29)).date()]
    assert [event.message for event in container.jobs.events(job)] == ["29 days ago"]
    assert SqliteJobRepository(container.database).get(job) is not None, "the Job itself is kept"


def test_the_cleanup_runs_once_a_day(client, container, clock):
    container.housekeeping.tick()
    job = old_and_new_rows(container, clock)

    clock.advance(timedelta(hours=23))
    container.housekeeping.tick()
    assert len(container.jobs.events(job)) == 2, "not again within the day"

    clock.advance(timedelta(hours=1))
    container.housekeeping.tick()
    assert [event.message for event in container.jobs.events(job)] == ["29 days ago"]


def test_totals_keep_the_count_the_sum_and_the_slowest_request(client, container, clock):
    minute = clock.now().replace(second=0, microsecond=0)
    totals = MinuteTotals()
    for ms in (5.0, 9.0, 3.0):
        totals.add(clock.now(), "/x", "GET", 204, ms)
    [counted] = totals.drain()
    assert (counted.count, counted.total_ms, counted.max_ms, counted.status_class) == (3, 17.0, 9.0, "2xx")
    assert totals.drain() == [], "drained totals are forgotten"

    store = SqliteHttpMetricsStore(container.database)
    store.add([counted])
    store.add([HttpMetric(minute, "/x", "GET", "2xx", 1, 2.0, 2.0)])
    [merged] = [m for m in store.since(minute) if m.route == "/x"]
    assert (merged.count, merged.total_ms, merged.max_ms) == (4, 19.0, 9.0)
