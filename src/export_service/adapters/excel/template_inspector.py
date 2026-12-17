"""Reads a Template's sheet names with openpyxl, without loading its cells."""

import zipfile
from io import BytesIO

from openpyxl import load_workbook

from export_service.ports.templates import InvalidTemplate


class OpenpyxlTemplateInspector:
    def sheet_names(self, data: bytes) -> list[str]:
        try:
            workbook = load_workbook(BytesIO(data), read_only=True)
        except (zipfile.BadZipFile, KeyError, OSError, ValueError) as error:
            raise InvalidTemplate(str(error)) from error
        try:
            return list(workbook.sheetnames)
        finally:
            workbook.close()
