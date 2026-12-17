# 01: Walking skeleton

**What to build:** A developer starts the service with `run.bat` on Windows and gets a healthy response. The project's layering, composition root, configuration, SQLite storage, JSON logging and forced local temp folder are in place, ready for every later ticket to plug into. See the design spec §9, §11 and §12.1, plus the glossary.

**Blocked by:** None (can start immediately)

**Status:** done except the commit

**Project setup**
- [ ] The project is managed with uv and pinned to Python 3.12 (in `.python-version` and `pyproject.toml`). The lockfile is committed, and `uv sync` and `uv run pytest` both work.
- [x] A git repository is initialised. Its ignore file excludes `var\`, `.env`, `dist\` and `.superpowers\`.
- [x] The package layers match spec §9.1: domain, ports, services, adapters, worker, web, observability, config, container and app factory. Services never import adapters or FastAPI, and a test enforces this.

**App and configuration**
- [x] Settings load from environment variables or `.env`.
- [x] `create_app(settings, container=None)` builds the app. The composition root creates each adapter and service exactly once, and tests can pass in a container built from fakes.

**Storage**
- [x] SQLite runs in WAL mode with a busy timeout, at `VAR_DIR\app.db`. `VAR_DIR` defaults to `<app folder>\var`.
- [x] A `schema_version` table exists, and a migration runner applies pending migrations at startup.
- [x] The `var\outputs`, `var\logs` and `var\tmp` folders are created on start.

**Temp folder**
- [x] After startup, `TEMP`, `TMP`, `TMPDIR` and `tempfile.gettempdir()` all point at `var\tmp`, even when the app isn't started through `run.bat`. A test covers this.
- [x] `var\tmp` is emptied on every start.

**Logging and health**
- [x] Logs are JSON lines, written to stdout and to a rotating file in `var\logs` (10 MB × 5 by default).
- [x] Each log line has ts, level, logger and msg. Within a request it also has `request_id`.
- [x] `X-Request-ID` is generated, or taken from the incoming header, and returned on every response.
- [x] `GET /health/live` returns 200.

**run.bat**
- [x] In dev mode, `run.bat` sets `TEMP`, `TMP` and `TMPDIR` to `var\tmp`, starts the service in the foreground through `uv run`, and returns the service's exit code.
