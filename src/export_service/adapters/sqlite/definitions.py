"""Definitions stored in SQLite, Templates included (as BLOBs). Deleting only sets deleted_at."""

import sqlite3
from contextlib import closing
from datetime import datetime

from export_service.adapters.sqlite.database import Database
from export_service.domain.definitions import Definition, StoredDefinition, TemplateFile

_SELECT = """
    SELECT d.id, d.name, d.description, d.connection_name, d.sql_text, d.output_xlsx, d.output_json,
           d.template_filename, d.template_sha256, d.target_sheet, d.start_cell, d.write_headers,
           d.rows_per_sheet, d.created_by, d.created_at, d.updated_by, d.updated_at, d.deleted_at,
           COALESCE(a.display_name, a.username) AS updated_by_name
    FROM definitions d LEFT JOIN accounts a ON a.id = d.updated_by
"""

_FIELDS = (
    "name, description, connection_name, sql_text, output_xlsx, output_json, target_sheet, "
    "start_cell, write_headers, rows_per_sheet"
)


class SqliteDefinitionRepository:
    def __init__(self, database: Database) -> None:
        self._db = database

    def add(
        self, definition: StoredDefinition, template: TemplateFile | None, sha256: str | None, by: int, at: datetime
    ) -> Definition:
        with closing(self._db.connect()) as conn:
            cursor = conn.execute(
                f"INSERT INTO definitions ({_FIELDS}, template_blob, template_filename, template_sha256, "
                "created_by, created_at, updated_by, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    *_values(definition),
                    template.data if template else None,
                    template.filename if template else None,
                    sha256,
                    by,
                    at.isoformat(),
                    by,
                    at.isoformat(),
                ),
            )
            new_id = cursor.lastrowid
        created = self.get(new_id)
        assert created is not None
        return created

    def update(
        self,
        definition_id: int,
        definition: StoredDefinition,
        template: TemplateFile | None,
        sha256: str | None,
        by: int,
        at: datetime,
        remove_template: bool = False,
    ) -> Definition:
        assignments = ", ".join(f"{field.strip()} = ?" for field in _FIELDS.split(","))
        params: list = [*_values(definition), by, at.isoformat()]
        template_sql = ""
        if template is not None:
            template_sql = ", template_blob = ?, template_filename = ?, template_sha256 = ?"
            params += [template.data, template.filename, sha256]
        elif remove_template:
            template_sql = ", template_blob = NULL, template_filename = NULL, template_sha256 = NULL"
        with closing(self._db.connect()) as conn:
            conn.execute(
                f"UPDATE definitions SET {assignments}, updated_by = ?, updated_at = ?{template_sql} WHERE id = ?",
                (*params, definition_id),
            )
        updated = self.get(definition_id)
        assert updated is not None
        return updated

    def get(self, definition_id: int, include_deleted: bool = False) -> Definition | None:
        where = "WHERE d.id = ?" + ("" if include_deleted else " AND d.deleted_at IS NULL")
        rows = self._query(f"{_SELECT} {where}", (definition_id,))
        return rows[0] if rows else None

    def find(self, search: str = "", connection: str | None = None) -> list[Definition]:
        clauses, params = ["d.deleted_at IS NULL"], []
        if search:
            # LIKE is case-insensitive for ASCII in SQLite; escape its wildcards in what was typed.
            pattern = "%" + search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            clauses.append("(d.name LIKE ? ESCAPE '\\' OR d.sql_text LIKE ? ESCAPE '\\')")
            params += [pattern, pattern]
        if connection:
            clauses.append("d.connection_name = ?")
            params.append(connection)
        return self._query(f"{_SELECT} WHERE {' AND '.join(clauses)} ORDER BY d.name COLLATE NOCASE", tuple(params))

    def name_taken(self, name: str, except_id: int | None = None) -> bool:
        with closing(self._db.connect()) as conn:
            row = conn.execute(
                "SELECT 1 FROM definitions WHERE name = ? AND deleted_at IS NULL AND id IS NOT ?",
                (name, except_id),
            ).fetchone()
        return row is not None

    def template(self, definition_id: int) -> TemplateFile | None:
        with closing(self._db.connect()) as conn:
            row = conn.execute(
                "SELECT template_filename, template_blob FROM definitions WHERE id = ?", (definition_id,)
            ).fetchone()
        if row is None or row[1] is None:
            return None
        return TemplateFile(row[0], bytes(row[1]))

    def soft_delete(self, definition_id: int, by: int, at: datetime) -> None:
        with closing(self._db.connect()) as conn:
            conn.execute(
                "UPDATE definitions SET deleted_at = ?, deleted_by = ? WHERE id = ? AND deleted_at IS NULL",
                (at.isoformat(), by, definition_id),
            )

    def _query(self, sql: str, params: tuple) -> list[Definition]:
        with closing(self._db.connect()) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(sql, params).fetchall()
        return [_to_definition(row) for row in rows]


def _values(definition: StoredDefinition) -> tuple:
    return (
        definition.name,
        definition.description,
        definition.connection_name,
        definition.sql_text,
        int(definition.output_xlsx),
        int(definition.output_json),
        definition.target_sheet,
        definition.start_cell,
        int(definition.write_headers),
        definition.rows_per_sheet,
    )


def _to_definition(row: sqlite3.Row) -> Definition:
    return Definition(
        id=row["id"],
        name=row["name"],
        description=row["description"],
        connection_name=row["connection_name"],
        sql_text=row["sql_text"],
        output_xlsx=bool(row["output_xlsx"]),
        output_json=bool(row["output_json"]),
        template_filename=row["template_filename"],
        template_sha256=row["template_sha256"],
        target_sheet=row["target_sheet"],
        start_cell=row["start_cell"],
        write_headers=bool(row["write_headers"]),
        rows_per_sheet=row["rows_per_sheet"],
        created_by=row["created_by"],
        created_at=datetime.fromisoformat(row["created_at"]),
        updated_by=row["updated_by"],
        updated_at=datetime.fromisoformat(row["updated_at"]),
        updated_by_name=row["updated_by_name"],
        deleted_at=datetime.fromisoformat(row["deleted_at"]) if row["deleted_at"] else None,
    )
