"""Service settings, read from environment variables or a `.env` file."""

from datetime import tzinfo
from pathlib import Path
from typing import Literal, Self
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import tzlocal
from pydantic import BaseModel, ByteSize, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# The folder that holds the package's parent folder: the project root in a
# source checkout (src/export_service) and the bundle root in an offline
# package (app/export_service).
APP_HOME = Path(__file__).resolve().parents[2]


class OracleConnection(BaseModel):
    """One entry of ORACLE_CONNECTIONS. The password lives only in the environment, never in SQLite."""

    dsn: str
    user: str
    password: SecretStr


class Settings(BaseSettings):
    # .env lives in the app folder, whatever folder the service is started from.
    model_config = SettingsConfigDict(env_file=APP_HOME / ".env", extra="ignore")

    host: str = "127.0.0.1"
    port: int = 8000

    var_dir: Path = Field(default=APP_HOME / "var")

    # Signs session cookies. Keep it secret and stable: changing it logs everyone out.
    app_secret_key: SecretStr
    session_ttl_minutes: int = 480
    session_cookie_secure: bool = True

    local_admin_username: str = "admin"
    # Used only the first time the service starts, to create the Local Admin.
    local_admin_initial_password: SecretStr | None = None

    # Who people are. "fake" is for demo mode and tests: no LDAP server needed.
    auth_backend: Literal["ldap", "fake"] = "ldap"
    ldap_url: str | None = None
    ldap_use_ssl: bool = False
    ldap_timeout_seconds: float = 10
    # LDAPS server certificates are checked against the Windows certificate store; a PEM file here adds CAs.
    ldap_ca_certs_file: Path | None = None
    # Either a direct bind, built from this template ("{username}" is replaced) ...
    ldap_user_dn_template: str | None = None
    # ... or a service account that searches for the person first.
    ldap_bind_dn: str | None = None
    ldap_bind_password: SecretStr | None = None
    ldap_base_dn: str | None = None
    ldap_user_filter: str = "(sAMAccountName={username})"
    # With AUTH_BACKEND=fake, any username logs in with this password (and still needs approval).
    demo_password: SecretStr = SecretStr("demo")

    # Oracle connections by name, as JSON: {"DWH": {"dsn": "...", "user": "...", "password": "..."}}
    oracle_connections: dict[str, OracleConnection] = Field(default_factory=dict)

    # Where rows come from. "fake" is for demo mode and tests: made-up rows, no Oracle needed.
    data_source: Literal["oracle", "fake"] = "oracle"
    # Oracle Instant Client folder for thick mode. Empty: found on PATH.
    oracle_client_lib_dir: Path | None = None
    # How rows get into pandas: read_sql (pandas reads a cursor) or arrow (oracledb fetch_df_all, less memory).
    oracle_fetch_method: Literal["read_sql", "arrow"] = "read_sql"
    # Rows per round trip to Oracle.
    oracle_fetch_arraysize: int = Field(default=5000, ge=1)
    # Ramp Tests: narrowing down stops once the last pass and the first failure are fewer rows apart than this.
    narrow_resolution: int = Field(default=50_000, ge=1)
    # Schedules: how often the poller looks for due runs, the time zone cron expressions are read in
    # (an IANA name like Asia/Bangkok; empty: the server's own), and where Latest Outputs are kept
    # (empty: VAR_DIR\outputs).
    schedule_poll_seconds: float = Field(default=30, gt=0)
    schedule_timezone: str | None = None
    output_dir: Path | None = None
    # With DATA_SOURCE=fake, every query returns this many made-up rows and columns.
    fake_rows: int = Field(default=100_000, ge=0)
    fake_columns: int = Field(default=12, ge=1)

    # How many Jobs run at once, each in its own Worker process.
    worker_max: int = Field(default=4, ge=1, le=32)
    # Each Worker's Memory Cap is the server's RAM minus this (sizes like 4GiB or 4096MiB work).
    memory_reserve: ByteSize = ByteSize(4 * 1024**3)
    # A queued Job waits while the server has less than this available.
    min_host_free_memory: ByteSize = ByteSize(1024**3)
    # How often the watchdog reads each Worker's memory, in seconds.
    watchdog_interval: float = Field(default=0.25, gt=0)
    # A Job running longer than this is killed (failed_timeout).
    job_max_seconds: int = Field(default=4 * 3600, ge=1)
    # On shutdown, running Jobs get this long to finish before they're killed (failed_shutdown).
    shutdown_grace_seconds: float = Field(default=30, ge=0)
    # Export Outputs wait in memory this long, within this many bytes in total (oldest go first).
    result_ttl_minutes: int = Field(default=30, ge=1)
    result_store_max_bytes: ByteSize = ByteSize(2 * 1024**3)

    log_level: str = "INFO"
    log_file_max_bytes: int = 10 * 1024 * 1024
    log_file_backups: int = 5

    @property
    def schedule_zone(self) -> tzinfo:
        """The zone cron expressions and date tokens are read in."""
        return ZoneInfo(self.schedule_timezone) if self.schedule_timezone else tzlocal.get_localzone()

    @field_validator("schedule_timezone")
    @classmethod
    def _known_time_zone(cls, value: str | None) -> str | None:
        if value:
            try:
                ZoneInfo(value)
            except (ZoneInfoNotFoundError, ValueError):
                raise ValueError(f"{value!r} isn't a time zone. Use an IANA name like Asia/Bangkok.") from None
        return value

    @model_validator(mode="after")
    def _ldap_is_configured(self) -> Self:
        if self.auth_backend != "ldap":
            return self
        if not self.ldap_url:
            raise ValueError("LDAP_URL is required when AUTH_BACKEND=ldap.")
        searches = self.ldap_bind_dn and self.ldap_bind_password and self.ldap_base_dn
        if not self.ldap_user_dn_template and not searches:
            raise ValueError(
                "Set LDAP_USER_DN_TEMPLATE for a direct bind, or LDAP_BIND_DN, LDAP_BIND_PASSWORD "
                "and LDAP_BASE_DN to search first."
            )
        return self
