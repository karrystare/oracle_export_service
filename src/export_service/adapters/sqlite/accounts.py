"""Accounts stored in SQLite. Times are stored as ISO-8601 UTC strings."""

import sqlite3
from contextlib import closing
from datetime import datetime

from export_service.adapters.sqlite.database import Database
from export_service.domain.accounts import Account, AccountSource, AccountStatus, NewAccount, Role

_COLUMNS = (
    "id, username, source, status, role, display_name, email, password_hash, "
    "must_change_password, last_login_at, requested_at, decided_by, decided_at"
)


class SqliteAccountRepository:
    def __init__(self, database: Database) -> None:
        self._db = database

    def get(self, account_id: int) -> Account | None:
        return self._fetch_one(f"SELECT {_COLUMNS} FROM accounts WHERE id = ?", (account_id,))

    def get_by_username(self, username: str) -> Account | None:
        return self._fetch_one(f"SELECT {_COLUMNS} FROM accounts WHERE username = ?", (username,))

    def add(self, account: NewAccount, created_at: datetime) -> Account:
        with closing(self._db.connect()) as conn:
            cursor = conn.execute(
                "INSERT INTO accounts (username, source, status, role, display_name, email, "
                "password_hash, must_change_password, created_at, requested_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    account.username,
                    account.source.value,
                    account.status.value,
                    account.role.value if account.role else None,
                    account.display_name,
                    account.email,
                    account.password_hash,
                    int(account.must_change_password),
                    created_at.isoformat(),
                    _iso(account.requested_at),
                ),
            )
            new_id = cursor.lastrowid
        created = self.get(new_id)
        assert created is not None
        return created

    def set_password(self, account_id: int, password_hash: str, must_change_password: bool) -> None:
        self._execute(
            "UPDATE accounts SET password_hash = ?, must_change_password = ? WHERE id = ?",
            (password_hash, int(must_change_password), account_id),
        )

    def record_login(self, account_id: int, at: datetime) -> None:
        self._execute("UPDATE accounts SET last_login_at = ? WHERE id = ?", (at.isoformat(), account_id))

    def set_access(
        self,
        account_id: int,
        status: AccountStatus,
        role: Role | None,
        decided_by: int | None = None,
        decided_at: datetime | None = None,
    ) -> None:
        self._execute(
            "UPDATE accounts SET status = ?, role = ?, decided_by = ?, decided_at = ? WHERE id = ?",
            (status.value, role.value if role else None, decided_by, _iso(decided_at), account_id),
        )

    def update_profile(self, account_id: int, display_name: str | None, email: str | None) -> None:
        self._execute(
            "UPDATE accounts SET display_name = ?, email = ? WHERE id = ?", (display_name, email, account_id)
        )

    def with_status(self, status: AccountStatus) -> list[Account]:
        with closing(self._db.connect()) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                f"SELECT {_COLUMNS} FROM accounts WHERE status = ? ORDER BY COALESCE(requested_at, created_at), id",
                (status.value,),
            ).fetchall()
        return [_to_account(row) for row in rows]

    def count_with_status(self, status: AccountStatus) -> int:
        with closing(self._db.connect()) as conn:
            return conn.execute("SELECT COUNT(*) FROM accounts WHERE status = ?", (status.value,)).fetchone()[0]

    def _execute(self, sql: str, params: tuple) -> None:
        with closing(self._db.connect()) as conn:
            conn.execute(sql, params)

    def _fetch_one(self, sql: str, params: tuple) -> Account | None:
        with closing(self._db.connect()) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(sql, params).fetchone()
        return _to_account(row) if row else None


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _time(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def _to_account(row: sqlite3.Row) -> Account:
    return Account(
        id=row["id"],
        username=row["username"],
        source=AccountSource(row["source"]),
        status=AccountStatus(row["status"]),
        role=Role(row["role"]) if row["role"] else None,
        display_name=row["display_name"],
        email=row["email"],
        password_hash=row["password_hash"],
        must_change_password=bool(row["must_change_password"]),
        last_login_at=_time(row["last_login_at"]),
        requested_at=_time(row["requested_at"]),
        decided_by=row["decided_by"],
        decided_at=_time(row["decided_at"]),
    )
