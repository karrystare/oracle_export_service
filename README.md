# Oracle Export Service

Exports large Oracle query results into Excel templates and JSON, entirely in memory. It also measures how many rows the server can export before it runs out of resources, so the team can show business users where the limit is.

- Design: [docs/superpowers/specs/2026-12-17-oracle-export-service-design.md](docs/superpowers/specs/2026-12-17-oracle-export-service-design.md)
- Vocabulary: [GLOSSARY.md](GLOSSARY.md)
- Decisions: [docs/adr](docs/adr)
- Work plan: [.scratch/oracle-export-service/issues](.scratch/oracle-export-service/issues)

## Development

You need [uv](https://docs.astral.sh/uv/). It installs Python 3.12 for you.

```powershell
uv sync
uv run pytest -n auto
.\run.bat
```

Before the first run, copy `.env.example` to `.env` and fill in `APP_SECRET_KEY`, `LOCAL_ADMIN_INITIAL_PASSWORD` and the LDAP settings. To try it without LDAP, set `AUTH_BACKEND=fake`: anyone can then ask for access with the password `demo`, and the Local Admin approves them on the Users screen. Settings come from environment variables or that `.env` file, such as `PORT=8765`.

`run.bat` starts the service on `http://127.0.0.1:8000`. Log in as the Local Admin (`admin` unless `LOCAL_ADMIN_USERNAME` says otherwise) with the initial password; you'll be asked to choose a new one straight away. Everything the service writes at runtime goes under `var\`, including its temp files.
