"""One Export in a Worker: fetch every row, then build each Output in memory, reporting as it goes.

A Scheduled Run also writes each Output to a file in its Definition's folder under OUTPUT_DIR (ADR 0004).

Runs inside the Worker's child process. The ports are built by worker.main from the settings it was given.
"""

import errno
import time
from collections.abc import Callable
from pathlib import Path

from export_service.domain.definitions import PLAIN_SHEET
from export_service.domain.jobs import ExportRequest, JobStage, JobStatus, OutputKind, output_file_name
from export_service.domain.units import format_bytes
from export_service.ports.building import (
    DataSource,
    ExcelWriter,
    JsonWriter,
    Placement,
    PlainExcelWriter,
    SessionEnded,
)
from export_service.ports.jobs import OutputBuilt, RowsFetched, StageReached, WorkerEvent, WorkerFailed, WorkerFinished
from export_service.ports.system import DiskSpace

Report = Callable[[WorkerEvent], None]


class DiskFull(Exception):
    """No room on the OUTPUT_DIR drive for a Scheduled Run's file."""


def run_export(
    request: ExportRequest,
    source: DataSource,
    excel: ExcelWriter,
    plain_excel: PlainExcelWriter,
    json: JsonWriter,
    report: Report,
    progress_interval_seconds: float = 0.5,
    peak_memory: Callable[[], int | None] = lambda: None,
    disk: DiskSpace | None = None,
) -> None:
    """Run one Export. A Scheduled Run (request.output_dir set) needs `disk` to check for room first."""
    job_id = request.job_id
    try:
        _build(request, source, excel, plain_excel, json, report, progress_interval_seconds, disk)
    except DiskFull as full:
        report(WorkerFailed(job_id, JobStatus.FAILED_DISK, "DiskFull", str(full), peak_bytes=peak_memory()))
        return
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


def _build(request: ExportRequest, source: DataSource, excel: ExcelWriter, plain_excel: PlainExcelWriter,
           json: JsonWriter, report: Report, progress_interval_seconds: float, disk: DiskSpace | None) -> None:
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
        progress = _throttled(job_id, report, progress_interval_seconds)
        if snapshot.uses_template:
            placement = Placement(snapshot.target_sheet, snapshot.start_cell, snapshot.write_headers,
                                  snapshot.rows_per_sheet)
            build = excel.write(request.template, frame, placement, progress)
        else:
            placement = Placement(PLAIN_SHEET, snapshot.start_cell, snapshot.write_headers, snapshot.rows_per_sheet)
            build = plain_excel.write(frame, placement, progress)
        _save(request, OutputKind.XLSX, build.data, disk)
        report(OutputBuilt(job_id, OutputKind.XLSX, size=len(build.data), build_ms=_ms_since(started),
                           data=build.data if request.keep_outputs else None,
                           sheets=build.sheets, cleaning_counts=build.cleaning_counts))
        del build

    if snapshot.output_json:
        report(StageReached(job_id, JobStage.BUILDING_JSON))
        started = time.perf_counter()
        data = json.write(frame)
        _save(request, OutputKind.JSON, data, disk)
        report(OutputBuilt(job_id, OutputKind.JSON, size=len(data), build_ms=_ms_since(started),
                           data=data if request.keep_outputs else None))
        del data


def _save(request: ExportRequest, kind: OutputKind, data: bytes, disk: DiskSpace | None) -> None:
    """A Scheduled Run writes each Output under its partial name; the main process swaps it in later.

    The previous Latest Output is still on the drive while this one is written, so the room needed is
    this file's whole size. A drive that fills up mid-write fails the same way.
    """
    if request.output_dir is None:
        return
    if disk is None:
        raise RuntimeError("A Scheduled Run needs a disk-space check.")
    folder = Path(request.output_dir)
    folder.mkdir(parents=True, exist_ok=True)
    free = disk.free_bytes(folder)
    label = "Excel" if kind is OutputKind.XLSX else "JSON"
    if free < len(data):
        raise DiskFull(f"not enough disk space: the {label} file needs {format_bytes(len(data))}, "
                       f"{format_bytes(free)} free on the OUTPUT_DIR drive.")
    try:
        (folder / output_file_name(request.job_id, kind, partial=True)).write_bytes(data)
    except OSError as error:
        if error.errno == errno.ENOSPC:
            raise DiskFull(f"not enough disk space: the drive filled up while writing the {label} file.") from None
        raise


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
