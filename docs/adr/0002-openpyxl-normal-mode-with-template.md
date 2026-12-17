# openpyxl normal mode filling a Template, not write-only mode

openpyxl's write-only mode uses far less memory, but it can't open an existing workbook. Our Outputs must fill a Template: rows are written from a Start Cell, the Style Row is copied down, and Split Sheets are made by copying the Target Sheet. The team's own library will later take over this step, and it works on workbooks loaded in normal mode.

We use `load_workbook` in normal mode on purpose. The Ceiling a Ramp Test reports has to describe the path real exports take. A write-only number would look better, but business users could fairly dismiss it.
