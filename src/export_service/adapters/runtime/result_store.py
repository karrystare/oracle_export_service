"""Export Outputs kept in the main process's memory: never on disk, gone after the TTL or when space is needed."""

import threading
from collections import OrderedDict
from datetime import timedelta

from export_service.domain.jobs import OutputKind
from export_service.ports.clock import Clock
from export_service.ports.jobs import StoredOutput


class InMemoryResultStore:
    def __init__(self, clock: Clock, ttl: timedelta, max_bytes: int) -> None:
        self._clock = clock
        self._ttl = ttl
        self._max_bytes = max_bytes
        self._outputs: OrderedDict[tuple[int, OutputKind], StoredOutput] = OrderedDict()  # oldest first
        self._bytes = 0
        self._lock = threading.Lock()

    def put(self, job_id: int, kind: OutputKind, data: bytes) -> bool:
        if len(data) > self._max_bytes:
            return False
        with self._lock:
            self._drop_expired()
            self._remove((job_id, kind))
            while self._bytes + len(data) > self._max_bytes:
                self._remove(next(iter(self._outputs)))
            self._outputs[(job_id, kind)] = StoredOutput(job_id, kind, data, self._clock.now())
            self._bytes += len(data)
        return True

    def get(self, job_id: int, kind: OutputKind) -> StoredOutput | None:
        with self._lock:
            self._drop_expired()
            return self._outputs.get((job_id, kind))

    def _drop_expired(self) -> None:
        cutoff = self._clock.now() - self._ttl
        while self._outputs:
            key, oldest = next(iter(self._outputs.items()))
            if oldest.stored_at > cutoff:
                return
            self._remove(key)

    def _remove(self, key: tuple[int, OutputKind]) -> None:
        output = self._outputs.pop(key, None)
        if output is not None:
            self._bytes -= len(output.data)
