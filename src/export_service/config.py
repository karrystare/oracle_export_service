"""Service settings, read from environment variables or a `.env` file."""

from datetime import tzinfo
from pathlib import Path
from typing import Literal, Self
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import tzlocal
from pydantic import BaseModel, ByteSize, Field, SecretStr, ValidationError, field_validator, model_validator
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
    app_secret_key: SecretStr = SecretStr("")  # required: checked with the other required settings
    session_ttl_minutes: int = 480
    session_cookie_secure: bool = True
    # HTTPS: uvicorn serves it directly with a certificate and key, or a TLS proxy (IIS) sits in front
    # and its X-Forwarded-* headers are trusted from FORWARDED_ALLOW_IPS.
    ssl_certfile: Path | None = None
    ssl_keyfile: Path | None = None
    trust_proxy_headers: bool = False
    forwarded_allow_ips: str = "127.0.0.1"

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
    # For testing only: the service holds this much RAM while it runs, so Exports see a busy server.
    memory_ballast: ByteSize = ByteSize(0)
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
    metrics_retention_days: int = Field(default=30, ge=1)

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
    def _bundled_instant_client(self) -> Self:
        """The offline package may bring Oracle Instant Client in instantclient\\ next to run.bat (spec §12.1)."""
        if self.oracle_client_lib_dir is None and (APP_HOME / "instantclient").is_dir():
            self.oracle_client_lib_dir = APP_HOME / "instantclient"
        return self

    @model_validator(mode="after")
    def _required_settings(self) -> Self:
        """Every required setting that's missing, named at once rather than one per attempt to start."""
        problems = []
        secret = self.app_secret_key.get_secret_value()
        if not secret:
            problems.append("APP_SECRET_KEY is required.")
        elif len(secret) < MIN_SECRET_KEY_LENGTH:
            problems.append(f"APP_SECRET_KEY must be at least {MIN_SECRET_KEY_LENGTH} characters: use a long random value.")
        if self.auth_backend == "ldap":
            if not self.ldap_url:
                problems.append("LDAP_URL is required when AUTH_BACKEND=ldap.")
            searches = self.ldap_bind_dn and self.ldap_bind_password and self.ldap_base_dn
            if not self.ldap_user_dn_template and not searches:
                problems.append("Set LDAP_USER_DN_TEMPLATE for a direct bind, or LDAP_BIND_DN, LDAP_BIND_PASSWORD "
                                "and LDAP_BASE_DN to search first.")
        if self.data_source == "oracle" and not self.oracle_connections:
            problems.append("ORACLE_CONNECTIONS is required when DATA_SOURCE=oracle.")
        if bool(self.ssl_certfile) != bool(self.ssl_keyfile):
            problems.append("SSL_CERTFILE and SSL_KEYFILE go together: set both for HTTPS, or neither.")
        for name, path in (("SSL_CERTFILE", self.ssl_certfile), ("SSL_KEYFILE", self.ssl_keyfile)):
            if path is not None and not path.is_file():
                problems.append(f"{name}: there's no file at {path}.")
        if problems:
            raise ValueError("\n".join(problems))
        return self


MIN_SECRET_KEY_LENGTH = 16


def settings_problems(error: Exception) -> str:
    """A settings error as one line per problem, each naming the environment variable."""
    if not isinstance(error, ValidationError):
        return str(error)
    lines = []
    for problem in error.errors():
        message = problem["msg"].removeprefix("Value error, ")
        if problem["loc"]:
            name = "_".join(str(part) for part in problem["loc"]).upper()
            lines.append(f"{name}: {'is required.' if problem['type'] == 'missing' else message}")
        else:
            lines.extend(message.splitlines())
    return "\n".join(f"- {line}" for line in lines)


class SettingsInvalid(ValueError):
    """The settings can't be used; the message names every problem, one per line."""


def load_settings(**overrides) -> Settings:
    """Settings from the environment and .env, or SettingsInvalid naming everything wrong with them.

    Pydantic checks the settings that depend on each other only once every value is valid, so a bad
    value (WORKER_MAX=40) would hide a missing APP_SECRET_KEY until the next attempt to start. When a
    value is bad, the check runs again with that setting at its default, to name the rest too.
    """
    try:
        return Settings(**overrides)
    except ValidationError as error:
        problems = settings_problems(error).splitlines()
        bad = {str(problem["loc"][0]) for problem in error.errors() if problem["loc"]}
        if bad:
            defaults = {name: Settings.model_fields[name].get_default(call_default_factory=True) for name in bad}
            try:
                Settings(**{**overrides, **defaults})
            except ValidationError as rest:
                problems += [line for line in settings_problems(rest).splitlines() if line not in problems]
        raise SettingsInvalid("\n".join(problems)) from None


def uvicorn_options(settings: Settings) -> dict:
    """How uvicorn serves the app: HTTPS when a certificate is set, proxy headers only when trusted."""
    options = {
        "host": settings.host,
        "port": settings.port,
        # The app writes its own JSON logs, one access line per request: uvicorn's own are off.
        "log_config": None,
        "access_log": False,
        "proxy_headers": settings.trust_proxy_headers,
        "forwarded_allow_ips": settings.forwarded_allow_ips,
    }
    if settings.ssl_certfile and settings.ssl_keyfile:
        options.update(ssl_certfile=str(settings.ssl_certfile), ssl_keyfile=str(settings.ssl_keyfile))
    return options
