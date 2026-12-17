"""What a Worker process is told when it starts. A child process can't share live objects, so it
rebuilds its own adapters from this."""

from dataclasses import dataclass, field
from typing import Literal


@dataclass(frozen=True)
class WorkerConfig:
    data_source: Literal["oracle", "fake"]
    fake_rows: int = 0
    fake_columns: int = 1
    oracle_client_lib_dir: str | None = None
    oracle_fetch_method: Literal["read_sql", "arrow"] = "read_sql"
    oracle_fetch_arraysize: int = 5000
    # The one connection this Job uses. The password travels to the child process in memory only.
    connection_name: str | None = None
    oracle_dsn: str | None = None
    oracle_user: str | None = None
    oracle_password: str | None = field(default=None, repr=False)
    progress_interval_seconds: float = 0.5
