# 05: First Export end-to-end

**What to build:** An approved Account runs a Definition with Parameter values, watches the Job move through its stages, and downloads the Excel and/or JSON Outputs. A fresh Worker process builds them entirely in memory. See spec §7.1 and ADRs 0001 to 0003.

**Blocked by:** 04 (Definitions list and editor)

**Status:** done

**Starting a run**
- [x] The Run page has a text input for each Parameter. Parameters are always bound as strings.
- [x] Clicking Run creates a Job (kind `export`, status `queued`). The Job stores the Parameter values and a Snapshot of the Definition: its SQL, its settings and the Template's hash.

**The Worker**
- [x] The dispatcher starts each queued Job in a fresh child process. No more than `WORKER_MAX` (1 to 32) run at once.
- [x] The Worker fetches every row into a DataFrame through the DataSource port, then closes the cursor and connection before building anything. The DataSource is either:
  - the Oracle thick-mode adapter, using `ORACLE_CLIENT_LIB_DIR`, the connections in `ORACLE_CONNECTIONS`, and `pd.read_sql`; or
  - the fake source, when `DATA_SOURCE=fake`.
- [x] **The Excel Output:** the Worker loads the Template in normal mode (not write-only) and writes values from the Start Cell on the Target Sheet. Styling and splitting come in ticket 06.
- [x] **The JSON Output:** an array of row objects. Dates are ISO-8601, numbers are numbers, and NULL is `null`.
- [x] Both Outputs are saved in memory. Nothing is written to disk.
- [x] The Excel writer sits behind the ExcelWriter port. It takes the Template bytes, the DataFrame and the placement settings, returns the workbook bytes, and reports progress through callbacks.
- [x] The Worker reports stage changes and rows written over a queue. Only the main process writes to SQLite.

**Watching and downloading**
- [x] The job page (D) polls every 1 to 2 s and shows the stages: Queued → Fetching → Building Excel (row x of total) → Building JSON → Ready. The download buttons appear when it's ready.
- [x] Outputs stay in memory for `RESULT_TTL_MINUTES` (30) and within `RESULT_STORE_MAX_BYTES`, with the oldest discarded first. An expired Output shows "result expired; run again".
- [x] Only the Account that ran the Export, and Admins, can download it. The download filename includes the Definition's name.

**Records**
- [x] The Job Log records rows, columns, `fetch_ms`, `xlsx_ms`, `json_ms`, the xlsx and json sizes, status, timestamps, fetch method and worker pid.
- [x] The Jobs list shows the User Role its own Jobs and shows Admins every Job. It can be filtered by Definition, status and Account.
- [x] The Definitions list shows each Definition's last run result and row count.

**Tests**
- [x] Tests use real child processes with the fake data source.

**Carried over from 04**
- [x] A Job whose Definition has since been deleted stays readable and is labelled "definition deleted".
