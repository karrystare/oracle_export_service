"""Runs each Job in a fresh child process (ADR 0003), at most max_workers at once.

- A dispatcher thread starts queued Jobs in order when a slot is free and the server has at least
  min_free_memory available. An exclusive Job (a Ramp Step) waits at the head of the queue for
  every running Job to end, holding back the Jobs behind it, and nothing starts while it runs.
- Each Worker gets a Windows Job Object limiting its committed memory to the Job's Memory Cap.
- A watchdog thread samples every Worker's private memory, and kills a Worker that goes over its
  cap or runs longer than job_max_seconds.
- One follower thread per Worker reads its pipe and hands each event on. A Worker that ends without
  reporting gets a failure event saying why it was killed, or that it died unexpectedly.
"""

import logging
import multiprocessing
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, replace
from multiprocessing.connection import Connection, wait

from export_service.adapters.runtime.windows_job import MemoryLimitedJob, limit_process_memory
from export_service.domain.jobs import ExportRequest, JobStatus
from export_service.ports.jobs import MemorySampled, WorkerEvent, WorkerFailed, WorkerFinished, WorkerStarted
from export_service.ports.system import SystemMonitor

logger = logging.getLogger("export_service.runner")

OUTPUT = "output"  # matches export_service.worker.main: the Output's bytes come next
_MB = 1024 * 1024
_GB = 1024 * _MB


@dataclass
class _Worker:
    request: ExportRequest
    running_jobs: int
    process: multiprocessing.process.BaseProcess | None = None
    started: float = 0.0
    job_object: MemoryLimitedJob | None = None
    # Why the runner killed it, if it did: reported when the Worker ends without reporting itself.
    kill_reason: WorkerFailed | None = None


class ProcessJobRunner:
    def __init__(
        self,
        target: Callable,
        config_for: Callable[[str], object],
        max_workers: int,
        monitor: SystemMonitor,
        watchdog_interval: float = 0.25,
        job_max_seconds: float = 4 * 3600,
        min_free_memory: int = 0,
        job_objects: bool = True,
    ) -> None:
        self._target = target
        self._config_for = config_for
        self._max_workers = max_workers
        self._monitor = monitor
        self._watchdog_interval = watchdog_interval
        self._job_max_seconds = job_max_seconds
        self._min_free_memory = min_free_memory
        self._job_objects = job_objects
        # spawn, not fork: a clean interpreter per Job, and the only start method on Windows anyway.
        self._context = multiprocessing.get_context("spawn")
        self._pending: deque[ExportRequest] = deque()
        self._workers: dict[int, _Worker] = {}  # starting or running, by Job id
        self._followers: list[threading.Thread] = []
        self._stopping = False
        self._changed = threading.Condition()
        self._on_event: Callable[[WorkerEvent], None] = lambda event: None
        self._threads: list[threading.Thread] = []

    def start(self, on_event: Callable[[WorkerEvent], None]) -> None:
        self._on_event = on_event
        self._threads = [
            threading.Thread(target=self._dispatch, name="job-dispatcher", daemon=True),
            threading.Thread(target=self._watch, name="job-watchdog", daemon=True),
        ]
        for thread in self._threads:
            thread.start()

    def submit(self, request: ExportRequest) -> None:
        with self._changed:
            stopping = self._stopping
            if not stopping:
                self._pending.append(request)
                self._changed.notify_all()
        if stopping:
            self._emit(_shutdown(request.job_id, started=False))

    def cancel(self, job_id: int) -> bool:
        reason = WorkerFailed(job_id, JobStatus.CANCELLED, "Cancelled", "Cancelled.")
        with self._changed:
            queued = next((request for request in self._pending if request.job_id == job_id), None)
            if queued is not None:
                self._pending.remove(queued)
                self._changed.notify_all()  # it may have been holding back the queue
            worker = self._workers.get(job_id)
        if queued is not None:
            self._emit(replace(reason, message="Cancelled before it started."))
            return True
        if worker is not None:
            self._kill(worker, reason)
            return True
        return False

    def stop(self, grace_seconds: float = 0) -> None:
        with self._changed:
            if self._stopping:
                return
            self._stopping = True
            dropped = list(self._pending)
            self._pending.clear()
            self._changed.notify_all()
        for request in dropped:
            self._emit(_shutdown(request.job_id, started=False))
        deadline = time.monotonic() + grace_seconds
        with self._changed:
            while self._workers and time.monotonic() < deadline:
                self._changed.wait(deadline - time.monotonic())
            left = list(self._workers.values())
        for worker in left:
            self._kill(worker, _shutdown(worker.request.job_id, started=True))
        for thread in [*self._followers, *self._threads]:
            thread.join(timeout=10)

    # Dispatcher ---------------------------------------------------------------------------------

    def _dispatch(self) -> None:
        while True:
            with self._changed:
                while not self._stopping and not self._may_start_next():
                    self._changed.wait()
                if self._stopping:
                    return
            if self._min_free_memory and self._monitor.available_memory() < self._min_free_memory:
                # Not enough free memory on the server: the Job stays queued; look again shortly.
                with self._changed:
                    self._changed.wait(timeout=0.5)
                continue
            with self._changed:
                if self._stopping or not self._may_start_next():
                    continue
                request = self._pending.popleft()
                worker = _Worker(request, running_jobs=len(self._workers) + 1)
                self._workers[request.job_id] = worker
            self._launch(worker)

    def _may_start_next(self) -> bool:
        """Call with the lock held."""
        if not self._pending or len(self._workers) >= self._max_workers:
            return False
        if any(worker.request.exclusive for worker in self._workers.values()):
            return False
        return not (self._pending[0].exclusive and self._workers)

    def _launch(self, worker: _Worker) -> None:
        request = worker.request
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
        if self._job_objects and request.memory_cap_bytes:
            worker.job_object = limit_process_memory(process.pid, request.memory_cap_bytes)
        with self._changed:
            worker.process = process
            worker.started = time.monotonic()
            killed_meanwhile = worker.kill_reason is not None
        if killed_meanwhile:
            process.kill()
        self._emit(WorkerStarted(request.job_id, pid=process.pid, running_jobs=worker.running_jobs,
                                 host_total_mem=self._monitor.total_memory(),
                                 host_avail_mem=self._monitor.available_memory()))
        follower = threading.Thread(target=self._follow, args=(worker, receive),
                                    name=f"job-{request.job_id}-follower", daemon=True)
        with self._changed:
            self._followers = [thread for thread in self._followers if thread.is_alive()] + [follower]
        follower.start()

    def _follow(self, worker: _Worker, receive: Connection) -> None:
        """Read the Worker's events until it ends.

        Waiting on the process too, not only for the pipe to close: a Worker killed while still
        starting up never takes over its end of the pipe, and Windows then leaves that end open
        in this process, so the read would never see end-of-file.

        The Job's end is passed on only once its Worker has exited and its slot is free, so whatever
        starts next (the next Ramp Step, say) never shares the server with it.
        """
        job_id = worker.request.job_id
        end: WorkerFinished | WorkerFailed | None = None
        try:
            while True:
                ready = wait([receive, worker.process.sentinel])
                if receive not in ready and not receive.poll(0):
                    break  # the process has ended and nothing more is waiting in the pipe
                try:
                    tag, event = receive.recv()
                    if tag == OUTPUT:
                        event = replace(event, data=receive.recv_bytes())
                except (EOFError, OSError):
                    break
                if isinstance(event, WorkerFinished | WorkerFailed):
                    end = event
                else:
                    self._emit(event)
        finally:
            receive.close()
            worker.process.join()
            if worker.job_object is not None:
                worker.job_object.close()
            self._release(job_id)
            self._emit(end or worker.kill_reason or WorkerFailed(
                job_id, JobStatus.FAILED_KILLED, "WorkerDied",
                f"The worker ended unexpectedly (exit code {worker.process.exitcode}), likely out of memory."))

    # Watchdog -----------------------------------------------------------------------------------

    def _watch(self) -> None:
        while True:
            with self._changed:
                if self._stopping and not self._workers:
                    return
                workers = [worker for worker in self._workers.values() if worker.process is not None]
            now = time.monotonic()
            for worker in workers:
                job_id, cap = worker.request.job_id, worker.request.memory_cap_bytes
                memory = self._monitor.process_memory(worker.process.pid)
                if memory is not None:
                    self._emit(MemorySampled(job_id, memory.private_bytes))
                    if cap and memory.private_bytes > cap:
                        self._kill(worker, WorkerFailed(
                            job_id, JobStatus.FAILED_OOM, "MemoryCapExceeded",
                            f"Used {_size(memory.private_bytes)}, over the memory cap of {_size(cap)}."))
                if now - worker.started > self._job_max_seconds:
                    self._kill(worker, WorkerFailed(
                        job_id, JobStatus.FAILED_TIMEOUT, "Timeout",
                        f"Ran longer than the {self._job_max_seconds:,.0f}-second limit."))
            time.sleep(self._watchdog_interval)

    # Shared -------------------------------------------------------------------------------------

    def _kill(self, worker: _Worker, reason: WorkerFailed) -> None:
        with self._changed:
            if worker.kill_reason is None:
                worker.kill_reason = reason
            process = worker.process
        if process is not None:
            process.kill()

    def _release(self, job_id: int) -> None:
        with self._changed:
            self._workers.pop(job_id, None)
            self._changed.notify_all()

    def _emit(self, event: WorkerEvent) -> None:
        try:
            self._on_event(event)
        except Exception:
            logger.exception("could not record a worker event", extra={"job_id": event.job_id})


def _shutdown(job_id: int, started: bool) -> WorkerFailed:
    when = "while this Job was running" if started else "before this Job started"
    return WorkerFailed(job_id, JobStatus.FAILED_SHUTDOWN, "ServiceShutdown", f"The service shut down {when}.")


def _size(count: int) -> str:
    return f"{count / _GB:,.1f} GB" if count >= _GB else f"{count / _MB:,.1f} MB"
