"""Runs each Job in a fresh child process (ADR 0003), at most max_workers at once.

A dispatcher thread starts queued Jobs when a slot is free. One follower thread per running Job
reads its Worker's pipe and hands each event to the job service.
"""

import logging
import multiprocessing
import threading
from collections import deque
from collections.abc import Callable
from dataclasses import replace
from multiprocessing.connection import Connection

from export_service.domain.jobs import ExportRequest, JobStatus
from export_service.ports.jobs import WorkerEvent, WorkerFailed, WorkerStarted

logger = logging.getLogger("export_service.runner")

OUTPUT = "output"  # matches export_service.worker.main: the Output's bytes come next


class ProcessJobRunner:
    def __init__(self, target: Callable, config_for: Callable[[str], object], max_workers: int) -> None:
        self._target = target
        self._config_for = config_for
        self._max_workers = max_workers
        # spawn, not fork: a clean interpreter per Job, and the only start method on Windows anyway.
        self._context = multiprocessing.get_context("spawn")
        self._pending: deque[ExportRequest] = deque()
        self._processes: dict[int, multiprocessing.process.BaseProcess] = {}
        self._busy = 0
        self._stopping = False
        self._changed = threading.Condition()
        self._on_event: Callable[[WorkerEvent], None] = lambda event: None
        self._dispatcher: threading.Thread | None = None

    def start(self, on_event: Callable[[WorkerEvent], None]) -> None:
        self._on_event = on_event
        self._dispatcher = threading.Thread(target=self._dispatch, name="job-dispatcher", daemon=True)
        self._dispatcher.start()

    def submit(self, request: ExportRequest) -> None:
        with self._changed:
            self._pending.append(request)
            self._changed.notify_all()

    def stop(self) -> None:
        with self._changed:
            self._stopping = True
            self._pending.clear()
            running = list(self._processes.values())
            self._changed.notify_all()
        for process in running:
            process.kill()
        if self._dispatcher is not None:
            self._dispatcher.join(timeout=5)

    def _dispatch(self) -> None:
        while True:
            with self._changed:
                while not self._stopping and (not self._pending or self._busy >= self._max_workers):
                    self._changed.wait()
                if self._stopping:
                    return
                request = self._pending.popleft()
                self._busy += 1
                running_jobs = self._busy
            self._launch(request, running_jobs)

    def _launch(self, request: ExportRequest, running_jobs: int) -> None:
        try:
            receive, send = self._context.Pipe(duplex=False)
            process = self._context.Process(
                target=self._target,
                args=(request, self._config_for(request.snapshot.connection_name), send),
                name=f"export-job-{request.job_id}",
                daemon=True,
            )
            process.start()
            send.close()  # the child holds the only write end, so its exit ends our reads
        except Exception as error:
            logger.exception("worker could not start", extra={"job_id": request.job_id})
            self._release(request.job_id)
            self._emit(WorkerFailed(request.job_id, JobStatus.FAILED_ERROR, type(error).__name__,
                                    f"The worker process could not start: {error}"))
            return
        with self._changed:
            self._processes[request.job_id] = process
        self._emit(WorkerStarted(request.job_id, pid=process.pid, running_jobs=running_jobs))
        threading.Thread(target=self._follow, args=(request.job_id, process, receive),
                         name=f"job-{request.job_id}-follower", daemon=True).start()

    def _follow(self, job_id: int, process, receive: Connection) -> None:
        try:
            while True:
                try:
                    tag, event = receive.recv()
                    if tag == OUTPUT:
                        event = replace(event, data=receive.recv_bytes())
                except EOFError:
                    break
                self._emit(event)
        finally:
            receive.close()
            process.join()
            self._release(job_id)

    def _release(self, job_id: int) -> None:
        with self._changed:
            self._processes.pop(job_id, None)
            self._busy -= 1
            self._changed.notify_all()

    def _emit(self, event: WorkerEvent) -> None:
        try:
            self._on_event(event)
        except Exception:
            logger.exception("could not record a worker event", extra={"job_id": event.job_id})
