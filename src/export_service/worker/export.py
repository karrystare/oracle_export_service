"""One Export in a Worker: fetch every row, then build each Output in memory, reporting as it goes.

A Scheduled Run also writes each Output to a file in its Definition's folder under OUTPUT_DIR (ADR 0004).

Runs inside the Worker's child process. The ports are built by worker.main from the settings it was given.
"""

import time
from collections.abc import Callable
from pathlib import Path

from export_service.domain.jobs import ExportRequest, JobStage, JobStatus, OutputKind, output_file_name
from export_service.ports.building import DataSource, ExcelWriter, JsonWriter, Placement, SessionEnded
from export_service.ports.jobs import OutputBuilt, RowsFetched, StageReached, WorkerEvent, WorkerFailed, WorkerFinished

Report = Callable[[WorkerEvent], None]


def run_export(
    request: ExportRequest,
    source: DataSource,
    excel: ExcelWriter,
    json: JsonWriter,
    report: Report,
    progress_interval_seconds: float = 0.5,
    peak_memory: Callable[[], int | None] = lambda: None,
) -> None:
    job_id = request.job_id
    try:
        _build(request, source, excel, json, report, progress_interval_seconds)
    except SessionEnded as ended:
        report(WorkerFailed(job_id, JobStatus.FAILED_ORACLE_LIMIT, "SessionEnded",
                            f"Oracle cut the session after {ended.after_seconds / 60:,.1f} min of fetching "
                            f"({ended.detail}).", peak_bytes=peak_memory()))
        return
    except MemoryError:
        # The rows and Outputs were freed as the error unwound, so there's room to report it.
        report(WorkerFailed(job_id, JobStatus.FAILED_OOM, "MemoryError",
                            "The worker ran out of memory (MemoryError).", peak_bytes=peak_memory()))
        return
    except Exception as error:
        report(WorkerFailed(job_id, JobStatus.FAILED_ERROR, type(error).__name__, str(error), peak_bytes=peak_memory()))
        return
    report(WorkerFinished(job_id, peak_bytes=peak_memory()))


def _build(request: ExportRequest, source: DataSource, excel: ExcelWriter, json: JsonWriter, report: Report,
           progress_interval_seconds: float) -> None:
    job_id = request.job_id
    snapshot = request.snapshot
    report(StageReached(job_id, JobStage.FETCHING))
    started = time.perf_counter()
    frame = source.fetch(snapshot.sql_text, request.params, request.row_limit)
    report(RowsFetched(job_id, rows=len(frame), columns=len(frame.columns),
                       fetch_ms=_ms_since(started), fetch_method=source.method))

    if snapshot.output_xlsx:
        report(StageReached(job_id, JobStage.BUILDING_EXCEL, 0))
        started = time.perf_counter()
        build = excel.write(
            request.template,
            frame,
            Placement(snapshot.target_sheet, snapshot.start_cell, snapshot.write_headers, snapshot.rows_per_sheet),
            _throttled(job_id, report, progress_interval_seconds),
        )
        _save(request, OutputKind.XLSX, build.data)
        report(OutputBuilt(job_id, OutputKind.XLSX, size=len(build.data), build_ms=_ms_since(started),
                           data=build.data if request.keep_outputs else None,
                           sheets=build.sheets, cleaning_counts=build.cleaning_counts))
        del build

    if snapshot.output_json:
        report(StageReached(job_id, JobStage.BUILDING_JSON))
        started = time.perf_counter()
        data = json.write(frame)
        _save(request, OutputKind.JSON, data)
        report(OutputBuilt(job_id, OutputKind.JSON, size=len(data), build_ms=_ms_since(started),
                           data=data if request.keep_outputs else None))
        del data


def _save(request: ExportRequest, kind: OutputKind, data: bytes) -> None:
    """A Scheduled Run writes each Output under its partial name; the main process swaps it in later."""
    if request.output_dir is None:
        return
    folder = Path(request.output_dir)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / output_file_name(request.job_id, kind, partial=True)).write_bytes(data)


def _throttled(job_id: int, report: Report, interval: float) -> Callable[[int, int], None]:
    """Excel progress, at most once per interval, and always the last row."""
    last = time.monotonic()

    def progress(done: int, total: int) -> None:
        nonlocal last
        now = time.monotonic()
        if done >= total or now - last >= interval:
            last = now
            report(StageReached(job_id, JobStage.BUILDING_EXCEL, done))

    return progress


def _ms_since(started: float) -> int:
    return round((time.perf_counter() - started) * 1000)
