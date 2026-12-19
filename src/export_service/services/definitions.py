"""Creating, editing, copying and soft-deleting Definitions (spec §8, screens C0 and C)."""

# The service has a method called list, so annotations are evaluated lazily.
from __future__ import annotations

import hashlib
import logging
from collections.abc import Callable
from dataclasses import replace

from export_service.domain.accounts import Account
from export_service.domain.audit import AuditAction
from export_service.domain.definitions import (
    Definition,
    DefinitionDraft,
    StoredDefinition,
    TemplateFile,
    placement_errors,
)
from export_service.ports.audit import AuditLog
from export_service.ports.clock import Clock
from export_service.ports.definitions import DefinitionRepository
from export_service.ports.templates import InvalidTemplate, TemplateInspector

logger = logging.getLogger("export_service.definitions")

TEMPLATE_MAX_BYTES = 20 * 1024 * 1024


class DefinitionInvalid(ValueError):
    """The draft breaks one or more rules; errors maps each form field to what's wrong with it."""

    def __init__(self, errors: dict[str, str]) -> None:
        super().__init__("; ".join(f"{field}: {message}" for field, message in errors.items()))
        self.errors = errors


class DefinitionChangeRefused(PermissionError):
    """Only Admins create, edit and delete Definitions."""


class DefinitionService:
    def __init__(
        self,
        definitions: DefinitionRepository,
        audit: AuditLog,
        clock: Clock,
        inspector: TemplateInspector,
        connection_names: list[str],
    ) -> None:
        self._definitions = definitions
        self._audit = audit
        self._clock = clock
        self._inspector = inspector
        self.connection_names = sorted(connection_names)
        self._deleted_listeners: list[Callable[[int], None]] = []

    def when_deleted(self, listener: Callable[[int], None]) -> None:
        """Call listener with a Definition's id once it is deleted."""
        self._deleted_listeners.append(listener)

    def list(self, search: str = "", connection: str | None = None) -> list[Definition]:
        return self._definitions.find(search.strip(), connection or None)

    def get(self, definition_id: int, include_deleted: bool = False) -> Definition | None:
        return self._definitions.get(definition_id, include_deleted=include_deleted)

    def template(self, definition_id: int) -> TemplateFile | None:
        return self._definitions.template(definition_id)

    def sheet_names(self, data: bytes) -> list[str]:
        """The sheet names of an uploaded Template. Raises DefinitionInvalid if it can't be read."""
        errors: dict[str, str] = {}
        sheets = self._read_sheets(TemplateFile("template.xlsx", data), errors)
        if errors:
            raise DefinitionInvalid(errors)
        return sheets

    def copy_draft(self, definition_id: int) -> DefinitionDraft:
        """The editor's starting point for a copy: same settings and Template, "(copy)" in the name."""
        original = self._definitions.get(definition_id)
        if original is None:
            raise LookupError(definition_id)
        return DefinitionDraft(
            name=f"{original.name} (copy)",
            description=original.description,
            connection_name=original.connection_name,
            sql_text=original.sql_text,
            output_xlsx=original.output_xlsx,
            output_json=original.output_json,
            template=None,
            target_sheet=original.target_sheet,
            start_cell=original.start_cell,
            write_headers=original.write_headers,
            rows_per_sheet=original.rows_per_sheet,
            copy_template_from=original.id if original.uses_template else None,
            use_template=original.uses_template,
        )

    def create(self, actor: Account, draft: DefinitionDraft) -> Definition:
        self._require_admin(actor)
        if draft.use_template and draft.template is None and draft.copy_template_from is not None:
            draft = replace(draft, template=self._definitions.template(draft.copy_template_from))
        stored, template = self._check(draft, current_template=None, definition_id=None)
        created = self._definitions.add(stored, template, _sha256(template), by=actor.id, at=self._clock.now())
        self._record(actor, AuditAction.DEFINITION_CREATED, created)
        return created

    def update(self, actor: Account, definition_id: int, draft: DefinitionDraft) -> Definition:
        self._require_admin(actor)
        if self._definitions.get(definition_id) is None:
            raise LookupError(definition_id)
        current = self._definitions.template(definition_id)
        stored, template = self._check(draft, current_template=current, definition_id=definition_id)
        updated = self._definitions.update(
            definition_id, stored, template, _sha256(template), by=actor.id, at=self._clock.now(),
            remove_template=not draft.use_template and current is not None,
        )
        self._record(actor, AuditAction.DEFINITION_UPDATED, updated)
        return updated

    def delete(self, actor: Account, definition_id: int) -> None:
        self._require_admin(actor)
        definition = self._definitions.get(definition_id)
        if definition is None:
            raise LookupError(definition_id)
        self._definitions.soft_delete(definition_id, by=actor.id, at=self._clock.now())
        self._record(actor, AuditAction.DEFINITION_DELETED, definition)
        for listener in self._deleted_listeners:
            try:
                listener(definition_id)
            except Exception:
                logger.exception("a definition listener failed", extra={"definition_id": definition_id})

    def _check(
        self, draft: DefinitionDraft, current_template: TemplateFile | None, definition_id: int | None
    ) -> tuple[StoredDefinition, TemplateFile | None]:
        """The draft as it will be stored, plus a new Template to save (None keeps the current one).

        A Plain Workbook (use_template=False) has no Template and no Target Sheet; whatever was chosen
        for them is ignored.
        """
        errors: dict[str, str] = {}
        name = draft.name.strip()
        if not name:
            errors["name"] = "The Definition needs a name."
        elif self._definitions.name_taken(name, except_id=definition_id):
            errors["name"] = f"A Definition called \"{name}\" already exists."
        if draft.connection_name not in self.connection_names:
            choices = ", ".join(self.connection_names) or "none are configured in ORACLE_CONNECTIONS"
            errors["connection_name"] = f"Choose one of the connections: {choices}."
        if not draft.sql_text.strip():
            errors["sql_text"] = "The Definition needs SQL."
        if not (draft.output_xlsx or draft.output_json):
            errors["outputs"] = "Choose at least one Output: Excel, JSON or both."

        template = draft.template if draft.use_template else None
        current_template = current_template if draft.use_template else None
        sheets: list[str] = []
        if template is not None:
            sheets = self._read_sheets(template, errors)
        elif current_template is not None:
            sheets = self._read_sheets(current_template, errors)
        if draft.output_xlsx:
            if draft.use_template and template is None and current_template is None:
                errors.setdefault("template", "Upload a Template, or choose a Plain Workbook to write the rows "
                                              "into a new workbook.")
            elif sheets and draft.target_sheet not in sheets:
                errors["target_sheet"] = f"Choose a sheet from the Template: {', '.join(sheets)}."
            errors.update(placement_errors(draft.start_cell, draft.write_headers, draft.rows_per_sheet))

        if errors:
            raise DefinitionInvalid(errors)
        stored = StoredDefinition(
            name=name,
            description=draft.description.strip(),
            connection_name=draft.connection_name,
            sql_text=draft.sql_text.strip(),
            output_xlsx=draft.output_xlsx,
            output_json=draft.output_json,
            target_sheet=(draft.target_sheet or None) if draft.use_template else None,
            start_cell=draft.start_cell.strip().upper(),
            write_headers=draft.write_headers,
            rows_per_sheet=draft.rows_per_sheet,
        )
        return stored, template

    def _read_sheets(self, template: TemplateFile, errors: dict[str, str]) -> list[str]:
        if not template.filename.lower().endswith(".xlsx"):
            errors["template"] = "The Template must be an .xlsx file."
            return []
        if len(template.data) > TEMPLATE_MAX_BYTES:
            errors["template"] = f"The Template is larger than {TEMPLATE_MAX_BYTES // (1024 * 1024)} MB."
            return []
        try:
            return self._inspector.sheet_names(template.data)
        except InvalidTemplate:
            errors["template"] = f"{template.filename} isn't an Excel workbook that can be opened."
            return []

    def _require_admin(self, actor: Account) -> None:
        if not actor.is_admin:
            raise DefinitionChangeRefused("Only Admins can change Definitions.")

    def _record(self, actor: Account, action: AuditAction, definition: Definition) -> None:
        self._audit.record(
            self._clock.now(),
            actor.id,
            action,
            target_type="definition",
            target_id=definition.id,
            details={"name": definition.name},
        )


def _sha256(template: TemplateFile | None) -> str | None:
    return hashlib.sha256(template.data).hexdigest() if template else None
