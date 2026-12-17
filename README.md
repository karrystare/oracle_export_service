# Oracle Export Service

Exports large Oracle query results into Excel templates and JSON, entirely in memory. It also measures how many rows the server can export before it runs out of resources, so the team can show business users where the limit is.

- Design: [docs/superpowers/specs/2026-12-17-oracle-export-service-design.md](docs/superpowers/specs/2026-12-17-oracle-export-service-design.md)
- Vocabulary: [GLOSSARY.md](GLOSSARY.md)
- Decisions: [docs/adr](docs/adr)
- Work plan: [.scratch/oracle-export-service/issues](.scratch/oracle-export-service/issues)

## How an Excel Output fills its Template

Each Definition names a Template (.xlsx), a Target Sheet and a Start Cell such as `C5`.

- **The Start Cell's row is the Style Row.** Data column 1 takes the style of the Start Cell, data column 2 the style of the cell to its right, and so on. That style goes on every data row, including cells whose value is empty.
- **Headers**, when switched on, go in the row above the Start Cell. That row keeps the Template's own styles.
- **Rows below the Start Cell are written over, not pushed down.** Sample rows in the Template are replaced by data; anything past the last data row stays as it is.
- **Split Sheets.** After *rows per sheet* rows (1,000,000 by default) the data continues on a copy of the Target Sheet as it was in the Template: `Data`, `Data (2)`, `Data (3)` and so on, placed after it. The copies keep the Template's values, styles and merged cells. **Images and charts are not copied** (an openpyxl limit).
- **Cleaning.** Values Excel can't hold are fixed and counted on the job page: timezone-aware times become UTC without the timezone, illegal control characters are removed, and text is cut to Excel's 32,767-character limit. The JSON Output keeps the original values.
- **Text stays text.** A value like `=1+1` or `#N/A` is written as text, never as a formula or an error.

## Development

You need [uv](https://docs.astral.sh/uv/). It installs Python 3.12 for you.

```powershell
uv sync
uv run pytest -n auto
.\run.bat
```

Before the first run, copy `.env.example` to `.env` and fill in `APP_SECRET_KEY`, `LOCAL_ADMIN_INITIAL_PASSWORD` and the LDAP settings. To try it without LDAP, set `AUTH_BACKEND=fake`: anyone can then ask for access with the password `demo`, and the Local Admin approves them on the Users screen. Settings come from environment variables or that `.env` file, such as `PORT=8765`.

`run.bat` starts the service on `http://127.0.0.1:8000`. Log in as the Local Admin (`admin` unless `LOCAL_ADMIN_USERNAME` says otherwise) with the initial password; you'll be asked to choose a new one straight away. Everything the service writes at runtime goes under `var\`, including its temp files.
