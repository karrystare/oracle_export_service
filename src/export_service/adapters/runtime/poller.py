"""A background loop that calls one action every few seconds, such as the schedule poller (spec §7.5)."""

import logging
import threading
from collections.abc import Callable

logger = logging.getLogger("export_service.poller")


class Poller:
    def __init__(self, action: Callable[[], object], interval_seconds: float, name: str) -> None:
        self._action = action
        self._interval = interval_seconds
        self._name = name
        self._stopped = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._stopped.clear()
        self._thread = threading.Thread(target=self._loop, name=self._name, daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 10) -> None:
        self._stopped.set()
        if self._thread is not None:
            self._thread.join(timeout)

    def _loop(self) -> None:
        # The first pass comes one interval after start, so startup work (recovery) finishes first.
        while not self._stopped.wait(self._interval):
            try:
                self._action()
            except Exception:
                logger.exception("poll failed", extra={"poller": self._name})
