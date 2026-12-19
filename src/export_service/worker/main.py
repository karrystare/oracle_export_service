"""The Worker's entry point in its child process: build the adapters, run the Export, report back.

Events go back over a one-way pipe. An Output's bytes follow its event as a raw message, so they
aren't pickled into a second copy.
"""

from dataclasses import replace
from multiprocessing.connection import Connection

from export_service.adapters.excel.plain_writer import PandasExcelWriter
from export_service.adapters.excel.template_writer import OpenpyxlExcelWriter
from export_service.adapters.fakes.data_source import FakeDataSource
from export_service.adapters.json.writer import PandasJsonWriter
from export_service.adapters.runtime.disk_space import ShutilDiskSpace
from export_service.adapters.runtime.system_monitor import own_peak_memory
from export_service.domain.jobs import ExportRequest
from export_service.ports.building import DataSource
from export_service.ports.jobs import OutputBuilt, WorkerEvent
from export_service.worker.config import WorkerConfig
from export_service.worker.export import run_export

EVENT = "event"
OUTPUT = "output"  # the Output's bytes come next, as their own message


def run_in_child(request: ExportRequest, config: WorkerConfig, connection: Connection) -> None:
    def report(event: WorkerEvent) -> None:
        if isinstance(event, OutputBuilt) and event.data is not None:
            connection.send((OUTPUT, replace(event, data=None)))
            connection.send_bytes(event.data)
        else:
            connection.send((EVENT, event))

    try:
        run_export(request, _data_source(config), OpenpyxlExcelWriter(), PandasExcelWriter(), PandasJsonWriter(), report,
                   config.progress_interval_seconds, peak_memory=own_peak_memory, disk=ShutilDiskSpace())
    finally:
        connection.close()


def _data_source(config: WorkerConfig) -> DataSource:
    if config.data_source == "fake":
        return FakeDataSource(rows=config.fake_rows, columns=config.fake_columns)
    from export_service.adapters.oracle.data_source import OracleClient, OracleDataSource

    return OracleDataSource(
        OracleClient(lib_dir=config.oracle_client_lib_dir, arraysize=config.oracle_fetch_arraysize),
        connection_name=config.connection_name,
        dsn=config.oracle_dsn,
        user=config.oracle_user,
        password=config.oracle_password,
        fetch_method=config.oracle_fetch_method,
    )
