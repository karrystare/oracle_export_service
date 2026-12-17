"""The process job runner: each Job in a fresh child process, never more than WORKER_MAX at once."""

import json
import os
import threading

import pytest

from conftest import make_template
from export_service.adapters.runtime.process_runner import ProcessJobRunner
from export_service.domain.jobs import DefinitionSnapshot, ExportRequest, JobStatus, OutputKind
from export_service.ports.jobs import OutputBuilt, WorkerFailed, WorkerFinished, WorkerStarted
from export_service.worker.config import WorkerConfig
from export_service.worker.main import run_in_child

WAIT_SECONDS = 60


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

    def make(max_workers=2, rows=5):
        config = WorkerConfig(data_source="fake", fake_rows=rows, fake_columns=4)
        runner = ProcessJobRunner(target=run_in_child, config_for=lambda connection: config, max_workers=max_workers)
        runners.append(runner)
        return runner

    yield make
    for runner in runners:
        runner.stop()


def test_a_job_runs_in_a_fresh_child_process_and_sends_its_outputs_back(make_runner):
    events = Events()
    runner = make_runner()
    runner.start(events)

    runner.submit(ExportRequest(1, snapshot(), {}, make_template()))
    events.wait_for(1)

    [started] = events.of(WorkerStarted)
    assert started.pid != os.getpid()
    assert events.items[-1] == WorkerFinished(1)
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
