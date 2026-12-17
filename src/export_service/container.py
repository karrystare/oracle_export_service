"""Composition root: the only place that knows which concrete adapter backs each port."""

from dataclasses import dataclass
from datetime import timedelta

from export_service.adapters.excel.template_inspector import OpenpyxlTemplateInspector
from export_service.adapters.fakes.authenticator import FakeAuthenticator
from export_service.adapters.ldap.authenticator import LdapAuthenticator, LdapConfig
from export_service.adapters.runtime.clock import SystemClock
from export_service.adapters.runtime.environment import RuntimePaths
from export_service.adapters.security.argon2_hasher import Argon2PasswordHasher
from export_service.adapters.sqlite.accounts import SqliteAccountRepository
from export_service.adapters.sqlite.audit import SqliteAuditLog
from export_service.adapters.sqlite.database import Database
from export_service.adapters.sqlite.definitions import SqliteDefinitionRepository
from export_service.config import Settings
from export_service.ports.accounts import AccountRepository
from export_service.ports.audit import AuditLog
from export_service.ports.clock import Clock
from export_service.ports.directory import Authenticator
from export_service.ports.security import PasswordHasher
from export_service.services.access import AccessAdminService
from export_service.services.auth import AuthService
from export_service.services.definitions import DefinitionService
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
    access: AccessAdminService
    definitions: DefinitionService
    sessions: SessionCookies


def build_container(
    settings: Settings,
    clock: Clock | None = None,
    authenticator: Authenticator | None = None,
    hasher: PasswordHasher | None = None,
) -> Container:
    """Wire every adapter and service. Tests may pass a fake clock, authenticator or a cheaper hasher."""
    clock = clock or SystemClock()
    authenticator = authenticator or _authenticator(settings)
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
            directory=authenticator,
            hasher=hasher or Argon2PasswordHasher(),
            clock=clock,
            local_admin_username=settings.local_admin_username,
            local_admin_initial_password=initial_password.get_secret_value() if initial_password else None,
        ),
        access=AccessAdminService(accounts=accounts, audit=audit, clock=clock),
        definitions=DefinitionService(
            definitions=SqliteDefinitionRepository(database),
            audit=audit,
            clock=clock,
            inspector=OpenpyxlTemplateInspector(),
            connection_names=list(settings.oracle_connections),
        ),
        sessions=SessionCookies(
            secret_key=settings.app_secret_key.get_secret_value(),
            ttl=timedelta(minutes=settings.session_ttl_minutes),
            clock=clock,
            secure=settings.session_cookie_secure,
        ),
    )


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
        )
    )
