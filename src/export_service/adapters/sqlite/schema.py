"""The service's schema, as numbered migrations. Later tickets append to this list; never edit a released one."""

from export_service.adapters.sqlite.migrations import Migration

MIGRATIONS: list[Migration] = [
    Migration(
        1,
        """
        CREATE TABLE accounts (
            id                   INTEGER PRIMARY KEY,
            username             TEXT    NOT NULL UNIQUE COLLATE NOCASE,
            source               TEXT    NOT NULL CHECK (source IN ('local', 'ldap')),
            status               TEXT    NOT NULL CHECK (status IN ('pending', 'approved', 'rejected', 'disabled')),
            role                 TEXT             CHECK (role IN ('admin', 'user')),
            display_name         TEXT,
            email                TEXT,
            password_hash        TEXT,
            must_change_password INTEGER NOT NULL DEFAULT 0,
            created_at           TEXT    NOT NULL,
            last_login_at        TEXT
        );

        CREATE TABLE audit_log (
            id               INTEGER PRIMARY KEY,
            ts               TEXT    NOT NULL,
            actor_account_id INTEGER REFERENCES accounts (id),
            action           TEXT    NOT NULL,
            target_type      TEXT,
            target_id        INTEGER,
            details          TEXT    NOT NULL DEFAULT '{}'
        );
        CREATE INDEX audit_log_ts ON audit_log (ts);
        """,
    ),
    Migration(
        2,
        """
        ALTER TABLE accounts ADD COLUMN requested_at TEXT;
        ALTER TABLE accounts ADD COLUMN decided_by INTEGER REFERENCES accounts (id);
        ALTER TABLE accounts ADD COLUMN decided_at TEXT;
        CREATE INDEX accounts_status ON accounts (status);
        """,
    ),
]
