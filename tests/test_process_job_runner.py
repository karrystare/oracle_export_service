"""The process job runner: each Job in a fresh child process, never more than WORKER_MAX at once."""

import json
import os
import threading
import time
from dataclasses import replace

import psutil
import pytest

from conftest import make_template
from export_service.adapters.runtime.process_runner import ProcessJobRunner
from export_service.adapters.runtime.system_monitor import PsutilSystemMonitor
from export_service.domain.jobs import DefinitionSnapshot, ExportRequest, JobStage, JobStatus, OutputKind
from export_service.ports.jobs import MemorySampled, OutputBuilt, StageReached, WorkerFailed, WorkerFinished, WorkerStarted
from export_service.ports.system import ProcessMemory
from export_service.worker.config import WorkerConfig
from export_service.worker.main import run_in_child

WAIT_SECONDS = 60
MB = 1024 * 1024


def snapshot(**changes) -> DefinitionSnapshot:
    values = dict(
        definition_id=1, name="Monthly sales", connection_name="DWH", sql_text="select * from sales",
        output_xlsx=True, output_json=True, template_filename="sales.xlsx", template_sha256="abc",
        target_sheet="Data", start_cell="A2", write_headers=False, rows_per_sheet=1_000_000,
    )
    values.update(changes)
    return DefinitionSnapshot(**values)


class Events:
    """Collects events from runner threads and lets the test wait for each Job to end."""

    def __init__(self):
        self.items = []
        self._ended = {}
        self._lock = threading.Lock()

    def __call__(self, event):
        with self._lock:
            self.items.append(event)
        if isinstance(event, WorkerFinished | WorkerFailed):
            self._ended.setdefault(event.job_id, threading.Event()).set()

    def wait_for(self, *job_ids):
        for job_id in job_ids:
            with self._lock:
                ended = self._ended.setdefault(job_id, threading.Event())
            assert ended.wait(WAIT_SECONDS), f"job {job_id} did not end"

    def of(self, kind, job_id=None):
        return [e for e in self.items if isinstance(e, kind) and (job_id is None or e.job_id == job_id)]


@pytest.fixture
def make_runner():
    runners = []

    def make(max_workers=2, rows=5, monitor=None, job_objects=True, job_max_seconds=600, min_free_memory=0):
        config = WorkerConfig(data_source="fake", fake_rows=rows, fake_columns=4)
        runner = ProcessJobRunner(
            target=run_in_child,
            config_for=lambda connection: config,
            max_workers=max_workers,
            monitor=monitor or PsutilSystemMonitor(),
            watchdog_interval=0.1,
            job_max_seconds=job_max_seconds,
            min_free_memory=min_free_memory,
            job_objects=job_objects,
        )
        runners.append(runner)
        return runner

    yield make
    for runner in runners:
        runner.stop()


def fake_job(job_id, *hints, cap=None):
    """A JSON-only Job whose fake rows come after the given hints, like "hold 800MB" or "sleep 30"."""
    sql = "select * from sales\n" + "\n".join(f"-- fake: {hint}" for hint in hints)
    return ExportRequest(job_id, snapshot(sql_text=sql, output_xlsx=False), {}, None, memory_cap_bytes=cap)


def started(events, job_id):
    return [event for event in events.of(WorkerStarted, job_id)]


def fetching(events, job_id):
    return [event for event in events.of(StageReached, job_id) if event.stage == JobStage.FETCHING]


def test_a_job_runs_in_a_fresh_child_process_and_sends_its_outputs_back(make_runner):
    events = Events()
    runner = make_runner()
    runner.start(events)

    runner.submit(ExportRequest(1, snapshot(), {}, make_template()))
    events.wait_for(1)

    [started] = events.of(WorkerStarted)
    assert started.pid != os.getpid()
    assert isinstance(events.items[-1], WorkerFinished)
    built = {event.kind: event for event in events.of(OutputBuilt)}
    assert built[OutputKind.XLSX].data[:2] == b"PK"
    assert len(json.loads(built[OutputKind.JSON].data)) == 5


def test_every_job_gets_its_own_process_and_no_more_than_worker_max_run_at_once(make_runner):
    events = Events()
    runner = make_runner(max_workers=2)
    runner.start(events)

    for job_id in (1, 2, 3):
        runner.submit(ExportRequest(job_id, snapshot(output_xlsx=False), {}, None))
    events.wait_for(1, 2, 3)

    started = events.of(WorkerStarted)
    assert sorted(event.job_id for event in started) == [1, 2, 3]
    assert len({event.pid for event in started}) == 3
    assert max(event.running_jobs for event in started) == 2
    assert len(events.of(WorkerFinished)) == 3


def test_an_error_in_the_worker_comes_back_as_a_failed_job(make_runner):
    events = Events()
    runner = make_runner()
    runner.start(events)

    runner.submit(ExportRequest(1, snapshot(target_sheet="Gone"), {}, make_template()))
    events.wait_for(1)

    [failed] = events.of(WorkerFailed)
    assert (failed.status, failed.error_type) == (JobStatus.FAILED_ERROR, "KeyError")


def test_the_watchdog_kills_a_worker_over_its_memory_cap(make_runner):
    events = Events()
    runner = make_runner(job_objects=False)
    runner.start(events)

    runner.submit(fake_job(1, "hold 800MB", "sleep 60", cap=400 * MB))
    events.wait_for(1)

    [failed] = events.of(WorkerFailed)
    assert (failed.status, failed.error_type) == (JobStatus.FAILED_OOM, "MemoryCapExceeded")
    assert "400.0 MB" in failed.message
    assert max(sample.private_bytes for sample in events.of(MemorySampled, 1)) > 400 * MB


def test_the_job_object_stops_a_worker_at_its_cap_with_a_memory_error(make_runner):
    events = Events()
    runner = make_runner(job_objects=True)
    runner.start(events)

    runner.submit(fake_job(1, "hold 1500MB", "sleep 60", cap=500 * MB))
    events.wait_for(1)

    [failed] = events.of(WorkerFailed)
    assert (failed.status, failed.error_type) == (JobStatus.FAILED_OOM, "MemoryError")


def test_a_memory_error_in_the_worker_fails_the_job_as_out_of_memory(make_runner):
    events = Events()
    runner = make_runner()
    runner.start(events)

    runner.submit(fake_job(1, "memory_error"))
    events.wait_for(1)

    [failed] = events.of(WorkerFailed)
    assert (failed.status, failed.error_type) == (JobStatus.FAILED_OOM, "MemoryError")


def test_a_worker_that_dies_without_reporting_is_failed_killed(make_runner):
    events = Events()
    runner = make_runner()
    runner.start(events)

    runner.submit(fake_job(1, "exit 3"))
    events.wait_for(1)

    [failed] = events.of(WorkerFailed)
    assert failed.status == JobStatus.FAILED_KILLED
    assert "ended unexpectedly" in failed.message and "exit code 3" in failed.message


def test_a_job_that_runs_too_long_is_killed(make_runner):
    events = Events()
    runner = make_runner(job_max_seconds=1)
    runner.start(events)

    runner.submit(fake_job(1, "sleep 60"))
    events.wait_for(1)

    [failed] = events.of(WorkerFailed)
    assert failed.status == JobStatus.FAILED_TIMEOUT


def test_cancelling_drops_a_queued_job_and_kills_a_running_one(make_runner):
    events = Events()
    runner = make_runner(max_workers=1)
    runner.start(events)
    runner.submit(fake_job(1, "sleep 60"))
    runner.submit(fake_job(2))
    wait_until(lambda: started(events, 1))

    assert runner.cancel(2)
    assert runner.cancel(1)
    events.wait_for(1, 2)

    assert {event.job_id: event.status for event in events.of(WorkerFailed)} == {
        1: JobStatus.CANCELLED,
        2: JobStatus.CANCELLED,
    }
    assert not started(events, 2), "a cancelled queued Job never starts"
    assert not runner.cancel(1), "an ended Job can't be cancelled again"


class LowMemoryMonitor(PsutilSystemMonitor):
    def __init__(self):
        self.available = 100 * MB

    def available_memory(self):
        return self.available


def test_a_job_waits_while_the_server_is_short_of_free_memory(make_runner):
    events = Events()
    monitor = LowMemoryMonitor()
    runner = make_runner(monitor=monitor, min_free_memory=1024 * MB)
    runner.start(events)

    runner.submit(fake_job(1))
    time.sleep(1.5)
    assert not events.items, "still queued"

    monitor.available = 8 * 1024 * MB
    events.wait_for(1)
    assert isinstance(events.items[-1], WorkerFinished)


def test_shutdown_lets_running_jobs_finish_within_the_grace_then_fails_the_rest(make_runner):
    events = Events()
    runner = make_runner(max_workers=2)
    runner.start(events)
    runner.submit(fake_job(1, "sleep 2"))
    runner.submit(fake_job(2, "sleep 60"))
    runner.submit(fake_job(3))
    # Both Workers are past their start-up and into the fetch.
    wait_until(lambda: fetching(events, 1) and fetching(events, 2))

    runner.stop(grace_seconds=10)

    outcomes = {e.job_id: e for e in events.items if isinstance(e, WorkerFinished | WorkerFailed)}
    assert isinstance(outcomes[1], WorkerFinished)
    assert outcomes[2].status == JobStatus.FAILED_SHUTDOWN
    assert outcomes[3].status == JobStatus.FAILED_SHUTDOWN
    assert not started(events, 3)


def test_a_worker_reports_the_server_memory_at_start_and_its_own_peak(make_runner):
    events = Events()
    runner = make_runner()
    runner.start(events)

    runner.submit(fake_job(1, "hold 200MB", "sleep 1"))
    events.wait_for(1)

    [start] = events.of(WorkerStarted)
    assert start.host_total_mem > start.host_avail_mem > 0
    [finished] = events.of(WorkerFinished)
    assert finished.peak_bytes > 200 * MB
    # The Worker's own footprint stays small, so Peak Memory is mostly the export itself.
    assert finished.peak_bytes < 200 * MB + 300 * MB
    assert events.of(MemorySampled, 1)


def wait_until(condition, seconds=WAIT_SECONDS):
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.05)


def test_a_job_ends_only_once_its_worker_has_gone_so_the_next_one_starts_alone(make_runner):
    """A Ramp Step queues the next step the moment one ends: that step must find the server to itself."""
    runner = make_runner(max_workers=2)
    events = Events()
    worker_alive_at_end = []

    def on_event(event):
        events(event)
        if isinstance(event, WorkerFinished) and event.job_id == 1:
            [first] = started(events, 1)
            worker_alive_at_end.append(psutil.pid_exists(first.pid) and psutil.Process(first.pid).status() != "zombie")
            runner.submit(fake_job(2))

    runner.start(on_event)
    runner.submit(fake_job(1))
    events.wait_for(1, 2)

    assert worker_alive_at_end == [False]
    [second] = started(events, 2)
    assert second.running_jobs == 1, "no other Job was running when it started"


def ramp_step(job_id, *hints):
    return replace(fake_job(job_id, *hints), exclusive=True)


def ended_before_started(events, first, second):
    """True if Job `first` ended before Job `second` started."""
    order = [(type(event), event.job_id) for event in events.items
             if isinstance(event, WorkerStarted | WorkerFinished | WorkerFailed)]
    ended = next(i for i, (kind, job_id) in enumerate(order) if job_id == first and kind is not WorkerStarted)
    begun = next(i for i, (kind, job_id) in enumerate(order) if job_id == second and kind is WorkerStarted)
    return ended < begun


def test_a_ramp_step_waits_for_an_idle_server_and_holds_back_jobs_queued_after_it(make_runner):
    runner = make_runner(max_workers=4)
    events = Events()
    runner.start(events)

    runner.submit(fake_job(1, "sleep 2"))
    wait_until(lambda: started(events, 1))
    runner.submit(ramp_step(2))
    runner.submit(fake_job(3))
    events.wait_for(1, 2, 3)

    assert ended_before_started(events, 1, 2), "the step waited for the running Job"
    assert ended_before_started(events, 2, 3), "the Job queued after the step waited for it"
    [step] = started(events, 2)
    assert step.running_jobs == 1, "the step ran alone"


def test_jobs_queued_during_a_step_run_before_the_next_step(make_runner):
    runner = make_runner(max_workers=4)
    events = Events()

    def on_event(event):
        events(event)
        if isinstance(event, WorkerFinished) and event.job_id == 1:
            runner.submit(ramp_step(3))  # the Ramp Test queues its next step as one ends

    runner.start(on_event)
    runner.submit(ramp_step(1, "sleep 1"))
    wait_until(lambda: started(events, 1))
    runner.submit(fake_job(2, "sleep 1"))  # an Export queued during the step
    events.wait_for(1, 2, 3)

    assert ended_before_started(events, 1, 2), "the Export waited for the step"
    assert ended_before_started(events, 2, 3), "the Export ran before the next step"


def test_cancelling_a_waiting_step_releases_the_hold_at_once(make_runner):
    runner = make_runner(max_workers=4)
    events = Events()
    runner.start(events)
    runner.submit(fake_job(1, "sleep 4"))
    wait_until(lambda: started(events, 1))
    runner.submit(ramp_step(2))
    runner.submit(fake_job(3))
    time.sleep(0.5)
    assert not started(events, 3), "held back behind the step"

    assert runner.cancel(2)

    wait_until(lambda: started(events, 3))
    assert not events.of(WorkerFinished, 1), "Job 3 started while Job 1 still ran"
    events.wait_for(1, 3)
