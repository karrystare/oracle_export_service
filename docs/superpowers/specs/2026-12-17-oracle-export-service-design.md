# Oracle Export Service: Design

- **Date:** 2026-12-17
- **Status:** Draft, waiting for approval
- **Project folder:** `D:\Proj\oracle_export_service`

---

## 1. Why this exists

Business users keep asking for an Excel export of one very large Oracle table, and they want all of it.

The current approach reads from Oracle batch by batch and writes each batch as it goes. Writing is slow, so the Oracle session stays open for the whole export, and the database's active-session timeout kills it. The server also has little disk space, so large files can't be staged on disk.

This service does two things:

1. **A better export path.** It fetches the whole result set into RAM in one go and closes the Oracle connection right away. Then it builds the Excel file (from a template) and the JSON entirely in memory. Nothing is written to disk, and the Oracle session lasts only as long as the fetch.
2. **Evidence of where that path breaks.** A *ramp test* runs the real query against the real table on the real server at increasing row counts. It records memory and time for each step, and it records the point where the export fails. The result page is what the team shows business users: "this server can output about N rows of this table before it runs out of memory."

The second purpose is the main one. The numbers are used to settle an argument, so they have to be credible.

## 2. Goals

1. Admins maintain saved **export definitions**: SQL, Oracle connection, Excel template settings and outputs. Approved users run them from a web UI and download the results.
2. An export fetches everything into a pandas DataFrame, closes Oracle, and builds an `.xlsx` (from a template, with openpyxl in normal mode) and/or a `.json`, all in RAM.
3. A **ramp test** runs a definition at increasing row counts and stops at the first failure. It shows a printable result page with a chart and a per-step table.
4. When an export runs out of memory, the service does not go down. The failure is recorded with its reason, stage and approximate row.
5. Everything the dashboards need is saved in SQLite. A built-in dashboard page shows it.
6. Access is limited to approved users. LDAP checks who someone is, and the app decides whether they get in and with which role.
7. The code is cleanly layered and modular, with dependency injection, observability (logs, metrics, health checks) and built-in reliability features.
8. A Definition can have a cron **Schedule**. **Scheduled Runs** keep one **Latest Output** per Definition on disk. A reference to it is stored in SQLite, and approved Accounts download it from the web UI (§7.5).
9. The project is managed with **uv**. `deploy.bat` builds a self-contained package that includes Python and every library, so it runs on an **offline** server. `run.bat` starts the service (§12.1).

## 3. Non-goals

- **No external monitoring stack** (Prometheus, Grafana, ELK). Metrics live in SQLite. The built-in dashboard reads them, and the team's own custom dashboard can read the same tables.
- **Manual Exports never touch disk.** The only Outputs written to disk are the Latest Outputs of Scheduled Runs, one per Definition per Output type. Apart from those, only SQLite, a small rotating log and the local temp folder touch disk.
- **No streaming or batch-by-batch export.** That is the approach being replaced.
- **No openpyxl write-only mode.** The team's own library will later work on templates loaded in normal mode, so this path is what gets measured.
- **Not a query tool for end users.** Only admins write SQL. Users pick a definition and fill in parameters.
- **No multi-server deployment.** One service instance runs the web UI, the dispatcher and the schedule poller.
- **No backfilling of missed Scheduled Runs**, and no keeping of older Latest Outputs.

## 4. Anti-goals (what would count as failure even if it technically works)

- **Ceiling numbers that are easy to dismiss.** For example, a ramp test that uses a different code path, template or mode than real exports. A ramp step must be an ordinary export job with a row limit.
- **The service crashing on out-of-memory** and losing the evidence along with the web UI.
- **Holding the Oracle session open** while the Excel file is being built.
- **Writing a manual Export's Outputs to disk,** or leaving more than one Latest Output per Definition on the limited disk.
- **A failed Scheduled Run destroying the previous good Latest Output.**
- **Anyone getting in without approval.**

## 5. Constraints

- **Python 3.12**, pinned in `.python-version` and `pyproject.toml`. FastAPI.
- The project is managed with **uv**: `pyproject.toml` plus `uv.lock`, `uv sync`, `uv run`.
- **The production server is offline Windows x64.** It's the only target that is tested and packaged (§12.1). It has no internet access, so everything it needs ships in the package.
- **The temp folder is forced to `var\tmp`** inside the app folder. Nothing goes to the system temp (§12.1).
- Oracle access uses **python-oracledb in thick mode**, which needs Oracle Instant Client on the server. Its folder is set in config.
- The full result set is read with **pandas**.
- Excel files are built with **openpyxl in normal mode**: load the template with `load_workbook`, then write cells.
- App state is stored in **SQLite**.
- Disk space is limited.
- Excel allows at most 1,048,576 rows per sheet. Exports split across sheets every **1,000,000 data rows** by default; this is configurable per definition.
- The worker pool can run **up to 32** exports at the same time (configurable from 1 to 32).
- The team's own library will later replace or extend the Excel-writing step, so that step sits behind its own interface.

## 6. Users, roles and access

### 6.1 Roles

| Can do | `user` | `admin` |
|---|---|---|
| See the dashboard | ✓ | ✓ |
| See the definitions list | ✓ | ✓ |
| Run any definition (there are no per-definition permissions) | ✓ | ✓ |
| Download an Export's Outputs | only Exports they ran | all |
| See jobs | own only | all |
| See ramp test results | ✓ (read-only) | ✓ |
| Create, edit, copy and delete definitions | | ✓ |
| Start ramp tests | | ✓ |
| Approve or reject access requests, change roles, disable users | | ✓ |

### 6.2 Local admin

- Exactly one built-in **local admin** account exists. It is stored in SQLite and is not in LDAP.
- It is created on first start. The username comes from config (default `admin`) and the initial password from an environment variable. The password is stored hashed.
- *(My call)* The local admin must change the password on first login.
- *(My call)* The local admin can't be deleted, demoted or disabled. It's the account to use when LDAP is broken or no other admin is left.
- The local admin logs in through the same login form. If the username matches the local admin, the password is checked locally. Otherwise the login goes to LDAP.

### 6.3 LDAP users and approval

1. A person logs in with their LDAP username and password. The service checks the password with an LDAP bind and reads their display name and email.
2. **The first time an unknown person logs in successfully,** the service creates an **access request** with status `pending` and no role. They see "Your access request is waiting for approval." They get no other access.
3. **An admin approves the request** and chooses a role (`user` or `admin`), **or rejects it.**
   - A rejected person who logs in sees "Access denied."
   - An admin can approve them later from the rejected list.
4. **Admins can later change any Account's role,** including making someone else an admin, and can **disable** an Account. Disabling takes effect on that Account's next request. When an Account is disabled:
   - its **queued** Exports are cancelled;
   - its **running** Export finishes, so the Job Log stays complete, but nobody downloads it on that Account's behalf and its Outputs expire as usual.

   *(Vocabulary: "Account" means any person known to the service. "User" is only the name of a Role. See `GLOSSARY.md`.)*
5. LDAP decides **who you are**. The role comes only from the app. LDAP groups are not used.
6. *(My call)* Any admin can approve and manage users, not only the local admin. The local admin is just the first admin and the fallback account.

### 6.4 Sessions and audit

- Sessions use a signed cookie (HTTP-only, SameSite=Lax). The cookie holds the user id. Status and role are read again from SQLite on every request, so a revoke or demotion takes effect at once. The session lifetime is configurable (default 8 hours).
- These actions are written to an `audit_log` table: logins (success and failure), access requests, approvals, rejections, role changes, disables, definition create/edit/delete, schedule changes, "Run schedule now", and ramp test starts.

## 7. Core flows

### 7.1 Export job

1. **The user starts a run.** On the definition's Run page, the user fills in bind parameters (the `:name` placeholders found in the SQL) and clicks **Run**.
2. **A job is created.** The job row is saved with status `queued`. It includes a **snapshot of the definition**: SQL, template settings and the template's hash. Later edits to the definition don't change what a past job means.
3. **The job waits for a slot.** The dispatcher starts the job when:
   - a worker slot is free (at most `WORKER_MAX`, up to 32), and
   - the server has at least `MIN_HOST_FREE_MEMORY` RAM available.

   Otherwise the job stays queued.
4. **A fresh child process runs each job.** It isn't a long-lived pool process, for two reasons. Python doesn't reliably hand freed memory back to the OS, so a reused process would distort the next job's peak-RAM number. And a child that dies takes nothing else with it.
5. **Fetch, then disconnect.** The worker:
   - connects to Oracle in thick mode,
   - runs the SQL with the bind parameters,
   - fetches every row into a DataFrame,
   - **closes the cursor and connection immediately.**

   It records the fetch time, row count and column count.
   - **How rows get into pandas** *(my call)*: the default is `pd.read_sql(sql, <raw oracledb connection>, params=binds)`, the plain pandas way. `ORACLE_FETCH_METHOD=arrow` switches to oracledb's `fetch_df_all()` → `to_pandas()`, which uses less memory. The method used is saved on the job and shown on the ramp-test result page. The ceiling depends on the method, so the page has to say which one was used.
   - **LOBs** come back as plain `str`/`bytes` (`oracledb.defaults.fetch_lobs = False`). The worker never holds LOB locators.
   - **Bind parameters are always strings** *(my call)*. If a column needs another type, the admin converts in the SQL, for example `WHERE period = TO_DATE(:period, 'YYYY-MM')`. The editor shows the parameter names it found in the SQL as read-only.
6. **Build the Excel file** (if the definition asks for one). A definition without a template gets a **Plain Workbook** instead: pandas `DataFrame.to_excel` (openpyxl engine, in memory) writes the rows on a sheet `Data`, from the start cell, with headers above it if on, `Data (2)`, `Data (3)` … every `rows_per_sheet` rows, the same cleaning, and text kept as text. *(Your rule, 2026-12-19; the sheet name and the rest are my call.)* With a template:
   1. Load the template bytes with `openpyxl.load_workbook` in normal mode.
   2. Write into the target sheet from the start cell. **The start row in the template is the style row.** For example, with start cell `C5` the template has cells `C5`, `D5`, … already formatted. The first data row goes into that row.
      - **Copying the style:** every data row takes the style of the style row, column by column. Data column *i* gets the style of template cell (start row, start column + *i*). This happens **whether or not the value is null**, so a null in the last column still leaves a correctly formatted empty cell. *(Your rule.)*
      - **How it's copied:** by reusing the template cell's shared style reference (openpyxl's `cell._style`), not by copying font, fill and border separately. This is the cheap way, and the way the team's library would do it.
      - If "write headers" is on, the column names go in the row **above** the start cell, and data still starts at the start cell. *(My call. This keeps the start row as the style row.)*
      - Anything in the template below the start row (old sample rows, for example) is overwritten. Rows are not inserted. *(My call.)*
   3. After every `rows_per_sheet` data rows, create a new sheet with `copy_worksheet` from the **original, untouched template sheet**, and continue from the same start cell. Name the sheets `Data`, `Data (2)`, `Data (3)` and so on, after the target sheet. *(Known limit: `copy_worksheet` copies values, styles and merged cells, but not images or charts.)*
   4. Save the workbook to a `BytesIO`.
   5. Record the build time and sheet count.

   **Data cleaning for Excel** *(my call)*: some values would make openpyxl fail on the data instead of on memory. They are cleaned, and the job records how many of each were cleaned (`cleaning_counts`). The cleaned counts are shown on the job page and the ramp result. Cleaning time counts as Excel build time. The JSON gets the original values.
   - Timezone-aware datetimes are converted to UTC and the timezone is dropped.
   - Illegal XML control characters are removed (openpyxl's `ILLEGAL_CHARACTERS_RE`).
   - Text longer than 32,767 characters is cut to Excel's cell limit.
7. **Build the JSON** (if the definition asks for it) from the DataFrame in memory, as an array of row objects, and record the build time. *(My call: dates and timestamps as ISO-8601 strings, NUMBER columns as JSON numbers, NULL as `null`.)*
8. **Send progress to the main process.** The worker sends events over a queue: stage changes, rows written every N rows, and its own memory reading. The main process saves them to SQLite, and the UI polls them.
9. **Hand back the result.** The worker sends the result bytes back to the main process and exits. The main process keeps them in an **in-memory result store**:
   - Files are kept for `RESULT_TTL` (default 30 minutes).
   - The total size held is capped by `RESULT_STORE_MAX_BYTES`. When it's full, the oldest results are discarded first.
   - A job whose result was discarded shows "result expired; run again."
   - Results are never written to disk.
10. **Ramp-test steps keep only numbers.** The worker measures the output sizes and throws the bytes away instead of sending them back.

### 7.2 Memory measurement and out-of-memory handling

- **A watchdog** in the main process reads each running worker's memory with psutil every `WATCHDOG_INTERVAL` (default 0.25 s). It keeps the highest value seen per job and saves a sample to `job_events` about once a second.
- **What "memory" means** *(my call)*: the worker's **private committed memory**, not only its resident set (RSS). On Windows, that's psutil's `private`. When the server starts paging, the OS shrinks the resident set, so RSS alone would under-report and the cap would never fire.
- **The peak RAM recorded** for a job is the higher of two numbers: the watchdog's highest sample, and the worker's own peak commit reading at exit (`peak_pagefile` in psutil).
- **The memory cap is always on** *(my call)*:
  - The default is `server physical RAM − MEMORY_RESERVE` (reserve default 4 GB, for the OS and the main service). The headline claim then means "this export needs more RAM than this server can give it," and you don't have to argue about swap.
  - A ramp test can set a lower cap to show what a smaller server would manage.
  - If a worker goes over its cap, the watchdog kills it. The job is recorded as `failed_oom` with the cap, the last stage and the last reported row count.
  - The worker is also placed in a Windows Job Object with that cap as a hard process memory limit. It then gets a clean `MemoryError` at the cap instead of paging the server to a crawl.
- **The other two ways a job can fail on memory:**
  - The worker hits a real `MemoryError`. It catches it, reports it, and the job is recorded as `failed_oom` (reason: "MemoryError").
  - The OS kills the worker before it can report anything. The job is recorded as `failed_killed` ("worker ended unexpectedly, likely out of memory").
- **Each job also records** total server RAM, server RAM available at start, and how many other jobs were running. Anyone questioning a ramp-test number can then see what else was going on.

### 7.3 Ramp test

1. An admin opens **Ramp test** from a definition and sets:
   - parameter values,
   - which Outputs to measure. The default is **Excel only**, because that's what business users ask for. The Outputs chosen are printed on the result page.
   - a list of row counts (default `100k, 250k, 500k, 1M, 1.5M, 2M, 3M, 5M`),
   - the memory cap (default: physical RAM − reserve; can be set lower, see §7.2),
   - optionally, **"narrow down."** After the first failure, this runs extra steps halfway between the last pass and the first failure, until the gap is under `NARROW_RESOLUTION` rows (default 50,000). *(This is my addition. You saw it in the mockup and accepted it.)*
2. **One Snapshot is taken when the Ramp Test starts,** and every step uses it. Editing the definition or replacing its template mid-test only affects future Jobs.
3. **Each step is an ordinary export job** (`kind = ramp_step`) with a row limit. The limit is applied by wrapping the SQL: `SELECT * FROM (<definition SQL>) WHERE ROWNUM <= :__row_limit`. ROWNUM works on every Oracle version.
4. **Steps run one at a time, and each step has the server to itself:**
   - Only one ramp test can run at a time.
   - Before each step, the dispatcher stops starting new jobs and waits for running ones to finish. The ramp test shows "waiting for an idle server."
   - While a step runs, new exports wait in the queue. Users see "queued: ramp test in progress."
   - **Between steps,** the jobs that queued during the step are released and run first. The next step then waits for an idle server again. This keeps each measurement clean without blocking users for the whole test.
   - Every step records `concurrent_jobs_at_start = 0` as proof.
5. **Only resource failures count as the ceiling.**
   - **Ceiling failures:**
     - `failed_oom`, `failed_killed`
     - `failed_oracle_limit`: Oracle ended the session while rows were being fetched, for example ORA-00028, ORA-02392, ORA-02396, ORA-03113 or ORA-03135 during the fetch. This is reported as "Oracle cut the session after X min of fetching." It's a real ceiling too, and it's the exact problem this project exists to get around.
   - **Any other failure** (an SQL error, a network error, `failed_timeout`) gets **one retry**. If it fails again, the test ends as **inconclusive**, with the reason, and no ceiling is claimed.
6. **If a step returns fewer rows than asked,** the table has run out. The test stops with the result "table exhausted at N rows; ceiling not reached."
7. **The result page** shows:
   - **the Ceiling as a range, with the last pass as the headline.** For example: "Can export up to **1,000,000** rows. Fails by 1,500,000 (out of memory at 24 GB)." We never claim a number we didn't see succeed. "Narrow down" shrinks the range.
   - a chart of peak RAM against rows, with the cap line and the failure marker,
   - a per-step table: rows, fetch time, Excel build time, JSON build time, peak RAM, sheets, xlsx size, JSON size, result,
   - the definition snapshot, the server RAM, and the other jobs running during each step.

   The page has a print stylesheet, so "Print / Save as PDF" produces a clean document.

### 7.4 Other reliability rules

- **On startup,** any job still marked `queued` or `running` from a previous process is marked `failed_restart` ("service restarted"). An unfinished ramp test is marked `interrupted`.
- **Each job has a maximum run time** (`JOB_MAX_SECONDS`). If it's exceeded, the worker is killed and the job is recorded as `failed_timeout`.
- **Retries:** opening Oracle and LDAP connections is retried with backoff on network errors, up to 3 times. SQL errors are not retried.
- **Shutdown:** the service stops accepting new jobs, waits up to `SHUTDOWN_GRACE_SECONDS` for running jobs, then kills them and marks them `failed_shutdown`.
- **SQLite** runs in WAL mode with a busy timeout. Only the main process writes to it; workers report through the queue.
- **Admins can cancel** a queued or running job. The job is recorded as `cancelled`.

### 7.5 Schedules and Latest Outputs

1. **One Schedule per Definition, at most.** It has:
   - a standard 5-field cron expression, for example `0 2 * * *`, evaluated in `SCHEDULE_TIMEZONE` (default: the server's local time zone);
   - an on/off switch;
   - a value for each Parameter.

   A value is either fixed text or a **date token** worked out when the run starts: `{today:%Y-%m-%d}`, `{yesterday:…}`, `{month_start:…}`, `{prev_month:%Y-%m}`. The editor previews the next 3 run times and the Parameter values the next run will use. If you need two timings, copy the Definition.
2. **The poller** is a background loop inside the service that runs every `SCHEDULE_POLL_SECONDS` (default 30). On each pass it finds enabled Schedules whose `next_run_at` is due. For each one, **in a single SQLite transaction**, it:
   - creates a Job (`kind = scheduled`, started by **Scheduler**, with `schedule_id` and the editing Admin recorded);
   - moves `next_run_at` to the next cron time after now.

   Moving the time when the run is picked up, not when it finishes, means each due time starts exactly one run, however long the build takes.
3. **If the previous Scheduled Run of that Definition is still queued or running,** the new occurrence is **skipped**. It's recorded in the Job Log as a `skipped` Job ("previous run still in progress"), and the Schedule still moves to its next time.
4. **Missed runs:** if the service was down past one or more due times, the poller runs the Definition **once** when it starts again (Job note "catch-up run") and then continues from the next future time. Missed runs aren't backfilled.
5. **A Scheduled Run is an ordinary Job.** It goes through the same dispatcher, Worker Limit, Memory Cap and Ramp-Step exclusivity as everything else. It uses its own Snapshot.
6. **Writing the Latest Output** works differently from an Export:
   1. The Worker checks free space on the `OUTPUT_DIR` drive. If there isn't room for the new file while the old one still exists, it fails cleanly ("not enough disk space").
   2. The Worker writes each Output straight to `OUTPUT_DIR\<definition_id>\` under a temporary name. Nothing is sent back to the main process.
   3. **Only if every Output succeeds**, the main process updates the `latest_outputs` reference in SQLite to point at the new files, then deletes the old files. There is never more than one Latest Output per Definition per Output type for longer than this swap takes.
   4. **If the run fails,** its temporary files are deleted and the previous Latest Output is left untouched.
7. **Failure:** there is no automatic retry. The Definitions list and the dashboard show "last scheduled run failed" in red, and an Admin can press **Run schedule now**.
8. **Download:** every approved Account can download a Definition's Latest Output from the Definitions list ("Latest" column, with the run time). The file is streamed from disk by its SQLite reference. The download name is `<Definition name>_<run time>.xlsx` / `.json`.
9. **Deleting a Definition** (soft delete) turns its Schedule off and deletes its Latest Output files to free disk. The Job Log is kept.
10. **On startup,** files in `OUTPUT_DIR` that no `latest_outputs` row points to are deleted. These are leftovers from a run that was interrupted mid-swap.

## 8. Screens

These were agreed from wireframes during brainstorming. The wireframes are saved in `.superpowers/brainstorm/`.

| Screen | Who | Contents |
|---|---|---|
| Login | everyone | A username/password form. Pending users see "waiting for approval" and rejected users see "access denied". |
| **A · Dashboard** | approved | **Tiles:** workers busy out of max, server RAM in use, jobs today, failures today, failed Scheduled Runs, free disk on `OUTPUT_DIR`, and the last measured ceiling per ramp-tested definition. **Below the tiles:** a "running now" table (job, definition, user, stage, rows, RAM now, elapsed) and a peak-RAM-per-job chart for the last 7 days, with failed jobs in red. |
| **C0 · Definitions list** | approved | **Controls:** search by name or SQL, filter by connection, and **+ New definition** (admin). **Columns:** name and description, connection, outputs, template and start cell, last run result and rows, last peak RAM, updated by and when. **Row actions:** Run (everyone), plus Edit, Copy, Ramp test and Delete (admin). **Also:** a "Latest" column with download links for the Latest Output and its run time, a schedule indicator (the next run time, or "last scheduled run failed" in red), and **Run schedule now** (admin). |
| **C · Definition editor** | admin | Name, description, Oracle connection (a dropdown of connections from config), SQL, outputs (xlsx and/or json), Excel layout (**Plain Workbook**, where a new definition starts, or **Fill a Template**), template upload or replace, target sheet (a dropdown filled from the uploaded template's sheet names), start cell, write headers, rows per sheet (default 1,000,000). **Copy** opens the editor pre-filled with the name "X (copy)". Saving returns to the list. **Schedule section:** on/off, cron expression, a value or date token for each Parameter, and a preview of the next 3 run times and the next run's Parameter values. Copy doesn't copy the Schedule; it starts off. |
| Delete confirm | admin | **Soft delete:** the definition is hidden from the list, but its jobs and ramp tests stay readable and are labelled "definition deleted". |
| **D · Run / job page** | approved | Parameter inputs, then **Run**. Live stages: queued, fetching, building Excel (sheet, row, total), building JSON, ready. Shows RAM now and peak so far. Download buttons appear when the job is done. Shows "result expired" after the TTL. |
| Jobs list | approved | Jobs you're allowed to see, filterable by definition, status and user. Each links to its job page. |
| Ramp test setup | admin | As described in §7.3. |
| **B · Ramp test result** | approved | As described in §7.3. Has the print stylesheet. |
| Users & access requests | admin | **Tabs:** Pending, Approved, Rejected, Disabled. **Actions:** Approve (with a role chosen from a dropdown), Reject, change role, Disable, Re-enable. The local admin's row is shown but can't be changed. A count of pending requests appears in the navigation. |
| Change password | local admin | Forced on first login. |

The UI is server-rendered with **Jinja2 + HTMX** for live updates (polling the job page and dashboard every 1 to 2 s) and charts drawn on the server as SVG. *(My call. The plan was Chart.js; SVG needs no script, prints sharply and was enough for both charts.)* All static files are bundled with the app and not loaded from a CDN, so the UI works on a closed corporate network. There is no Node build step.

## 9. Architecture

### 9.1 Layers and modules

```
app/
  domain/          entities, enums (JobStatus, Role, UserStatus), domain errors. No framework imports.
  ports/           Protocols (interfaces) the services depend on:
                     UserRepository, DefinitionRepository, JobRepository, RampTestRepository,
                     AuditRepository, MetricsRepository,
                     Authenticator (LDAP), PasswordHasher,
                     DataSource (fetch SQL into a DataFrame), ExcelWriter, JsonWriter,
                     ResultStore (in-memory Export Outputs), OutputFileStore (Latest Output files on disk),
                     ScheduleRepository, CronCalculator, JobRunner, SystemMonitor (host and process memory),
                     DiskMonitor, Clock
  services/        Use cases. Each takes its ports in its constructor:
                     AuthService, AccessAdminService, DefinitionService, JobService,
                     RampTestService, ScheduleService (claim-and-advance, date tokens),
                     LatestOutputService (swap, cleanup), DashboardService, HealthService
  adapters/
    sqlite/        SQLite repositories, schema and migrations
    ldap/          ldap3-based Authenticator
    oracle/        python-oracledb thick-mode DataSource
    excel/         openpyxl template ExcelWriter (normal mode, start cell, sheet split), pandas PlainExcelWriter
    json/          JsonWriter
    runtime/       ProcessJobRunner (dispatcher, child processes, watchdog, Windows Job Object),
                   InMemoryResultStore, LocalOutputFileStore, SchedulePoller (background loop),
                   PsutilSystemMonitor, startup environment (forces the temp folder to var\tmp)
    fakes/         FakeAuthenticator, FakeDataSource (synthetic DataFrame of a given size),
                   used by tests and by "demo mode"
  worker/          child-process entry point: takes a serializable JobSpec, builds its own adapters
                   from Settings, runs fetch → build, reports over a queue
  web/
    api/           JSON API routers (/api/...)
    pages/         HTML page routers and Jinja2 templates, HTMX partials, static files
    deps.py        FastAPI dependencies: current user, require_admin, service getters
  observability/   logging setup, request/job context, HTTP metrics middleware, health checks
  config.py        Settings (pydantic-settings, from env or .env)
  container.py     composition root: builds every adapter and service from Settings exactly once
  main.py          app factory: create_app(settings) → FastAPI, with lifespan start/stop
```

### 9.2 Dependency rules

- Dependencies point inward:

  ```
  web → services → ports ← adapters
  ```

  `domain` is used by all of them.
- **Services never import adapters or FastAPI.**
- **`container.py` is the only place that knows the concrete classes.** *(My call: a hand-written composition root plus FastAPI `Depends`, not a DI library.)*
- `create_app(settings, container=None)` lets tests pass in a container built from fakes.
- **The worker has its own small composition step.** A child process can't receive live connections, so it rebuilds the adapters it needs (DataSource, ExcelWriter, JsonWriter) from the settings it's given.
- The `ExcelWriter` port is the point where the team's library plugs in later. Its contract is: *template bytes + DataFrame + placement settings → workbook bytes, with progress callbacks.* A definition without a template uses the `PlainExcelWriter` port instead: the same contract without the template bytes.

### 9.3 Demo mode

`AUTH_BACKEND=fake` and `DATA_SOURCE=fake` switch to the fake adapters, so the whole UI, including ramp tests and out-of-memory kills, can run on a laptop with no Oracle or LDAP. The fake data source makes a DataFrame with a configurable number of columns and mixed types, so memory behaves somewhat like a real table. Ramp-test result pages from demo mode carry a clear **DEMO DATA** banner, so they can never be mistaken for evidence.

## 10. Data model (SQLite)

| Table | Key columns |
|---|---|
| `accounts` | id, username (unique, case-insensitive), source (`local`/`ldap`), display_name, email, role (`admin`/`user`/null), status (`pending`/`approved`/`rejected`/`disabled`), password_hash (local only), must_change_password, requested_at, decided_by, decided_at, last_login_at |
| `definitions` | id, name (unique among non-deleted), description, connection_name, sql_text, output_xlsx, output_json, template_blob, template_filename, template_sha256, target_sheet, start_cell, write_headers, rows_per_sheet, created_by/at, updated_by/at, deleted_at |
| `schedules` | id, definition_id (unique), cron_expr, enabled, param_values (JSON: fixed text or date tokens), next_run_at, last_job_id, updated_by, updated_at |
| `latest_outputs` | definition_id + output_type (`xlsx`/`json`) (unique pair), file_path (relative to `OUTPUT_DIR`), size_bytes, sha256, job_id, produced_at |
| `jobs` | id, kind (`export`/`ramp_step`/`scheduled`), definition_id, definition_snapshot (JSON), params (JSON, the resolved values), requested_by (null for Scheduler), schedule_id, is_catch_up, ramp_test_id, ramp_step_no, row_limit, status, stage, error_type, error_message, queued_at, started_at, finished_at, rows, columns, sheets, fetch_ms, xlsx_ms, json_ms, peak_rss_bytes, memory_cap_bytes, rows_done_at_failure, xlsx_bytes, json_bytes, host_total_mem, host_avail_mem_at_start, concurrent_jobs_at_start, worker_pid, fetch_method, cleaning_counts (JSON), retry_of_job_id. **Status values:** `queued`, `running`, `succeeded`, `skipped`, `failed_disk`, `failed_oom`, `failed_killed`, `failed_oracle_limit`, `failed_error`, `failed_timeout`, `failed_restart`, `failed_shutdown`, `cancelled`. |
| `job_events` | id, job_id, ts, stage, message, rss_bytes, rows_done. This is the progress and memory timeline, sampled about once a second. |
| `ramp_tests` | id, definition_id, definition_snapshot, params, steps (JSON list), memory_cap_bytes, narrow_down, fetch_method, status (`waiting_for_idle`, `running`, `ceiling_found`, `table_exhausted`, `inconclusive`, `cancelled`, `interrupted`), created_by, started_at, finished_at, last_pass_rows, first_fail_rows, outcome_text, is_demo |
| `audit_log` | id, ts, actor_account_id, action, target_type, target_id, details (JSON) |
| `http_metrics` | minute, route, method, status_class, count, total_ms, max_ms. These are per-minute aggregates and are kept small. |
| `schema_version` | the version number used by migrations |

**Retention:** `job_events` and `http_metrics` older than `METRICS_RETENTION_DAYS` (default 30) are deleted daily. `jobs`, `ramp_tests` and `audit_log` are kept indefinitely, because they're small and they are the evidence.

## 11. Observability

- **Logs:** one JSON object per line, written to stdout and to a rotating file capped by `LOG_FILE_MAX_BYTES × LOG_FILE_BACKUPS` (default 10 MB × 5). Every line has ts, level, logger and msg, plus `request_id`, `user` and `job_id` when they're known. Worker processes send log records to the main process through a queue, so there is one log stream.
- **Request tracing:** each HTTP request gets an `X-Request-ID`, either generated or taken from the incoming header. It is returned in the response and shown on error pages.
- **Metrics:** recorded in SQLite (§10).
  - Jobs and job events cover the export metrics.
  - `http_metrics` covers request count, latency and errors per route.
  - The dashboard shows the figures from §8, and adds an "HTTP errors / slow routes" panel for admins.
- **Health checks:**
  - `GET /health/live` answers as long as the process is up.
  - `GET /health/ready` checks SQLite, each configured Oracle connection (connect plus `SELECT 1 FROM dual`) and LDAP (connect). It reports a status and time for each. Results are cached for 15 s, so it can't be used to hammer Oracle.
- **Errors:** global exception handlers return consistent JSON for `/api` and an error page for HTML. Both include the request id. Unexpected errors are logged with their stack trace.

## 12. Configuration (environment variables or `.env`)

| Area | Settings |
|---|---|
| App | `APP_SECRET_KEY`, `SESSION_TTL_MINUTES`, `VAR_DIR` (default `<app folder>\var`; `app.db`, `outputs\`, `logs\` and `tmp\` live under it, and each can be overridden), `HOST`, `PORT`, `SESSION_COOKIE_SECURE` (default true), `TRUST_PROXY_HEADERS`, `SSL_CERTFILE` / `SSL_KEYFILE` (optional, for direct HTTPS) |
| Local admin | `LOCAL_ADMIN_USERNAME` (default `admin`), `LOCAL_ADMIN_INITIAL_PASSWORD` (used only when the account is first created) |
| LDAP | `AUTH_BACKEND` (`ldap`/`fake`), `LDAP_URL`, `LDAP_USE_SSL`, `LDAP_USER_DN_TEMPLATE` (direct bind) **or** `LDAP_BIND_DN` + `LDAP_BIND_PASSWORD` + `LDAP_BASE_DN` + `LDAP_USER_FILTER` (search, then bind), `LDAP_TIMEOUT_SECONDS` |
| Oracle | `DATA_SOURCE` (`oracle`/`fake`), `ORACLE_CLIENT_LIB_DIR`, `ORACLE_CONNECTIONS` (JSON: name → dsn, user, password), `ORACLE_FETCH_METHOD` (`read_sql`/`arrow`), `ORACLE_FETCH_ARRAYSIZE` (default 5000). Passwords live only in the environment, never in SQLite. |
| Workers | `WORKER_MAX` (1–32), `MEMORY_RESERVE` (default 4 GB; the default cap is physical RAM minus this), `MIN_HOST_FREE_MEMORY`, `WATCHDOG_INTERVAL`, `JOB_MAX_SECONDS` (default 4 h), `SHUTDOWN_GRACE_SECONDS`, `MEMORY_BALLAST` (default 0; for testing, RAM the service holds while it runs, to simulate a busy server) |
| Results | `RESULT_TTL_MINUTES` (30), `RESULT_STORE_MAX_BYTES` |
| Ramp | `RAMP_DEFAULT_STEPS`, `NARROW_RESOLUTION` |
| Schedules | `SCHEDULE_POLL_SECONDS` (30), `SCHEDULE_TIMEZONE` (default: server local time zone), `OUTPUT_DIR` |
| Logs and metrics | `LOG_LEVEL`, `LOG_FILE`, `LOG_FILE_MAX_BYTES`, `LOG_FILE_BACKUPS`, `METRICS_RETENTION_DAYS` |

The service refuses to start, with a clear message, if a required setting is missing.

**Hosting** *(my call)*: the service runs either behind a TLS reverse proxy (IIS, with `TRUST_PROXY_HEADERS=true`) or with uvicorn serving HTTPS directly (`SSL_CERTFILE`/`SSL_KEYFILE`). LDAP passwords come through the login form, so the service logs a loud warning at startup if neither is set up.

### 12.1 Packaging and running (offline Windows x64)

**Project tooling.** The project uses `pyproject.toml` and `uv.lock`, with Python 3.12 pinned in `.python-version`. Developers use `uv sync` and `uv run`.

**`deploy.bat`** runs on an internet-connected Windows x64 build machine:
1. It runs `uv sync --frozen`, then `uv run pytest`. **If any test fails, it stops and builds no zip.**
2. It assembles `dist\oracle_export_service-<version>\`:
   - `python\`: a portable CPython 3.12 from `uv python install` (python-build-standalone). It runs from any folder.
   - `site-packages\`: every runtime dependency at the exact versions in `uv.lock`. They're exported with `uv export --frozen --no-dev` and installed with `uv pip install --target`.
   - `instantclient\`: copied from `INSTANT_CLIENT_DIR` if that is set on the build machine. Otherwise the build prints a warning that the server must supply it.
   - `app\`: source code, Jinja templates and static files.
   - `run.bat`, `.env.example` and `README.md`.
3. It zips that folder into `dist\oracle_export_service-<version>.zip`.

There is **no virtual environment** ([ADR 0005](../../adr/0005-offline-bundle-without-venv.md)). The zip **never** contains `var\` or `.env`.

**`run.bat`** does the following:
- Sets `TEMP`, `TMP` and `TMPDIR` to `<app folder>\var\tmp`, creating the folder if needed.
- If a bundled `python\` exists, it runs that interpreter with `PYTHONPATH=site-packages;app`. Otherwise (on a dev machine) it uses `uv run`.
- Starts the service in the foreground and returns the service's exit code.

**The temp folder is forced locally twice.** `run.bat` sets it, and the app sets it again first thing at startup, before anything imports a library that might cache the temp path. That second pass sets the `TEMP`/`TMP`/`TMPDIR` environment variables and `tempfile.tempdir` to `var\tmp`, so it holds even when the app is started another way. Workers inherit it. `var\tmp` is emptied at every start. Scheduled Runs write their temporary files in `var\outputs\` instead, so the final rename stays on the same drive.

**On the offline server:**
1. Install the Microsoft Visual C++ runtime that Instant Client needs. This is the one prerequisite. If it's missing, `/health/ready` says so.
2. Unzip the package.
3. Copy `.env.example` to `.env` and fill it in.
4. Run `run.bat`.

To keep the service running after a reboot, the README shows how to set up a Windows **Task Scheduler** "At startup" task with restart-on-failure. No third-party service wrapper or installer is used.

**Upgrade:**
1. Stop the service.
2. Unzip the new version over the old folder.
3. Start the service again. Database migrations apply automatically on start.

`var\` and `.env` are untouched.

## 13. Testing

- **Services:** unit tests using fakes and an in-memory or temporary SQLite. They cover the approval flow, permission checks, definition CRUD, soft delete, the job state machine and ramp-test stop rules (including narrow-down and "table exhausted").
- **Excel writer:** tests against small templates. They check the start cell, headers on and off, a split at a small `rows_per_sheet`, that the template's styles are kept on every split sheet, and sheet naming.
- **Job runner:** tests with real child processes and the fake data source. They cover:
  - a normal run,
  - a cap exceeded, so the watchdog kills the worker and the job becomes `failed_oom`,
  - a real `MemoryError` path,
  - the timeout,
  - a cancel,
  - restart recovery.
- **Web:** tests with FastAPI's TestClient. They check that login hands out the right status, that pages are blocked by role, and the result download and expiry.
- **Schedules:** tests with a fake clock. They cover:
  - cron next-time calculation in the configured time zone,
  - date-token resolution,
  - claim-and-advance in one transaction (a long run is never claimed twice),
  - skipping when the previous run is still going,
  - a single catch-up run after downtime,
  - the Latest Output swap: success replaces the old file, failure keeps it, a full disk gives `failed_disk`,
  - orphan cleanup on startup.
- **Startup environment:** a test that `TEMP`, `TMP` and `tempfile.gettempdir()` point at `var\tmp` after the app starts.
- **Where tests run:** all tests run on Windows x64, the only target.
- **Not covered by automated tests:** real Oracle thick mode and real LDAP. They are checked by hand against the team's environment, using `/health/ready` and one real export.

## 14. Decided by you

- FastAPI service with a web UI and LDAP login.
- Full separation of concerns, modular code and dependency injection.
- Observability, reliability, monitoring, metrics and logging.
- Oracle in thick mode. pandas reads the full data into RAM. openpyxl writes Excel and the JSON is built in RAM. Max RAM usage is measured.
- SQLite stores definitions, job logs and the rest of the app state.
- The purpose is to show business users how many rows can be exported before it errors out.
- Up to 32 workers.
- Excel splits every 1M rows.
- openpyxl normal mode (not write-only), filling an Excel template that openpyxl loads.
- The template is optional: a definition can instead get a plain workbook written by pandas (`DataFrame.to_excel`). *(2026-12-19.)*
- The start cell is configurable.
- The template's start row is a style row. Its style is copied down to every data row column by column, including cells whose value is null.
- Metrics are saved in SQLite log tables. There's no external monitoring tool, because you have your own custom dashboard.
- Two roles, admin and user.
- Only approved users get in. A local admin exists by default, approves access requests with a role, and can make others admin.
- Screens A, B, C0, C and D as wireframed, with C opened from the C0 list.
- **Ceiling:** it's the range from the last pass to the first failure, and the last pass is the headline number.
- **Ramp tests** measure Excel only by default. Each step gets the server to itself, and queued jobs run between steps. One Snapshot is used for the whole test.
- **Access:** every approved Account can run every Definition. Export downloads go to the person who ran it and to Admins.
- **"Account" is the word for a person,** and "User" is only a Role. When an Account is disabled, its queued Exports are cancelled and a running one finishes.
- **Schedules:** each Definition can have one cron Schedule. A poller checks every 30 s. The Schedule advances when the run is picked up. A due run is skipped if the previous one is still going. After downtime there's one catch-up run and no backfill. There's no automatic retry, and an Admin can press "Run schedule now".
- **Schedule Parameters** can be fixed text or date tokens.
- **The Latest Output** is kept on disk, and a reference to it is stored in SQLite. Only one is kept, and it's replaced only when a run succeeds. Every approved Account can download it. The Scheduler is recorded as the starter.
- **Tooling and packaging:**
  - uv and Python 3.12.
  - Offline Windows x64 is the only target.
  - `deploy.bat` runs the tests and then builds a zip with portable Python, `site-packages` and Instant Client, with no venv.
  - `run.bat` works both on the dev machine and from the bundle.
  - Runtime data lives in `var\`, and upgrades are unzip-over.
  - The temp folder is forced to `var\tmp`.
  - Task Scheduler keeps the service running after reboot.
- **Decision records:** ADRs 0001 to 0005 are in `docs/adr/`.

## 15. My calls (please check)

- Each job runs in a fresh child process; a pool of long-lived processes isn't used.
- A watchdog enforces a memory cap that is always on. The default cap is physical RAM minus a 4 GB reserve, measured as private committed memory. It's also enforced by a Windows Job Object.
- An admission check on free server RAM decides whether a queued job can start.
- The default fetch is `pd.read_sql`, and `arrow` can be selected instead. The method used is recorded and shown.
- Data cleaning for Excel: timezones dropped, illegal characters removed, text over 32,767 characters cut. Counts are recorded.
- Bind parameters are strings only. Conversion is done in the SQL.
- Only resource failures (memory, OS kill, or Oracle cutting the session) count as the ceiling. Other failures are retried once, then the test is marked inconclusive.
- Hosting can be a reverse proxy or direct HTTPS, and the README covers running it as a service.
- When headers are on, they go in the row above the start cell, so the start row stays the style row. Template content below the start row is overwritten, not shifted down.
- Results stay in memory for 30 minutes, with a total size cap. Ramp steps keep only sizes.
- The ramp test uses a ROWNUM wrapper, runs steps one at a time, stops at the first failure, offers optional narrow-down and detects "table exhausted".
- Each job saves a snapshot of the definition, so old evidence stays accurate after edits.
- Templates are stored in SQLite.
- Delete is a soft delete.
- The local admin must change the password on first login, and can't be deleted or demoted.
- Any admin can approve users.
- LDAP groups are not used.
- The UI uses Jinja2 + HTMX, bundled locally, with charts drawn on the server as SVG.
- The composition root is hand-written; no DI library.
- Demo mode uses fake LDAP and a fake Oracle source, with a DEMO DATA banner.
- JSON output format is described in §7.1, step 7.
- Copying a Definition doesn't copy its Schedule.
- Deleting a Definition deletes its Latest Output files.
- Orphaned output files are cleaned up on startup.

## 16. Left to the builder

- Library choices within the constraints, such as ldap3, argon2 or bcrypt, and structlog or the standard logging module.
- Exact HTML and CSS styling.
- Page sizes and pagination.
- Migration mechanism details.
- How often progress events are sent.
- The exact psutil fields the worker uses to report its peak memory.
- The cron library (for example croniter) and the exact date-token syntax, within the forms given in §7.5.
- Exact chart styling.