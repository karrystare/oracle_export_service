"""What a Worker does for one Job: fetch every row, build each Output in memory, report as it goes."""

import errno
import json
from datetime import datetime
from io import BytesIO
from pathlib import Path

import openpyxl
import pandas as pd

from conftest import make_template
from export_service.adapters.excel.plain_writer import PandasExcelWriter
from export_service.adapters.excel.template_writer import OpenpyxlExcelWriter
from export_service.adapters.fakes.data_source import FakeDataSource
from export_service.adapters.fakes.disk_space import FakeDiskSpace
from export_service.adapters.json.writer import PandasJsonWriter
from export_service.domain.jobs import DefinitionSnapshot, ExportRequest, JobStage, JobStatus, OutputKind
from export_service.ports.building import SessionEnded
from export_service.ports.jobs import OutputBuilt, RowsFetched, StageReached, WorkerFailed, WorkerFinished
from export_service.worker.export import run_export

ROWS = pd.DataFrame({"ID": [1, 2, 3], "NAME": ["Ana", "Bo", None], "SOLD_AT": [datetime(2026, 1, 5), None, None]})


class RecordingSource:
    method = "recording"

    def __init__(self, frame):
        self.frame = frame
        self.calls = []

    def fetch(self, sql, params, row_limit=None):
        self.calls.append((sql, params, row_limit))
        return self.frame


def snapshot(**changes) -> DefinitionSnapshot:
    values = dict(
        definition_id=1,
        name="Monthly sales",
        connection_name="DWH",
        sql_text="select * from sales where period = :period",
        output_xlsx=True,
        output_json=True,
        template_filename="sales.xlsx",
        template_sha256="abc",
        target_sheet="Data",
        start_cell="B3",
        write_headers=False,
        rows_per_sheet=1_000_000,
    )
    values.update(changes)
    return DefinitionSnapshot(**values)


def run(request, source=None):
    events = []
    run_export(request, source or RecordingSource(ROWS), OpenpyxlExcelWriter(), PandasExcelWriter(), PandasJsonWriter(), events.append)
    return events


def outputs(events):
    return {event.kind: event for event in events if isinstance(event, OutputBuilt)}


def stages(events):
    return list(dict.fromkeys(event.stage for event in events if isinstance(event, StageReached)))


def test_an_export_fetches_with_the_parameters_then_builds_both_outputs():
    source = RecordingSource(ROWS)
    request = ExportRequest(job_id=7, snapshot=snapshot(), params={"period": "2026-01"}, template=make_template())

    events = run(request, source)

    assert source.calls == [("select * from sales where period = :period", {"period": "2026-01"}, None)]
    assert stages(events) == [JobStage.FETCHING, JobStage.BUILDING_EXCEL, JobStage.BUILDING_JSON]
    fetched = next(event for event in events if isinstance(event, RowsFetched))
    assert (fetched.job_id, fetched.rows, fetched.columns, fetched.fetch_method) == (7, 3, 3, "recording")
    assert events[-1] == WorkerFinished(job_id=7)

    excel = outputs(events)[OutputKind.XLSX]
    sheet = openpyxl.load_workbook(BytesIO(excel.data))["Data"]
    assert [[cell.value for cell in row] for row in sheet["B3:D5"]] == [
        [1, "Ana", datetime(2026, 1, 5)],
        [2, "Bo", None],
        [3, None, None],
    ]
    assert (excel.size, excel.sheets) == (len(excel.data), 1)

    data = outputs(events)[OutputKind.JSON]
    assert json.loads(data.data)[0] == {"ID": 1, "NAME": "Ana", "SOLD_AT": "2026-01-05T00:00:00.000000"}
    assert data.size == len(data.data)


def test_a_definition_without_a_template_gets_a_plain_workbook_from_pandas():
    plain = snapshot(template_filename=None, template_sha256=None, target_sheet=None, start_cell="A2",
                     write_headers=True, output_json=False)

    events = run(ExportRequest(job_id=7, snapshot=plain, params={}, template=None))

    assert events[-1] == WorkerFinished(job_id=7)
    excel = outputs(events)[OutputKind.XLSX]
    workbook = openpyxl.load_workbook(BytesIO(excel.data))
    assert workbook.sheetnames == ["Data"]
    assert [[cell.value for cell in row] for row in workbook["Data"]["A1:C2"]] == [
        ["ID", "NAME", "SOLD_AT"],
        [1, "Ana", datetime(2026, 1, 5)],
    ]


def test_excel_progress_reaches_every_row():
    events = run(ExportRequest(job_id=7, snapshot=snapshot(output_json=False), params={}, template=make_template()))

    excel_progress = [event.rows_done for event in events if event_stage(event) == JobStage.BUILDING_EXCEL]
    assert excel_progress[-1] == 3


def event_stage(event):
    return event.stage if isinstance(event, StageReached) else None


def test_only_the_outputs_the_definition_asks_for_are_built():
    events = run(ExportRequest(job_id=7, snapshot=snapshot(output_xlsx=False, template_filename=None), params={}, template=None))

    assert stages(events) == [JobStage.FETCHING, JobStage.BUILDING_JSON]
    assert list(outputs(events)) == [OutputKind.JSON]


def test_outputs_can_be_measured_and_thrown_away():
    request = ExportRequest(job_id=7, snapshot=snapshot(), params={}, template=make_template(), keep_outputs=False)

    built = outputs(run(request))

    assert {kind: (event.data, event.size > 0) for kind, event in built.items()} == {
        OutputKind.XLSX: (None, True),
        OutputKind.JSON: (None, True),
    }


def test_an_error_while_building_fails_the_job_with_the_reason():
    request = ExportRequest(job_id=7, snapshot=snapshot(target_sheet="Gone"), params={}, template=make_template())

    events = run(request)

    failed = events[-1]
    assert isinstance(failed, WorkerFailed)
    assert (failed.job_id, failed.status, failed.error_type) == (7, JobStatus.FAILED_ERROR, "KeyError")
    assert "Gone" in failed.message
    assert not any(isinstance(event, WorkerFinished) for event in events)


def test_the_fake_source_makes_mixed_rows_up_to_the_row_limit():
    source = FakeDataSource(rows=50, columns=6)

    frame = source.fetch("select anything", {}, row_limit=20)

    assert frame.shape == (20, 6)
    assert source.method == "fake"
    kinds = {str(dtype) for dtype in frame.dtypes}
    assert len(kinds) >= 3, kinds
    assert frame.isna().any().any()
    assert source.fetch("select anything", {}).shape == (50, 6)


class SessionCuttingSource:
    method = "read_sql"

    def fetch(self, sql, params, row_limit=None):
        raise SessionEnded(after_seconds=750, detail="ORA-02396: exceeded maximum idle time, please connect again")


def test_oracle_cutting_the_session_fails_the_job_as_an_oracle_limit():
    request = ExportRequest(job_id=7, snapshot=snapshot(), params={}, template=make_template())

    failed = run(request, SessionCuttingSource())[-1]

    assert (failed.status, failed.error_type) == (JobStatus.FAILED_ORACLE_LIMIT, "SessionEnded")
    assert failed.message == (
        "Oracle cut the session after 12.5 min of fetching (ORA-02396: exceeded maximum idle time, please connect again)."
    )


def scheduled(tmp_path, **changes):
    return ExportRequest(job_id=7, snapshot=snapshot(**changes), params={}, template=make_template(),
                         keep_outputs=False, output_dir=str(tmp_path / "outputs" / "1"))


def test_a_scheduled_run_writes_each_output_under_its_partial_name(tmp_path):
    events = []
    run_export(scheduled(tmp_path), RecordingSource(ROWS), OpenpyxlExcelWriter(), PandasExcelWriter(), PandasJsonWriter(), events.append,
               disk=FakeDiskSpace(free=10**9))

    assert isinstance(events[-1], WorkerFinished)
    folder = tmp_path / "outputs" / "1"
    assert sorted(path.name for path in folder.iterdir()) == ["job-7.json.partial", "job-7.xlsx.partial"]
    assert all(event.data is None for event in outputs(events).values()), "nothing sent back to the main process"


def test_a_scheduled_run_without_room_for_its_file_fails_for_disk_space(tmp_path):
    disk = FakeDiskSpace(free=1_000)
    events = []
    run_export(scheduled(tmp_path), RecordingSource(ROWS), OpenpyxlExcelWriter(), PandasExcelWriter(), PandasJsonWriter(), events.append,
               disk=disk)

    failed = events[-1]
    assert isinstance(failed, WorkerFailed) and failed.status is JobStatus.FAILED_DISK
    assert "not enough disk space" in failed.message and "1,000 bytes free" in failed.message
    assert disk.asked == [tmp_path / "outputs" / "1"]
    assert list((tmp_path / "outputs" / "1").iterdir()) == []


def test_a_disk_that_fills_up_while_writing_also_fails_for_disk_space(tmp_path, monkeypatch):
    def full(self, data):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(Path, "write_bytes", full)
    events = []
    run_export(scheduled(tmp_path), RecordingSource(ROWS), OpenpyxlExcelWriter(), PandasExcelWriter(), PandasJsonWriter(), events.append,
               disk=FakeDiskSpace(free=10**9))

    assert events[-1].status is JobStatus.FAILED_DISK
