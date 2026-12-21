"""Composition root: the only place that knows which concrete adapter backs each port."""

from dataclasses import dataclass
from datetime import timedelta
from functools import partial
from typing import TYPE_CHECKING

from export_service.adapters.excel.template_inspector import OpenpyxlTemplateInspector
from export_service.adapters.fakes.authenticator import FakeAuthenticator
from export_service.adapters.ldap.authenticator import LdapAuthenticator, LdapConfig
from export_service.adapters.runtime.clock import SystemClock
from export_service.adapters.files.output_files import LocalOutputFiles
from export_service.adapters.runtime.environment import RuntimePaths
from export_service.adapters.runtime.poller import Poller
from export_service.adapters.runtime.process_runner import ProcessJobRunner
from export_service.adapters.runtime.result_store import InMemoryResultStore
from export_service.adapters.runtime.system_monitor import PsutilSystemMonitor
from export_service.adapters.security.argon2_hasher import Argon2PasswordHasher
from export_service.adapters.sqlite.accounts import SqliteAccountRepository
from export_service.adapters.sqlite.audit import SqliteAuditLog
from export_service.adapters.sqlite.database import Database
from export_service.adapters.runtime.disk_space import ShutilDiskSpace
from export_service.adapters.sqlite.dashboard import SqliteDashboardQueries
from export_service.adapters.sqlite.definitions import SqliteDefinitionRepository
from export_service.adapters.sqlite.http_metrics import SqliteHttpMetricsStore
from export_service.adapters.sqlite.jobs import SqliteJobRepository
from export_service.adapters.sqlite.ramp import SqliteRampTestRepository
from export_service.adapters.sqlite.schedules import SqliteLatestOutputRepository, SqliteScheduleRepository
from export_service.config import Settings
from export_service.ports.accounts import AccountRepository
from export_service.ports.audit import AuditLog
from export_service.ports.clock import Clock
from export_service.ports.directory import Authenticator
from export_service.ports.health import HealthCheck
from export_service.ports.jobs import JobRunner
from export_service.ports.security import PasswordHasher
from export_service.ports.system import DiskSpace, SystemMonitor
from export_service.services.access import AccessAdminService
from export_service.services.auth import AuthService
from export_service.services.dashboard import DashboardService
from export_service.services.definitions import DefinitionService
from export_service.services.housekeeping import Housekeeping
from export_service.services.http_metrics import HttpMetricsService
from export_service.services.jobs import JobService
from export_service.services.latest_outputs import LatestOutputService
from export_service.services.ramp import RampService
from export_service.services.readiness import ReadinessService
from export_service.services.schedules import ScheduleService
from export_service.web.session import SessionCookies
from export_service.worker.config import WorkerConfig
from export_service.worker.main import run_in_child

if TYPE_CHECKING:
    from export_service.adapters.oracle.data_source import OracleClient


# How often request metrics are written out (and the daily cleanup is checked for).
HOUSEKEEPING_SECONDS = 15


@dataclass
class Container:
    settings: Settings
    paths: RuntimePaths
    clock: Clock
    database: Database
    accounts: AccountRepository
    audit: AuditLog
    auth: AuthService
    access: AccessAdminService
    definitions: DefinitionService
    jobs: JobService
    ramps: RampService
    latest_outputs: LatestOutputService
    schedules: ScheduleService
    schedule_poller: Poller
    http_metrics: HttpMetricsService
    housekeeping: Housekeeping
    housekeeping_poller: Poller
    dashboard: DashboardService
    sessions: SessionCookies
    readiness: ReadinessService
    # The RAM held while serving when MEMORY_BALLAST is set, to simulate a busy server.
    memory_ballast: bytearray | None = None


def build_container(
    settings: Settings,
    clock: Clock | None = None,
    authenticator: Authenticator | None = None,
    hasher: PasswordHasher | None = None,
    job_runner: JobRunner | None = None,
    monitor: SystemMonitor | None = None,
    oracle_client: "OracleClient | None" = None,
    disk: DiskSpace | None = None,
) -> Container:
    """Wire every adapter and service.

    Tests may pass a fake clock, authenticator, job runner, system monitor, disk, Oracle client or a cheaper
    hasher.
    """
    clock = clock or SystemClock()
    monitor = monitor or PsutilSystemMonitor()
    authenticator = authenticator or _authenticator(settings)
    paths = RuntimePaths.under(settings.var_dir, settings.output_dir)
    database = Database(paths.database_file)
    accounts = SqliteAccountRepository(database)
    audit = SqliteAuditLog(database)
    definition_store = SqliteDefinitionRepository(database)
    job_log = SqliteJobRepository(database)
    jobs = JobService(
        jobs=job_log,
        definitions=definition_store,
        runner=job_runner or _job_runner(settings, monitor),
        results=InMemoryResultStore(
            clock, ttl=timedelta(minutes=settings.result_ttl_minutes), max_bytes=settings.result_store_max_bytes
        ),
        clock=clock,
        audit=audit,
        monitor=monitor,
        memory_reserve=settings.memory_reserve,
        shutdown_grace_seconds=settings.shutdown_grace_seconds,
    )
    definitions = DefinitionService(
        definitions=definition_store,
        audit=audit,
        clock=clock,
        inspector=OpenpyxlTemplateInspector(),
        connection_names=list(settings.oracle_connections),
    )
    latest_outputs = LatestOutputService(SqliteLatestOutputRepository(database), LocalOutputFiles(paths.outputs_dir),
                                         job_log, definition_store, jobs)
    schedules = ScheduleService(SqliteScheduleRepository(database), definition_store, jobs, latest_outputs, audit,
                                clock, settings.schedule_zone)
    definitions.when_deleted(schedules.on_definition_deleted)
    http_store = SqliteHttpMetricsStore(database)
    http_metrics = HttpMetricsService(http_store, clock)
    housekeeping = Housekeeping(http_metrics, http_store, job_log, clock, settings.metrics_retention_days)
    dashboard = DashboardService(SqliteDashboardQueries(database), schedules, http_metrics, monitor,
                                 disk or ShutilDiskSpace(), clock, settings.schedule_zone, settings.worker_max,
                                 paths.outputs_dir)
    initial_password = settings.local_admin_initial_password
    return Container(
        settings=settings,
        paths=paths,
        clock=clock,
        database=database,
        accounts=accounts,
        audit=audit,
        auth=AuthService(
            accounts=accounts,
            audit=audit,
            directory=authenticator,
            hasher=hasher or Argon2PasswordHasher(),
            clock=clock,
            local_admin_username=settings.local_admin_username,
            local_admin_initial_password=initial_password.get_secret_value() if initial_password else None,
        ),
        access=AccessAdminService(accounts=accounts, audit=audit, clock=clock, queued_exports=jobs),
        definitions=definitions,
        jobs=jobs,
        ramps=RampService(
            ramps=SqliteRampTestRepository(database),
            jobs=jobs,
            job_log=job_log,
            definitions=definition_store,
            audit=audit,
            clock=clock,
            fetch_method="fake" if settings.data_source == "fake" else settings.oracle_fetch_method,
            is_demo=settings.data_source == "fake",
            narrow_resolution=settings.narrow_resolution,
        ),
        latest_outputs=latest_outputs,
        schedules=schedules,
        schedule_poller=Poller(schedules.poll, settings.schedule_poll_seconds, "schedule-poller"),
        http_metrics=http_metrics,
        housekeeping=housekeeping,
        dashboard=dashboard,
        housekeeping_poller=Poller(housekeeping.tick, HOUSEKEEPING_SECONDS, "housekeeping"),
        sessions=SessionCookies(
            secret_key=settings.app_secret_key.get_secret_value(),
            ttl=timedelta(minutes=settings.session_ttl_minutes),
            clock=clock,
            secure=settings.session_cookie_secure,
        ),
        readiness=ReadinessService(_health_checks(settings, database, authenticator, oracle_client), clock),
    )


def _job_runner(settings: Settings, monitor: SystemMonitor) -> JobRunner:
    lib_dir = str(settings.oracle_client_lib_dir) if settings.oracle_client_lib_dir else None

    def config_for(connection_name: str) -> WorkerConfig:
        connection = settings.oracle_connections.get(connection_name)
        return WorkerConfig(
            data_source=settings.data_source,
            fake_rows=settings.fake_rows,
            fake_columns=settings.fake_columns,
            oracle_client_lib_dir=lib_dir,
            oracle_fetch_method=settings.oracle_fetch_method,
            oracle_fetch_arraysize=settings.oracle_fetch_arraysize,
            connection_name=connection_name,
            oracle_dsn=connection.dsn if connection else None,
            oracle_user=connection.user if connection else None,
            oracle_password=connection.password.get_secret_value() if connection else None,
        )

    return ProcessJobRunner(
        target=run_in_child,
        config_for=config_for,
        max_workers=settings.worker_max,
        monitor=monitor,
        watchdog_interval=settings.watchdog_interval,
        job_max_seconds=settings.job_max_seconds,
        min_free_memory=settings.min_host_free_memory,
    )


def _health_checks(
    settings: Settings, database: Database, authenticator: Authenticator, oracle_client: "OracleClient | None"
) -> list[HealthCheck]:
    checks = [HealthCheck("sqlite", database.check)]
    if settings.data_source == "oracle":
        if oracle_client is None:
            # Imported only here: in demo mode the main process never loads the Oracle driver.
            from export_service.adapters.oracle.data_source import OracleClient

            lib_dir = str(settings.oracle_client_lib_dir) if settings.oracle_client_lib_dir else None
            oracle_client = OracleClient(lib_dir=lib_dir, arraysize=settings.oracle_fetch_arraysize)
        for name, connection in settings.oracle_connections.items():
            ping = partial(oracle_client.ping, connection.dsn, connection.user, connection.password.get_secret_value())
            checks.append(HealthCheck(f"oracle:{name}", ping))
    if isinstance(authenticator, LdapAuthenticator):
        checks.append(HealthCheck("ldap", authenticator.check))
    return checks


def _authenticator(settings: Settings) -> Authenticator:
    if settings.auth_backend == "fake":
        return FakeAuthenticator(any_password=settings.demo_password.get_secret_value())
    bind_password = settings.ldap_bind_password
    return LdapAuthenticator(
        LdapConfig(
            url=settings.ldap_url or "",
            use_ssl=settings.ldap_use_ssl,
            timeout_seconds=settings.ldap_timeout_seconds,
            user_dn_template=settings.ldap_user_dn_template,
            bind_dn=settings.ldap_bind_dn,
            bind_password=bind_password.get_secret_value() if bind_password else None,
            base_dn=settings.ldap_base_dn,
            user_filter=settings.ldap_user_filter,
            ca_certs_file=str(settings.ldap_ca_certs_file) if settings.ldap_ca_certs_file else None,
        )
    )
