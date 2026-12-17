from typing import Protocol


class InvalidTemplate(ValueError):
    """The bytes aren't a workbook openpyxl can open."""


class TemplateInspector(Protocol):
    def sheet_names(self, data: bytes) -> list[str]:
        """The workbook's sheet names, in order. Raises InvalidTemplate."""
        ...
