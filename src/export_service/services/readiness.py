"""Readiness: every dependency checked at once, each with a time limit, and the answer kept a while
so the check can't be used to hammer Oracle."""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta

from export_service.ports.clock import Clock
from export_service.ports.health import HealthCheck

logger = logging.getLogger("export_service.readiness")


@dataclass(frozen=True)
class CheckResult:
    name: str
    ok: bool
    ms: int
    detail: str | None = None


@dataclass(frozen=True)
class Readiness:
    ok: bool
    checked_at: datetime
    checks: list[CheckResult]


class ReadinessService:
    def __init__(self, checks: list[HealthCheck], clock: Clock, cache_seconds: float = 15,
                 timeout_seconds: float = 10) -> None:
        self._checks = checks
        self._clock = clock
        self._keep_for = timedelta(seconds=cache_seconds)
        self._timeout_seconds = timeout_seconds
        self._last: Readiness | None = None
        self._lock = threading.Lock()

    def report(self) -> Readiness:
        with self._lock:  # one check at a time; callers in the meantime get its answer
            now = self._clock.now()
            if self._last is None or now - self._last.checked_at >= self._keep_for:
                self._last = self._check_all(now)
            return self._last

    def _check_all(self, now: datetime) -> Readiness:
        results: dict[str, CheckResult] = {}
        # Daemon threads: a check stuck on the network mustn't hold up the answer, or the shutdown.
        threads = [threading.Thread(target=self._run, args=(check, results), name=f"ready-{check.name}", daemon=True)
                   for check in self._checks]
        for thread in threads:
            thread.start()
        deadline = time.monotonic() + self._timeout_seconds
        for thread in threads:
            thread.join(max(0.0, deadline - time.monotonic()))
        checks = [results.get(check.name) or CheckResult(
            check.name, False, round(self._timeout_seconds * 1000), f"No answer within {self._timeout_seconds:g} s.")
            for check in self._checks]
        for result in checks:
            if not result.ok:
                logger.warning("readiness check failed", extra={"check": result.name, "detail": result.detail})
        return Readiness(all(result.ok for result in checks), now, checks)

    @staticmethod
    def _run(check: HealthCheck, results: dict[str, CheckResult]) -> None:
        started = time.perf_counter()
        try:
            check.run()
        except Exception as error:
            detail = str(error).strip().splitlines()[0] if str(error).strip() else type(error).__name__
            results[check.name] = CheckResult(check.name, False, _ms(started), detail)
        else:
            results[check.name] = CheckResult(check.name, True, _ms(started))


def _ms(started: float) -> int:
    return round((time.perf_counter() - started) * 1000)
