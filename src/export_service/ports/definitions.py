from datetime import datetime
from typing import Protocol

from export_service.domain.definitions import Definition, StoredDefinition, TemplateFile


class DefinitionRepository(Protocol):
    def add(self, definition: StoredDefinition, template: TemplateFile | None, sha256: str | None,
            by: int, at: datetime) -> Definition: ...

    def update(self, definition_id: int, definition: StoredDefinition, template: TemplateFile | None,
               sha256: str | None, by: int, at: datetime, remove_template: bool = False) -> Definition:
        """template=None keeps the stored Template, unless remove_template (a switch to a Plain Workbook)."""
        ...

    def get(self, definition_id: int, include_deleted: bool = False) -> Definition | None: ...

    def find(self, search: str = "", connection: str | None = None) -> list[Definition]:
        """Definitions that aren't deleted, by name; search matches the name or the SQL."""
        ...

    def name_taken(self, name: str, except_id: int | None = None) -> bool:
        """Whether a Definition that isn't deleted already has this name (case-insensitive)."""
        ...

    def template(self, definition_id: int) -> TemplateFile | None: ...

    def soft_delete(self, definition_id: int, by: int, at: datetime) -> None: ...
