"""The dashboard (screen A): what the server is doing now and how exports have behaved, all read from SQLite."""

import html
import json
import re
from datetime import timedelta

import pytest

from conftest import GB, act_as, add_ldap_account, make_settings
from export_service.adapters.fakes.system_monitor import FakeSystemMonitor
from export_service.adapters.sqlite.http_metrics import SqliteHttpMetricsStore
from export_service.adapters.sqlite.jobs import SqliteJobRepository
from export_service.adapters.sqlite.ramp import SqliteRampTestRepository
from export_service.domain.accounts import Role
from export_service.domain.http_metrics import HttpMetric
from export_service.domain.jobs import JobEvent, JobKind, JobStage, JobStatus
from export_service.domain.ramp import RampStatus
from export_service.ports.jobs import MemorySampled, NewJob, StageReached, WorkerFailed, WorkerFinished, WorkerStarted
from export_service.ports.ramp import NewRampTest
from export_service.services.jobs import snapshot_of
from test_ramp_service import draft

MB = 1024**2
PERIOD = {"period": "2026-11"}


@pytest.fixture
def settings(var_dir):
    # conftest's clock starts at 16:00 on 17 December 2026 here, 09:00 UTC.
    return make_settings(var_dir, schedule_timezone="Asia/Bangkok", worker_max=4)


@pytest.fixture
def monitor():
    """16 GB of RAM, 6 GB of it available: 10 GB in use."""
    return FakeSystemMonitor(total=16 * GB, available=6 * GB)


@pytest.fixture
def admin(client, container, clock):
    return add_ldap_account(container, clock, Role.ADMIN, username="ana", display_name="Ana")


@pytest.fixture
def user(client, container, clock):
    return add_ldap_account(container, clock, Role.USER, username="jdoe", display_name="Jane Doe")


@pytest.fixture
def definition(container, admin):
    return container.definitions.create(admin, draft())


def text_of(fragment: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", fragment)).split())


def tile(page: str, name: str) -> str:
    """The text of one tile: its figure, then its caption. A tile holds no other div."""
    found = re.search(rf'<div class="tile" data-tile="{name}">(.*?)</div>', page, re.S)
    assert found, f"no {name} tile"
    return text_of(found.group(1))


def running_row(page: str, job_id: int) -> list[str] | None:
    found = re.search(rf'<tr data-running="{job_id}">(.*?)</tr>', page, re.S)
    return [text_of(cell) for cell in re.findall(r"<td[^>]*>(.*?)</td>", found.group(1), re.S)] if found else None


def started(job_runner, job_id: int) -> None:
    job_runner.emit(WorkerStarted(job_id, pid=1, running_jobs=1))


# Tiles ---------------------------------------------------------------------------------------------

def test_the_tiles_show_workers_ram_jobs_and_failures_today_and_free_disk(
        client, container, admin, definition, job_runner, clock, disk):
    yesterday = container.jobs.run_export(admin, definition.id, PERIOD)
    started(job_runner, yesterday.id)
    job_runner.emit(WorkerFailed(yesterday.id, JobStatus.FAILED_OOM, "MemoryError", "Out of memory."))
    clock.advance(timedelta(hours=9))  # 01:00 on 18 December in Bangkok, still 17 December in UTC

    running, failed, failed_too, queued = (container.jobs.run_export(admin, definition.id, PERIOD) for _ in range(4))
    for job in (running, failed, failed_too):
        started(job_runner, job.id)
    job_runner.emit(WorkerFailed(failed.id, JobStatus.FAILED_OOM, "MemoryError", "Out of memory."))
    job_runner.emit(WorkerFailed(failed_too.id, JobStatus.FAILED_ORACLE_LIMIT, "DatabaseError", "Cut."))
    disk.free = 123 * GB
    act_as(client, container, admin)

    page = client.get("/").text

    assert tile(page, "workers") == "1 / 4 workers busy"
    assert tile(page, "memory") == "10.0 GB / 16.0 GB server RAM in use"
    assert tile(page, "jobs-today") == "4 jobs today"
    assert tile(page, "failures-today") == "2 failed today 1 out of memory · 1 Oracle cut the session"
    assert tile(page, "disk") == "123.0 GB free on the output drive"
    assert disk.asked[-1] == container.paths.outputs_dir


def test_ramp_steps_and_skipped_runs_are_not_counted_as_jobs_or_failures_today(
        client, container, admin, definition, clock):
    ramp = add_ramp(container, admin, definition, clock, RampStatus.RUNNING)
    add_job(container, definition, clock, kind=JobKind.RAMP_STEP, status=JobStatus.FAILED_OOM, ramp=ramp, step=1)
    add_job(container, definition, clock, kind=JobKind.SCHEDULED, status=JobStatus.SKIPPED)
    add_job(container, definition, clock, kind=JobKind.SCHEDULED, status=JobStatus.FAILED_ERROR)
    act_as(client, container, admin)

    page = client.get("/").text

    assert tile(page, "jobs-today").startswith("1 jobs today")
    assert tile(page, "failures-today").startswith("1 failed today")


def test_the_failed_scheduled_runs_tile_counts_schedules_whose_last_run_failed(
        client, container, admin, definition, job_runner):
    container.schedules.save(admin, definition.id, True, "0 2 * * *", {"period": "{prev_month:%Y-%m}"})
    job = container.schedules.run_now(admin, definition.id)
    act_as(client, container, admin)
    assert tile(client.get("/").text, "failed-schedules") == "0 failed Scheduled Runs"

    started(job_runner, job.id)
    job_runner.emit(WorkerFailed(job.id, JobStatus.FAILED_OOM, "MemoryError", "Out of memory."))

    assert tile(client.get("/").text, "failed-schedules") == "1 failed Scheduled Runs"


def test_the_ceiling_tile_shows_each_definitions_last_measured_ceiling(
        client, container, admin, definition, clock):
    other = container.definitions.create(admin, draft(name="AR aging"))
    gone = container.definitions.create(admin, draft(name="Old one"))
    add_ramp(container, admin, definition, clock, RampStatus.CEILING_FOUND, last_pass=500_000, first_fail=750_000)
    clock.advance(timedelta(days=1))
    newest = add_ramp(container, admin, definition, clock, RampStatus.CEILING_FOUND, last_pass=1_000_000,
                      first_fail=1_500_000)
    clock.advance(timedelta(hours=1))
    add_ramp(container, admin, definition, clock, RampStatus.RUNNING)
    add_ramp(container, admin, definition, clock, RampStatus.INCONCLUSIVE)
    whole_table = add_ramp(container, admin, other, clock, RampStatus.TABLE_EXHAUSTED, last_pass=80_000)
    add_ramp(container, admin, gone, clock, RampStatus.CEILING_FOUND, last_pass=10, first_fail=20)
    container.definitions.delete(admin, gone.id)
    act_as(client, container, admin)

    page = client.get("/").text

    ceilings = tile(page, "ceilings")
    assert "GL 1M rows pass · 1.5M fail" in ceilings
    assert "AR aging 80k rows pass · whole table" in ceilings
    assert "Old one" not in ceilings and "500k" not in ceilings
    assert f'href="/ramp-tests/{newest.id}"' in page and f'href="/ramp-tests/{whole_table.id}"' in page


# Running now ---------------------------------------------------------------------------------------

def test_running_now_shows_who_started_each_job_its_stage_rows_ram_and_elapsed_time(
        client, container, admin, user, definition, job_runner, clock):
    mine = container.jobs.run_export(user, definition.id, PERIOD)
    started(job_runner, mine.id)
    job_runner.emit(MemorySampled(mine.id, 300 * MB))
    clock.advance(timedelta(seconds=1))
    job_runner.emit(StageReached(mine.id, JobStage.BUILDING_EXCEL, 250_000))
    job_runner.emit(MemorySampled(mine.id, 700 * MB))  # the latest sample is the one shown
    scheduled = add_job(container, definition, clock, kind=JobKind.SCHEDULED, status=JobStatus.RUNNING,
                        stage=JobStage.FETCHING)
    ramp = add_ramp(container, admin, definition, clock, RampStatus.RUNNING, steps=[100, 200, 300, 400, 500])
    step = add_job(container, definition, clock, kind=JobKind.RAMP_STEP, status=JobStatus.RUNNING,
                   stage=JobStage.BUILDING_JSON, ramp=ramp, step=2, memory=3 * GB, rows_done=200)
    narrowing = add_job(container, definition, clock, kind=JobKind.RAMP_STEP, status=JobStatus.RUNNING,
                        stage=JobStage.STARTING, ramp=ramp, step=7)
    clock.advance(timedelta(minutes=3, seconds=11))
    act_as(client, container, admin)

    page = client.get("/").text

    assert running_row(page, mine.id) == [str(mine.id), "GL", "Jane Doe", "Building Excel", "250,000", "700.0 MB",
                                          "3m 12s"]
    assert running_row(page, scheduled.id)[2:5] == ["Scheduler", "Fetching", "—"]
    assert running_row(page, step.id)[2:6] == ["Ramp step 2/5", "Building JSON", "200", "3.0 GB"]
    assert running_row(page, narrowing.id)[2] == "Ramp step 7 (narrowing)"


def test_running_now_counts_queued_jobs_and_drops_finished_ones(
        client, container, admin, definition, job_runner):
    running, done, queued = (container.jobs.run_export(admin, definition.id, PERIOD) for _ in range(3))
    started(job_runner, running.id)
    started(job_runner, done.id)
    job_runner.emit(WorkerFinished(done.id, peak_bytes=GB))
    act_as(client, container, admin)

    page = client.get("/").text

    assert running_row(page, running.id) is not None
    assert running_row(page, done.id) is None and running_row(page, queued.id) is None
    assert "1 more queued" in text_of(page)


def test_running_now_refreshes_by_itself(client, container, admin, definition, job_runner):
    act_as(client, container, admin)
    page = client.get("/").text
    assert 'hx-get="/dashboard/live"' in page and 'hx-trigger="every 2s"' in page
    assert "Nothing is running." in text_of(client.get("/dashboard/live").text)

    job = container.jobs.run_export(admin, definition.id, PERIOD)
    started(job_runner, job.id)

    live = client.get("/dashboard/live").text
    assert running_row(live, job.id) is not None
    assert tile(live, "workers") == "1 / 4 workers busy"


def test_everyone_sees_every_running_job_but_only_their_own_are_links(
        client, container, admin, user, definition, job_runner):
    mine = container.jobs.run_export(user, definition.id, PERIOD)
    theirs = container.jobs.run_export(admin, definition.id, PERIOD)
    for job in (mine, theirs):
        started(job_runner, job.id)
    act_as(client, container, user)

    page = client.get("/").text

    assert running_row(page, theirs.id)[2] == "Ana"
    assert f'href="/jobs/{mine.id}"' in page
    assert f'href="/jobs/{theirs.id}"' not in page


# Peak Memory chart ---------------------------------------------------------------------------------

def test_the_peak_memory_chart_has_a_bar_per_job_of_the_last_7_days_with_failures_in_red(
        client, container, admin, definition, job_runner, clock):
    old = finished_job(container, admin, definition, job_runner, peak=GB)
    clock.advance(timedelta(days=1, minutes=1))
    ok = finished_job(container, admin, definition, job_runner, peak=GB)
    failed = finished_job(container, admin, definition, job_runner, peak=3 * GB, failure=JobStatus.FAILED_OOM)
    cancelled = container.jobs.run_export(admin, definition.id, PERIOD)
    container.jobs.cancel(admin, cancelled.id)
    still_running = container.jobs.run_export(admin, definition.id, PERIOD)
    started(job_runner, still_running.id)
    clock.advance(timedelta(days=6))
    act_as(client, container, admin)

    page = client.get("/").text

    bars = {int(job): kind for kind, job in re.findall(r'<rect class="(bar(?: failed)?)" data-job="(\d+)"', page)}
    assert bars == {ok.id: "bar", failed.id: "bar failed"}, "the 8-day-old, cancelled and running Jobs have no bar"
    heights = {int(job): float(height) for job, height in
               re.findall(r'data-job="(\d+)" x="[\d.]+" y="[\d.]+" width="[\d.]+" height="([\d.]+)"', page)}
    assert heights[failed.id] == pytest.approx(3 * heights[ok.id], rel=0.01)
    assert f"Job {failed.id} · GL · 3.0 GB · Failed: out of memory" in page
    assert old.id not in bars


def test_chart_bars_link_only_to_jobs_the_viewer_may_open(client, container, admin, user, definition, job_runner):
    mine = finished_job(container, user, definition, job_runner, peak=GB)
    theirs = finished_job(container, admin, definition, job_runner, peak=GB)
    act_as(client, container, user)

    page = client.get("/").text

    assert f'<a href="/jobs/{mine.id}"><rect' in page
    assert f'data-job="{theirs.id}"' in page and f'href="/jobs/{theirs.id}"' not in page


def test_without_finished_jobs_the_chart_says_so(client, container, admin):
    act_as(client, container, admin)

    assert "No finished Jobs in the last 7 days." in text_of(client.get("/").text)


# HTTP panel for Admins -----------------------------------------------------------------------------

def test_admins_see_http_errors_and_the_slowest_routes_of_the_last_24_hours(client, container, admin, clock):
    now = clock.now().replace(second=0, microsecond=0)
    SqliteHttpMetricsStore(container.database).add([
        HttpMetric(now - timedelta(hours=1), "/api/jobs", "POST", "5xx", 2, 900.0, 600.0),
        HttpMetric(now - timedelta(hours=1), "/api/jobs", "POST", "4xx", 3, 30.0, 12.0),
        HttpMetric(now - timedelta(hours=1), "/api/jobs", "POST", "2xx", 5, 500.0, 700.0),
        HttpMetric(now - timedelta(hours=2), "/jobs/{job_id:int}", "GET", "2xx", 4, 4000.0, 2500.0),
        HttpMetric(now - timedelta(hours=2), "/health/live", "GET", "2xx", 10, 50.0, 900.0),
        HttpMetric(now - timedelta(hours=30), "/old", "GET", "5xx", 9, 90000.0, 50000.0),
    ])
    act_as(client, container, admin)

    page = client.get("/").text
    panel = re.search(r'<section class="card" data-panel="http">(.*?)</section>', page, re.S).group(1)
    errors = [text_of(row) for row in re.findall(r'<tr data-errors>(.*?)</tr>', panel, re.S)]
    slow = [text_of(row) for row in re.findall(r'<tr data-slow>(.*?)</tr>', panel, re.S)]

    assert errors == ["POST /api/jobs 10 3 2"]
    assert slow[:3] == ["GET /jobs/{job_id:int} 4 1,000 ms 2,500 ms", "POST /api/jobs 10 143 ms 700 ms",
                        "GET /health/live 10 5 ms 900 ms"], "slowest on average first, each with its slowest request"
    assert "/old" not in panel


def test_users_do_not_see_the_http_panel(client, container, user):
    act_as(client, container, user)

    assert 'data-panel="http"' not in client.get("/").text


# Helpers -------------------------------------------------------------------------------------------

def add_job(container, definition, clock, kind, status, stage=None, ramp=None, step=None, memory=None, rows_done=None):
    """A Job written straight to the Job Log, as another process would."""
    job_log = SqliteJobRepository(container.database)
    job = job_log.add(NewJob(kind=kind, definition_id=definition.id,
                             snapshot_json=json.dumps(snapshot_of(definition).to_dict()),
                             params_json=json.dumps(PERIOD), requested_by=None, queued_at=clock.now(),
                             ramp_test_id=ramp.id if ramp else None, ramp_step_no=step, status=status,
                             finished_at=clock.now() if status.is_finished else None))
    if status is JobStatus.RUNNING:
        job_log.update(job.id, started_at=clock.now(), stage=stage)
    if memory is not None:
        job_log.add_event(JobEvent(job_id=job.id, ts=clock.now(), stage=stage, message=None, rss_bytes=memory,
                                   rows_done=rows_done))
    return job


def add_ramp(container, admin, definition, clock, status, steps=(100, 200), last_pass=None, first_fail=None):
    ramps = SqliteRampTestRepository(container.database)
    ramp = ramps.add(NewRampTest(definition_id=definition.id, snapshot=snapshot_of(definition), params=PERIOD,
                                 steps=list(steps), memory_cap_bytes=8 * GB, narrow_down=False, fetch_method="pandas",
                                 created_by=admin.id, started_at=clock.now(), is_demo=False))
    if status.is_finished:
        ramps.update(ramp.id, status=status, finished_at=clock.now(), last_pass_rows=last_pass,
                     first_fail_rows=first_fail, outcome_text="")
    else:
        ramps.update(ramp.id, status=status)
    return ramp


def finished_job(container, admin, definition, job_runner, peak, failure=None):
    job = container.jobs.run_export(admin, definition.id, PERIOD)
    started(job_runner, job.id)
    if failure:
        job_runner.emit(WorkerFailed(job.id, failure, "MemoryError", "Out of memory.", peak_bytes=peak))
    else:
        job_runner.emit(WorkerFinished(job.id, peak_bytes=peak))
    return job
