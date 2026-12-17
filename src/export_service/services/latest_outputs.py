"""Latest Outputs: a successful Scheduled Run's files replace the ones before it (spec §7.5, ADR 0004)."""

from __future__ import annotations

import logging
from pathlib import Path

from export_service.domain.jobs import Job, JobKind, JobStatus, LatestOutput, OutputKind, output_file_name
from export_service.ports.definitions import DefinitionRepository
from export_service.ports.jobs import JobRepository
from export_service.ports.schedules import LatestOutputRepository, OutputFiles
from export_service.services.jobs import JobService

logger = logging.getLogger("export_service.latest_outputs")


class LatestOutputService:
    def __init__(self, store: LatestOutputRepository, files: OutputFiles, job_log: JobRepository,
                 definitions: DefinitionRepository, jobs: JobService) -> None:
        self._store = store
        self._files = files
        self._job_log = job_log
        self._definitions = definitions
        jobs.when_finished(self.on_job_finished)

    def recover_after_restart(self) -> int:
        """Delete files a run left behind when the service stopped mid-run or mid-swap (spec §7.5 step 10).

        Only files named the way Scheduled Runs name theirs are considered; the rest of OUTPUT_DIR is left alone.
        """
        kept = {output.file_path for output in self._store.list()}
        leftovers = [relative for relative in self._files.owned_files() if relative not in kept]
        for relative in leftovers:
            self._discard(relative)
        self._files.remove_empty_folders()
        if leftovers:
            logger.info("leftover output files deleted", extra={"count": len(leftovers)})
        return len(leftovers)

    def remove(self, definition_id: int) -> None:
        """Forget a Definition's Latest Output and delete its files, to free the disk."""
        for old in self._store.replace(definition_id, []):
            self._discard(old.file_path)
        self._files.remove_empty_folders()

    def folder_for(self, definition_id: int) -> Path:
        """Where a Definition's Scheduled Runs write their Outputs."""
        return self._files.folder_for(definition_id)

    def latest(self, definition_id: int) -> dict[OutputKind, LatestOutput]:
        return {output.kind: output for output in self._store.for_definition(definition_id)}

    def all(self) -> dict[int, dict[OutputKind, LatestOutput]]:
        found: dict[int, dict[OutputKind, LatestOutput]] = {}
        for output in self._store.list():
            found.setdefault(output.definition_id, {})[output.kind] = output
        return found

    def path_of(self, output: LatestOutput) -> Path:
        return self._files.path(output.file_path)

    def on_job_finished(self, job: Job) -> None:
        if job.kind is not JobKind.SCHEDULED:
            return
        # A run that ends after its Definition was deleted has nowhere to go: its files are dropped too.
        if job.status is JobStatus.SUCCEEDED and self._definitions.get(job.definition_id) is not None:
            self._publish(job)
        else:
            for kind in _kinds(job):
                self._discard(_relative(job, kind, partial=True))

    def _publish(self, job: Job) -> None:
        """Only once every Output is there: point the references at the new files, then drop the old ones."""
        try:
            outputs = []
            for kind in _kinds(job):
                size, sha256 = self._files.finish(_relative(job, kind, partial=True), _relative(job, kind))
                outputs.append(LatestOutput(job.definition_id, kind, _relative(job, kind), size, sha256, job.id,
                                            job.finished_at))
        except OSError as error:
            logger.exception("latest output not swapped in", extra={"job_id": job.id})
            self._job_log.update(job.id, status=JobStatus.FAILED_ERROR, error_type=type(error).__name__,
                                 error_message=f"The run's Outputs couldn't be made the Latest Output: {error}")
            for kind in _kinds(job):
                self._discard(_relative(job, kind, partial=True))
                self._discard(_relative(job, kind))
            return
        replaced = self._store.replace(job.definition_id, outputs)
        kept = {output.file_path for output in outputs}
        for old in replaced:
            if old.file_path not in kept:
                self._discard(old.file_path)
        logger.info("latest output updated", extra={"job_id": job.id, "definition_id": job.definition_id})

    def _discard(self, relative: str) -> None:
        """Delete a file no longer wanted. One that can't go now (open in a download, say) is left for later."""
        try:
            self._files.delete(relative)
        except OSError:
            logger.warning("file not deleted", exc_info=True, extra={"file_path": relative})


def _kinds(job: Job) -> list[OutputKind]:
    return [kind for kind, wanted in ((OutputKind.XLSX, job.snapshot.output_xlsx),
                                      (OutputKind.JSON, job.snapshot.output_json)) if wanted]


def _relative(job: Job, kind: OutputKind, partial: bool = False) -> str:
    return f"{job.definition_id}/{output_file_name(job.id, kind, partial)}"
