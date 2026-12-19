# openpyxl normal mode filling a Template, not write-only mode

openpyxl's write-only mode uses far less memory, but it can't open an existing workbook. Our Outputs must fill a Template: rows are written from a Start Cell, the Style Row is copied down, and Split Sheets are made by copying the Target Sheet. The team's own library will later take over this step, and it works on workbooks loaded in normal mode.

We use `load_workbook` in normal mode on purpose. The Ceiling a Ramp Test reports has to describe the path real exports take. A write-only number would look better, but business users could fairly dismiss it.

**Amended 2026-12-19: the Template is optional.** A Definition can instead have a Plain Workbook: pandas writes the rows with `DataFrame.to_excel`, still through openpyxl in normal mode and in memory. A Ramp Test of such a Definition measures that path, so its Ceiling describes Plain Workbook exports, not Template ones. Write-only mode is still not used.
