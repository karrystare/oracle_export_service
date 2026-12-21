# Oracle Export Service

Exports large Oracle query results into Excel templates and JSON, entirely in memory. It also measures how many rows the server can export before it runs out of resources, so the team can show business users where the limit is.

- Design: [docs/superpowers/specs/2026-12-17-oracle-export-service-design.md](docs/superpowers/specs/2026-12-17-oracle-export-service-design.md)
- Vocabulary: [GLOSSARY.md](GLOSSARY.md)
- Decisions: [docs/adr](docs/adr)
- Work plan: [.scratch/oracle-export-service/issues](.scratch/oracle-export-service/issues)

## Excel Output: a Plain Workbook or a Template

In the Definition editor, the Excel Output is one of these:

- **Plain Workbook** (where a new Definition starts): no Template to upload. pandas writes the rows (`DataFrame.to_excel`) into a new workbook, on a sheet called `Data`, with no formatting except dates. The Start Cell, headers, Split Sheets (`Data (2)`, `Data (3)` …), cleaning and "text stays text" work as below; there's no Style Row.
- **Fill a Template**: upload an .xlsx and pick its Target Sheet, as described next.

Switching a Definition to Plain Workbook removes its Template; switching back needs a new upload. A Ramp Test measures whichever one the Definition uses, so a Ceiling found with a Plain Workbook doesn't say what a Template export can do.

## How an Excel Output fills its Template

A Definition that fills a Template names it (.xlsx), a Target Sheet and a Start Cell such as `C5`.

- **The Start Cell's row is the Style Row.** Data column 1 takes the style of the Start Cell, data column 2 the style of the cell to its right, and so on. That style goes on every data row, including cells whose value is empty.
- **Headers**, when switched on, go in the row above the Start Cell. That row keeps the Template's own styles.
- **Rows below the Start Cell are written over, not pushed down.** Sample rows in the Template are replaced by data; anything past the last data row stays as it is.
- **Split Sheets.** After *rows per sheet* rows (1,000,000 by default) the data continues on a copy of the Target Sheet as it was in the Template: `Data`, `Data (2)`, `Data (3)` and so on, placed after it. The copies keep the Template's values, styles and merged cells. **Images and charts are not copied** (an openpyxl limit).
- **Cleaning.** Values Excel can't hold are fixed and counted on the job page: timezone-aware times become UTC without the timezone, illegal control characters are removed, and text is cut to Excel's 32,767-character limit. The JSON Output keeps the original values.
- **Text stays text.** A value like `=1+1` or `#N/A` is written as text, never as a formula or an error.

## Ramp Tests: how many rows can this server export?

An Admin opens **Ramp test** on a Definition, sets the Parameters, the row counts (default 100k, 250k, 500k, 1M, 1.5M, 2M, 3M, 5M), the Memory Cap and which Outputs to measure (Excel by default), and starts it.

- Each **Ramp Step** is an ordinary Job limited to that many rows (`SELECT * FROM (<sql>) WHERE ROWNUM <= :n`). Its Outputs are measured, then thrown away. Steps run one at a time, each in a fresh Worker, and every step uses the Snapshot taken at the start.
- **Each step has the server to itself,** so nobody can blame its numbers on another Job.
  - Only one Ramp Test runs at a time.
  - Before a step starts, the server stops starting new Jobs and waits for the running ones to finish. The test shows "waiting for an idle server".
  - While a step runs, newly queued Exports and Scheduled Runs wait, and their page says "Queued: ramp test in progress".
  - Between steps, those Jobs run first. Every step records 0 other jobs running.
- The test stops at the first **Ceiling Failure**: out of memory, the Worker killed, or Oracle cutting the session. The result reads "Can export up to 1,000,000 rows. Fails by 1,500,000 (out of memory at 24.0 GB)". The quoted number is always one that was seen to succeed.
- Fewer rows than asked means the table ran out: "table exhausted at N rows; ceiling not reached". If every step passes, the test says so and claims no ceiling.
- Any other failure (an SQL error, a timeout) is retried once. If it fails again, the test is **inconclusive** and claims nothing.
- **Narrow down** pins the Ceiling closer. Tick it at setup, or press it later on a finished result.
  - It runs extra steps halfway between the last pass and the first failure, until they are fewer than `NARROW_RESOLUTION` rows apart (default 50,000). For example, 1M passes and 1.5M fails, then 1.25M, 1.125M, 1.1875M and so on.
  - Narrowing steps follow the same rules and use the same Snapshot and Template, even after a restart.
  - If narrowing can't finish (a step fails twice, a cancel, a restart), the range found so far stands and the result says "Narrowing incomplete".
- The result page, which every approved Account can open, has a chart of Peak Memory against rows, a table of every step and what was tested. **Print / save as PDF** gives a clean document. Tests run on made-up data (`DATA_SOURCE=fake`) are marked DEMO DATA, on screen and on paper.

## Schedules and the Latest Output

An Admin gives a Definition a **Schedule** in its editor: a 5-field cron expression and a value for each Parameter. The editor shows the next three run times and the values the next run will use.

- Cron expressions are read in `SCHEDULE_TIMEZONE` (default: this server's zone). `0 2 * * *` is every day at 02:00; `30 6 * * mon-fri` is weekdays at 06:30.
- A Parameter value is fixed text, or a date worked out when the run starts: `{today}`, `{yesterday}`, `{month_start}`, `{prev_month}`. Each takes an optional strftime format, like `{prev_month:%Y-%m}` (default `%Y-%m-%d`). Text and dates mix: `GL_{prev_month:%Y%m}`.
- Every `SCHEDULE_POLL_SECONDS` (default 30) the poller starts a **Scheduled Run** for each Schedule that is due, then moves the Schedule on to its next time. A due time is claimed once, so a run is never started twice. **Run schedule now** on the Definitions list starts one at once and leaves the next time alone.
- A Scheduled Run takes its own Snapshot of the Definition and writes its Outputs into `OUTPUT_DIR\<definition id>\`. Only when every Output is written does it become the Definition's **Latest Output**, and the files of the run before are deleted. A failed run leaves the previous Latest Output in place.
- Every approved Account sees Scheduled Runs and downloads the Latest Output from the Definitions list. The file is named after the Definition and when it was produced, like `GL_2026-12-18_0200.xlsx`.
- Copying a Definition doesn't copy its Schedule.

When things go wrong:

- **The last run is still going:** if a Schedule comes due while its previous Scheduled Run is still queued or running, the Job Log records a `skipped` Job ("previous run still in progress"), and the Schedule moves on to its next time.
- **The service was down:** if one or more due times passed while it was down, it runs the Definition **once** when it starts again, marked "catch-up run". It then carries on from the next future time; missed runs aren't backfilled.
- **A run fails:** its temporary files are deleted and the previous Latest Output stays downloadable. There's no automatic retry. The Definitions list and the dashboard show "last scheduled run failed" in red until a run succeeds; an Admin can press **Run schedule now**.
- **The disk is short:** before writing each file, the Worker checks the free space on the `OUTPUT_DIR` drive. The old Latest Output is still there while the new file is written, so the drive needs room for the whole new file. If there isn't room, the run fails as `failed_disk` ("not enough disk space"). A drive that fills up mid-write fails the same way.
- **A Definition is deleted:** its Schedule is switched off and its Latest Output files are deleted to free the disk. Its Job Log is kept. A run still going when it's deleted leaves no files behind.
- **On startup,** files in `OUTPUT_DIR` that no Latest Output points to are deleted: leftovers from a run cut off mid-run or mid-swap. Only files named the way Scheduled Runs name them (`<definition id>\job-<id>.xlsx|json`, optionally `.partial`) are touched. Anything else in `OUTPUT_DIR` is left alone.

## Memory and how a Job can fail

Each Job runs in its own Worker process, so a Job that runs out of memory takes down only its Worker, never the service.

- **Memory Cap.** By default each Worker may use the server's RAM minus `MEMORY_RESERVE` (4 GiB). Windows enforces it (a Job Object), and a watchdog reading the Worker's memory every `WATCHDOG_INTERVAL` stops it too. The job page shows memory now, the peak so far and the cap.
- **Peak Memory** is the higher of the watchdog's highest reading and the Worker's own peak at exit. A sample goes in `job_events` about once a second, with the stage and rows done.
- **Failures** are recorded with the reason, the stage reached and the rows done: `failed_oom` (over the cap, or a `MemoryError`), `failed_killed` (the Worker died without saying why, most likely out of memory), `failed_timeout` (longer than `JOB_MAX_SECONDS`).
- **Admission.** A queued Job waits while the server has less than `MIN_HOST_FREE_MEMORY` available.
- **Simulating a busy server.** Set `MEMORY_BALLAST` (for example `512MiB`) and the service holds that much RAM for as long as it runs, the way another program on the server would. Exports then have that much less to work with: Jobs wait for `MIN_HOST_FREE_MEMORY` sooner and run out of memory sooner. The Memory Cap doesn't shrink, just as it wouldn't for another program. Startup logs a warning while it's on, and stops with an error if the server can't give that much. When Windows runs short of memory it may move the held RAM to the page file, as it would any idle program's memory. `0`, the default, turns it off.
- **Cancel, restart, shutdown.** An Admin can cancel a queued or running Job. Jobs left unfinished by a crash become `failed_restart` on the next start. On shutdown, running Jobs get `SHUTDOWN_GRACE_SECONDS` before they're stopped (`failed_shutdown`). Disabling an Account cancels its queued Exports.

### Oracle failures

- **Oracle ends the session** during the fetch (ORA-00028, 02392, 02396, 03113, 03135): the Job is `failed_oracle_limit`, "Oracle cut the session after X min of fetching".
- **Network errors when connecting** are retried with backoff, 3 tries in all. SQL errors and wrong passwords are not retried; the Job is `failed_error` with the ORA message.
- **No Instant Client**, or one Windows can't load (usually a missing Visual C++ runtime): the Job and `/health/ready` both say which, and what to install.

## Dashboard

After logging in, everyone sees the dashboard. The tiles and the **Running now** table refresh every 2 seconds.

- **Tiles:**
  - workers busy out of `WORKER_MAX`;
  - server RAM in use;
  - Jobs and failures today (Exports and Scheduled Runs queued since midnight in `SCHEDULE_TIMEZONE`; Ramp steps and skipped runs aren't counted);
  - Schedules whose last run failed;
  - free space on the `OUTPUT_DIR` drive;
  - each Definition's last measured Ceiling, linking to its Ramp Test.
- **Running now:** every running Job, whoever started it, with its stage, rows, RAM and elapsed time. Rows and RAM come from the last progress sample (about once a second). Only Jobs you may open are links.
- **Peak Memory per Job, last 7 days:** one bar per finished Job, with failed Jobs in red. It's an SVG drawn on the server, like the Ramp Test chart, so nothing is loaded from the internet.
- **Admins also see:** HTTP errors and the slowest routes over the last 24 hours, from `http_metrics`.

Every Job figure comes from SQLite (`jobs`, `job_events`, `ramp_tests`, `http_metrics`), so your own dashboard can read the same rows. Server RAM and free disk are read live from the operating system.

## HTTPS

People type their passwords into the login page, so serve the service over HTTPS, in one of two ways:

- **uvicorn serves HTTPS itself:** set `SSL_CERTFILE` and `SSL_KEYFILE` to a PEM certificate and its key.
- **A TLS proxy (IIS) sits in front:** set `TRUST_PROXY_HEADERS=true`. Its `X-Forwarded-*` headers are trusted only from `FORWARDED_ALLOW_IPS` (default `127.0.0.1`, a proxy on the same machine). Without `TRUST_PROXY_HEADERS` they're ignored.

With neither, the service still starts, but it logs a loud "NO HTTPS" warning.

## Logs, request metrics and errors

- **Logs:** one JSON object per line, to the console and to `var\logs` (rotated at `LOG_FILE_MAX_BYTES` × `LOG_FILE_BACKUPS`). Every line about a request carries its `request_id`.
- **Request metrics:** every request is counted in the `http_metrics` table: per minute, per route (`/jobs/{job_id:int}`, not each Job's address), method and status class (`2xx` … `5xx`), with `count`, `total_ms` and `max_ms`. Totals are written every 15 seconds and at shutdown. Your own dashboard can read them, for example the average time per route is `total_ms / count`.
- **Retention:** once a day, `http_metrics` and `job_events` rows older than `METRICS_RETENTION_DAYS` (default 30) are deleted. `jobs`, `ramp_tests` and `audit_log` are kept: they are small, and they are the evidence.
- **Errors:** every response carries an `X-Request-ID` header, taken from the request or made up. An error shows a page, or for `/api` a JSON body `{"detail": …, "request_id": …}`, with that ID. Unexpected errors are logged with their stack trace under the same ID; the page doesn't show their details.
- **Settings:** if a required setting is missing or invalid, the service refuses to start and names each one.

## Health checks

- `GET /health/live` answers while the process is up.
- `GET /health/ready` checks SQLite, each Oracle connection (connect, then `SELECT 1 FROM dual`) and LDAP (connect), and gives a status and time for each. It answers 503 when one fails. No login is needed. Why a check failed is shown only to a logged-in Admin, because it names servers; it's also in the log. Answers are reused for 15 seconds.

Checking thick mode, the fetch methods and real LDAP against your own servers: [docs/manual-checks.md](docs/manual-checks.md).

### Demo mode

With `DATA_SOURCE=fake` the service makes up `FAKE_ROWS` × `FAKE_COLUMNS` rows instead of querying Oracle. Lines in a Definition's SQL make a run misbehave on purpose, to show each failure without a real database:

```sql
select 1 from dual
-- fake: hold 800MB      keep that much memory for the rest of the run
-- fake: sleep 30        wait that many seconds
-- fake: memory_error    raise MemoryError
-- fake: exit 3          end the Worker at once with that exit code
```

## Deploying to an offline Windows server

### Build the package (on a machine with internet)

```powershell
$env:INSTANT_CLIENT_DIR = "C:\oracle\instantclient_23_6"   # optional: bundles Oracle Instant Client
.\deploy.bat
```

`deploy.bat` runs `uv sync --frozen`, then the whole test suite. If anything fails, it stops and builds nothing. Otherwise it writes `dist\oracle_export_service-<version>.zip`, which holds:

- `python\`: a portable CPython 3.12 from uv;
- `site-packages\`: every runtime dependency at its `uv.lock` version, hashes checked;
- `app\`: the service itself;
- `instantclient\`: only when `INSTANT_CLIENT_DIR` was set (otherwise the build warns);
- `run.bat`, `.env.example`, this README and `docs\manual-checks.md`.

There's no virtual environment in it ([ADR 0005](docs/adr/0005-offline-bundle-without-venv.md)), and never `var\` or `.env`. Everything sits in one folder, `oracle_export_service\`, whatever the version.

### Install

1. Install the **Microsoft Visual C++ Redistributable (x64)**. Oracle Instant Client needs it; if it's missing, `/health/ready` reports the Oracle check as failed.
2. Unzip the package, for example into `D:\Apps`, which gives `D:\Apps\oracle_export_service\`.
3. In that folder, copy `.env.example` to `.env` and fill it in. With a bundled `instantclient\` there's no need to set `ORACLE_CLIENT_LIB_DIR`.
4. Run `run.bat`. It uses the bundled Python, keeps its temp files in `var\tmp`, and runs in the foreground until stopped.

### Keep it running: Task Scheduler

Run this once in an elevated PowerShell. It starts the service at boot and restarts it if it stops:

```powershell
$action   = New-ScheduledTaskAction -Execute "D:\Apps\oracle_export_service\run.bat" -WorkingDirectory "D:\Apps\oracle_export_service"
$trigger  = New-ScheduledTaskTrigger -AtStartup
$settings = New-ScheduledTaskSettingsSet -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) -StartWhenAvailable
Register-ScheduledTask -TaskName "Oracle Export Service" -Action $action -Trigger $trigger -Settings $settings -User "SYSTEM" -RunLevel Highest
```

Use a service account instead of `SYSTEM` if your servers require it. That account needs write access to the app folder, for `var\`. Stop the service with `Stop-ScheduledTask -TaskName "Oracle Export Service"`. Any Job still running then is marked "Failed: service restarted" when the service next starts.

### Upgrade

1. Stop the service.
2. Unzip the new package into the same place, replacing files when asked. `var\` (the database, Latest Outputs, logs) and `.env` aren't in the zip, so they're kept.
3. Start the service again. Database migrations run by themselves at startup.

### Forgotten Local Admin password

On the server, in the app folder, run:

```powershell
.\run.bat reset-admin-password
```

It prints a one-time password, shown only that once. Log in as the Local Admin with it; you're asked to choose a new password straight away. The reset is recorded in the Audit Log, without the password. It works whether the service is running or not, and it needs only console access to the server: whoever has that can already read `.env` and the database.

A reset doesn't log out anyone already logged in as the Local Admin. If the old password may have leaked, also put a new `APP_SECRET_KEY` in `.env` and restart the service: that ends every session.

HTTPS is set in `.env`; see [HTTPS](#https).

## Development

You need [uv](https://docs.astral.sh/uv/). It installs Python 3.12 for you.

```powershell
uv sync
uv run pytest -n auto
.\run.bat
```

Before the first run, copy `.env.example` to `.env` and fill in `APP_SECRET_KEY`, `LOCAL_ADMIN_INITIAL_PASSWORD` and the LDAP settings. To try it without LDAP, set `AUTH_BACKEND=fake`: anyone can then ask for access with the password `demo`, and the Local Admin approves them on the Users screen. Settings come from environment variables or that `.env` file, such as `PORT=8765`.

`run.bat` starts the service on `http://127.0.0.1:8000`. Log in as the Local Admin (`admin` unless `LOCAL_ADMIN_USERNAME` says otherwise) with the initial password; you'll be asked to choose a new one straight away. Everything the service writes at runtime goes under `var\`, including its temp files.
