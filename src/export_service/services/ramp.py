"""Ramp Tests: an Admin starts one, and each finished step decides the next (see domain.ramp)."""

from __future__ import annotations

import logging
import threading
from dataclasses import replace

from export_service.domain.accounts import Account
from export_service.domain.audit import AuditAction
from export_service.domain.jobs import Job, JobKind, OutputKind
from export_service.domain.ramp import Finish, RampStatus, RampTest, RunStep, next_move
from export_service.domain.units import format_bytes
from export_service.ports.audit import AuditLog
from export_service.ports.clock import Clock
from export_service.ports.definitions import DefinitionRepository
from export_service.ports.jobs import JobRepository
from export_service.ports.ramp import NewRampTest, RampTestRepository
from export_service.services.jobs import DefinitionNotRunnable, JobService, bound_values, snapshot_of

logger = logging.getLogger("export_service.ramp")


class RampRefused(ValueError):
    """Not allowed, or the settings asked for make no sense."""


class RampService:
    def __init__(
        self,
        ramps: RampTestRepository,
        jobs: JobService,
        job_log: JobRepository,
        definitions: DefinitionRepository,
        audit: AuditLog,
        clock: Clock,
        fetch_method: str,
        is_demo: bool,
    ) -> None:
        self._ramps = ramps
        self._jobs = jobs
        self._job_log = job_log
        self._definitions = definitions
        self._audit = audit
        self._clock = clock
        self._fetch_method = fetch_method
        self._is_demo = is_demo
        # The Template as it was when each running test started: part of its Snapshot.
        self._templates: dict[int, bytes | None] = {}
        self._lock = threading.RLock()
        jobs.when_started(self.on_job_started)
        jobs.when_finished(self.on_job_finished)

    def default_memory_cap(self) -> int:
        return self._jobs.default_memory_cap()

    def start(
        self,
        actor: Account,
        definition_id: int,
        params: dict[str, str],
        steps: list[int],
        memory_cap_bytes: int | None = None,
        outputs: set[OutputKind] | None = None,
        narrow_down: bool = False,
    ) -> RampTest:
        if not actor.is_admin:
            raise RampRefused("Only Admins can run Ramp Tests.")
        definition = self._definitions.get(definition_id)
        if definition is None:
            raise DefinitionNotRunnable(definition_id)
        steps = sorted(set(steps))
        if not steps or steps[0] < 1:
            raise RampRefused("Give at least one row count above zero.")
        most = self.default_memory_cap()
        cap = most if memory_cap_bytes is None else memory_cap_bytes
        if not 0 < cap <= most:
            raise RampRefused(f"The Memory Cap must be above zero and at most {format_bytes(most)} "
                              "(the server's RAM less the reserve).")
        if outputs is None:
            outputs = {OutputKind.XLSX} if definition.output_xlsx else {OutputKind.JSON}
        if not outputs:
            raise RampRefused("Choose at least one Output to measure.")
        if OutputKind.XLSX in outputs and not definition.output_xlsx:
            raise RampRefused("This Definition has no Excel Template, so Excel can't be measured.")
        self._jobs.ensure_accepting()
        active = self.active()
        if active is not None:
            raise RampRefused(f"Ramp Test {active.id} is still running. Only one runs at a time, so each step "
                              "can have the server to itself: wait for it to end, or cancel it.")

        snapshot = replace(snapshot_of(definition), output_xlsx=OutputKind.XLSX in outputs,
                           output_json=OutputKind.JSON in outputs)
        template = self._definitions.template(definition.id).data if snapshot.output_xlsx else None
        ramp = self._ramps.add(NewRampTest(
            definition_id=definition.id, snapshot=snapshot, params=bound_values(definition, params), steps=steps,
            memory_cap_bytes=cap, narrow_down=narrow_down, fetch_method=self._fetch_method, created_by=actor.id,
            started_at=self._clock.now(), is_demo=self._is_demo,
        ))
        self._audit.record(self._clock.now(), actor.id, AuditAction.RAMP_TEST_STARTED, "ramp_test", ramp.id,
                           {"definition": definition.name, "steps": steps, "memory_cap_bytes": cap,
                            "outputs": sorted(kind.value for kind in outputs)})
        logger.info("ramp test started", extra={"ramp_test_id": ramp.id, "definition_id": definition.id})
        with self._lock:
            self._templates[ramp.id] = template
            self._advance(ramp)
        return self._ramps.get(ramp.id)

    def get(self, ramp_test_id: int) -> RampTest | None:
        return self._ramps.get(ramp_test_id)

    def active(self) -> RampTest | None:
        """The Ramp Test still running, if any: there is at most one."""
        unfinished = self._ramps.unfinished()
        return unfinished[0] if unfinished else None

    def list(self) -> list[RampTest]:
        return self._ramps.list()

    def steps(self, ramp_test_id: int) -> list[Job]:
        """Every step Job, retries included, oldest first."""
        return self._job_log.ramp_steps(ramp_test_id)

    def cancel(self, actor: Account, ramp_test_id: int) -> None:
        if not actor.is_admin:
            raise RampRefused("Only Admins can cancel Ramp Tests.")
        with self._lock:
            ramp = self._ramps.get(ramp_test_id)
            if ramp is None or ramp.status.is_finished:
                raise RampRefused("That Ramp Test has already ended.")
            running = [job for job in self.steps(ramp.id) if not job.status.is_finished]
            if running:
                # The step ends as cancelled, and that ends the test (see on_job_finished).
                self._jobs.cancel(actor, running[-1].id)
            else:
                self._finish(ramp, Finish(RampStatus.CANCELLED, ramp.last_pass_rows, None,
                                          f"Cancelled by {actor.name}."))

    def recover_after_restart(self) -> int:
        """Ramp Tests a previous run of the service left unfinished can't carry on: mark them interrupted."""
        unfinished = self._ramps.unfinished()
        for ramp in unfinished:
            self._ramps.update(ramp.id, status=RampStatus.INTERRUPTED, finished_at=self._clock.now(),
                               outcome_text="Interrupted: the service restarted. No ceiling is claimed.")
        return len(unfinished)

    def on_job_started(self, job: Job) -> None:
        if job.kind is not JobKind.RAMP_STEP or job.ramp_test_id is None:
            return
        with self._lock:
            ramp = self._ramps.get(job.ramp_test_id)
            if ramp is not None and not ramp.status.is_finished:
                self._ramps.update(ramp.id, status=RampStatus.RUNNING)

    def on_job_finished(self, job: Job) -> None:
        if job.kind is not JobKind.RAMP_STEP or job.ramp_test_id is None:
            return
        with self._lock:
            ramp = self._ramps.get(job.ramp_test_id)
            if ramp is not None and not ramp.status.is_finished:
                self._advance(ramp)

    def _advance(self, ramp: RampTest) -> None:
        move = next_move(ramp.steps, self.steps(ramp.id))
        if isinstance(move, RunStep):
            # Set before the step is queued: the runner may start it at once, from another thread.
            self._ramps.update(ramp.id, status=RampStatus.WAITING_FOR_IDLE)
            self._jobs.run_ramp_step(ramp, move.step_no, move.rows, self._templates.get(ramp.id),
                                     retry_of_job_id=move.retry_of_job_id)
        elif isinstance(move, Finish):
            self._finish(ramp, move)

    def _finish(self, ramp: RampTest, finish: Finish) -> None:
        self._ramps.update(ramp.id, status=finish.status, finished_at=self._clock.now(),
                           last_pass_rows=finish.last_pass_rows, first_fail_rows=finish.first_fail_rows,
                           outcome_text=finish.outcome_text)
        self._templates.pop(ramp.id, None)
        logger.info("ramp test finished", extra={"ramp_test_id": ramp.id, "status": finish.status.value})
