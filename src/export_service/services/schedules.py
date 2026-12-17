"""Schedules: an Admin sets one per Definition, and the poller starts its Scheduled Runs (spec §7.5)."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, replace
from datetime import datetime, tzinfo

from export_service.domain.accounts import Account
from export_service.domain.audit import AuditAction
from export_service.domain.definitions import Definition
from export_service.domain.jobs import Job, JobKind, JobStatus
from export_service.domain.schedules import Schedule, check_cron, check_values, next_run_times, resolve_values
from export_service.ports.audit import AuditLog
from export_service.ports.clock import Clock
from export_service.ports.definitions import DefinitionRepository
from export_service.ports.jobs import NewJob
from export_service.ports.schedules import ScheduleRepository
from export_service.services.jobs import JobService, JobsStopping, bound_values, snapshot_of
from export_service.services.latest_outputs import LatestOutputService

logger = logging.getLogger("export_service.schedules")


class ScheduleRefused(ValueError):
    """Not allowed, or the Schedule asked for makes no sense."""


@dataclass(frozen=True)
class SchedulePreview:
    times: list[datetime]
    values: dict[str, str]  # what the first of those runs would bind


class ScheduleService:
    def __init__(
        self,
        schedules: ScheduleRepository,
        definitions: DefinitionRepository,
        jobs: JobService,
        latest: LatestOutputService,
        audit: AuditLog,
        clock: Clock,
        zone: tzinfo,
    ) -> None:
        self._schedules = schedules
        self._definitions = definitions
        self._jobs = jobs
        self._latest = latest
        self._audit = audit
        self._clock = clock
        self._zone = zone
        # Due times before this were missed while the service was down: their one run is a catch-up run.
        self._started_at = clock.now()

    def recover_after_restart(self) -> None:
        self._started_at = self._clock.now()

    @property
    def zone(self) -> tzinfo:
        return self._zone

    def get(self, definition_id: int) -> Schedule | None:
        return self._schedules.get(definition_id)

    def by_definition(self) -> dict[int, Schedule]:
        return {schedule.definition_id: schedule for schedule in self._schedules.list()}

    def failing(self) -> list[Schedule]:
        """Schedules whose last Scheduled Run failed, for the red warnings."""
        return [schedule for schedule in self._schedules.list() if schedule.last_run_failed]

    def on_definition_deleted(self, definition_id: int) -> None:
        """A deleted Definition's Schedule stops, and its Latest Output files go to free the disk."""
        self._schedules.switch_off(definition_id)
        self._latest.remove(definition_id)

    def preview(self, definition_id: int, cron_expr: str, param_values: dict[str, str],
                count: int = 3) -> SchedulePreview:
        definition = self._definition(definition_id)
        cron, values = self._checked(definition, cron_expr, param_values, require_values=False)
        times = next_run_times(cron, self._clock.now(), self._zone, count)
        return SchedulePreview([time.astimezone(self._zone) for time in times],
                               resolve_values(values, times[0], self._zone))

    def save(self, actor: Account, definition_id: int, enabled: bool, cron_expr: str,
             param_values: dict[str, str]) -> Schedule:
        if not actor.is_admin:
            raise ScheduleRefused("Only Admins can change Schedules.")
        definition = self._definition(definition_id)
        cron, values = self._checked(definition, cron_expr, param_values, require_values=True)
        now = self._clock.now()
        next_run_at = next_run_times(cron, now, self._zone)[0] if enabled else None
        schedule = self._schedules.save(definition.id, cron, enabled, values, next_run_at, actor.id, now)
        self._audit.record(now, actor.id, AuditAction.SCHEDULE_CHANGED, "definition", definition.id,
                           {"cron_expr": cron, "enabled": enabled, "param_values": values})
        logger.info("schedule saved", extra={"definition_id": definition.id, "enabled": enabled})
        return schedule

    def poll(self) -> list[Job]:
        """Start a Scheduled Run for every Schedule that is due, moving each on to its next time.

        Returns the Jobs recorded: started ones, and skipped ones where the last run was still going.
        """
        try:
            self._jobs.ensure_accepting()
        except JobsStopping:
            return []
        now = self._clock.now()
        started = []
        for schedule in self._schedules.due(now):
            try:
                job = self._start_due(schedule, now)
            except Exception:
                logger.exception("scheduled run not started", extra={"definition_id": schedule.definition_id})
                continue
            if job is not None:
                started.append(job)
        return started

    def run_now(self, actor: Account, definition_id: int) -> Job:
        if not actor.is_admin:
            raise ScheduleRefused("Only Admins can run a Schedule now.")
        self._jobs.ensure_accepting()
        schedule = self._schedules.get(definition_id)
        if schedule is None:
            raise ScheduleRefused("This Definition has no Schedule.")
        definition = self._definition(definition_id)
        now = self._clock.now()
        new_job, template = self._scheduled_job(definition, schedule, now)
        job = self._schedules.record_run(schedule.id, new_job)
        self._submit(job, template)
        self._audit.record(now, actor.id, AuditAction.SCHEDULE_RUN_NOW, "definition", definition.id,
                           {"job_id": job.id})
        return job

    def _start_due(self, schedule: Schedule, now: datetime) -> Job | None:
        definition = self._definitions.get(schedule.definition_id)
        if definition is None:
            return None
        next_run_at = next_run_times(schedule.cron_expr, now, self._zone)[0]
        new_job, template = self._scheduled_job(definition, schedule, now)
        if schedule.last_job_status is not None and not schedule.last_job_status.is_finished:
            # The last run is still queued or running: this occurrence is skipped, and says why.
            new_job = replace(new_job, status=JobStatus.SKIPPED, finished_at=now,
                              error_message="previous run still in progress")
        elif schedule.next_run_at < self._started_at:
            new_job = replace(new_job, is_catch_up=True)  # missed while down; later ones aren't backfilled
        job = self._schedules.claim(schedule.id, schedule.next_run_at, next_run_at, new_job)
        if job is not None and job.status is JobStatus.QUEUED:  # None: another pass got this due time first
            self._submit(job, template)
        return job

    def _scheduled_job(self, definition: Definition, schedule: Schedule, now: datetime) -> tuple[NewJob, bytes | None]:
        """A Scheduled Run: its own Snapshot, taken now, and the Parameter values worked out for now."""
        values = bound_values(definition, resolve_values(schedule.param_values, now, self._zone))
        stored = self._definitions.template(definition.id) if definition.output_xlsx else None
        return NewJob(
            kind=JobKind.SCHEDULED,
            definition_id=definition.id,
            snapshot_json=json.dumps(snapshot_of(definition).to_dict()),
            params_json=json.dumps(values),
            requested_by=None,  # started by the Scheduler
            queued_at=now,
            memory_cap_bytes=self._jobs.default_memory_cap(),
            schedule_id=schedule.id,
            schedule_edited_by=schedule.updated_by,
        ), stored.data if stored else None

    def _submit(self, job: Job, template: bytes | None) -> None:
        self._jobs.submit_scheduled(job, template, str(self._latest.folder_for(job.definition_id)))

    def _definition(self, definition_id: int) -> Definition:
        definition = self._definitions.get(definition_id)
        if definition is None:
            raise ScheduleRefused("There is no such Definition.")
        return definition

    def _checked(self, definition: Definition, cron_expr: str, param_values: dict[str, str],
                 require_values: bool) -> tuple[str, dict[str, str]]:
        values = {name: str(param_values.get(name, "")) for name in definition.parameters}
        try:
            cron = check_cron(cron_expr)
            check_values(values)
        except ValueError as problem:
            raise ScheduleRefused(str(problem)) from None
        missing = [name for name, value in values.items() if not value.strip()]
        if require_values and missing:
            raise ScheduleRefused(f"Give a value for each Parameter: {', '.join(missing)}.")
        return cron, values
