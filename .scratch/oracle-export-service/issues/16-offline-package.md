# 16: Offline package

**What to build:** The team builds one zip on an internet-connected machine. On an offline Windows x64 server, they unzip it and start `run.bat` to run the service. See spec §12.1 and ADR 0005.

**Blocked by:** 01 (Walking skeleton)

**Status:** ready-for-agent

**`deploy.bat`**
- [ ] It first runs `uv sync --frozen`, then `uv run pytest`. If anything fails, it stops and builds no zip.
- [ ] The package contains:
  - `python\`: a portable CPython 3.12 from uv;
  - `site-packages\`: the runtime dependencies at their `uv.lock` versions, exported and then installed with `pip install --target`;
  - `instantclient\`: copied from `INSTANT_CLIENT_DIR` if that is set; otherwise the build prints a warning;
  - `app\`, `run.bat`, `.env.example` and `README.md`.
- [ ] It's zipped as `dist\oracle_export_service-<version>.zip`.
- [ ] The package has no virtual environment, and it never contains `var\` or `.env`.

**`run.bat` in bundled mode**
- [ ] When `python\` is present, `run.bat` uses it, with `PYTHONPATH=site-packages;app`. Otherwise it falls back to `uv run`.
- [ ] Either way, it sets `TEMP`, `TMP` and `TMPDIR` to `var\tmp`.
- [ ] `ORACLE_CLIENT_LIB_DIR` defaults to the bundled `instantclient\` when that folder is present.

**README**
- [ ] It covers:
  - the Visual C++ runtime prerequisite;
  - installing: unzip, copy `.env`, run `run.bat`;
  - a Task Scheduler "At startup" task with restart-on-failure;
  - upgrading: stop, unzip over the old folder, start. `var\` and `.env` are kept;
  - the TLS options.

**Verification**
- [ ] The zip is extracted into a different folder, on a machine where uv isn't on the PATH. `run.bat` starts the service, and `/health/live` returns 200.
- [ ] Unzipping a second time over the top keeps `var\` and `.env`.
