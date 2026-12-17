"""Composition root: the only place that knows which concrete adapter backs each port."""

from dataclasses import dataclass
from datetime import timedelta

from export_service.adapters.runtime.clock import SystemClock
from export_service.adapters.runtime.environment import RuntimePaths
from export_service.adapters.security.argon2_hasher import Argon2PasswordHasher
from export_service.adapters.sqlite.accounts import SqliteAccountRepository
from export_service.adapters.sqlite.audit import SqliteAuditLog
from export_service.adapters.sqlite.database import Database
from export_service.config import Settings
from export_service.ports.accounts import AccountRepository
from export_service.ports.audit import AuditLog
from export_service.ports.clock import Clock
from export_service.services.auth import AuthService
from export_service.web.session import SessionCookies


@dataclass
class Container:
    settings: Settings
    paths: RuntimePaths
    clock: Clock
    database: Database
    accounts: AccountRepository
    audit: AuditLog
    auth: AuthService
    sessions: SessionCookies


def build_container(settings: Settings, clock: Clock | None = None) -> Container:
    clock = clock or SystemClock()
    paths = RuntimePaths.under(settings.var_dir)
    database = Database(paths.database_file)
    accounts = SqliteAccountRepository(database)
    audit = SqliteAuditLog(database)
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
            hasher=Argon2PasswordHasher(),
            clock=clock,
            local_admin_username=settings.local_admin_username,
            local_admin_initial_password=initial_password.get_secret_value() if initial_password else None,
        ),
        sessions=SessionCookies(
            secret_key=settings.app_secret_key.get_secret_value(),
            ttl=timedelta(minutes=settings.session_ttl_minutes),
            clock=clock,
            secure=settings.session_cookie_secure,
        ),
    )
