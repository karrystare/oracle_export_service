# 09: Ramp Test core

**What to build:** An Admin runs a Ramp Test on a Definition and gets a printable result page. The page states how many rows the server can export before a Ceiling Failure, and shows the evidence. See spec §7.3 and the glossary (Ramp Test, Ramp Step, Ceiling, Ceiling Failure).

**Blocked by:** 06 (Template fidelity), 07 (Memory guard and job lifecycle)

**Status:** done

**Setup (Admin, opened from the Definitions list)**
- [x] The Admin sets the Parameter values and the row-count steps. The default steps are 100k, 250k, 500k, 1M, 1.5M, 2M, 3M and 5M.
- [x] The Admin sets the Memory Cap. The default is physical RAM minus the reserve, and it can be set lower.
- [x] The Admin chooses which Outputs to measure. The default is Excel only.
- [x] One Snapshot is taken at the start, and every step uses it, even if the Definition is edited mid-test.

**Steps**
- [x] Each Ramp Step is an ordinary Job (kind `ramp_step`). Its row limit is applied by wrapping the SQL: `SELECT * FROM (<sql>) WHERE ROWNUM <= :__row_limit`.
- [x] Each step's Outputs are measured (their sizes recorded) and then thrown away, never stored.
- [x] Steps run one at a time, in order.

**When the test stops**
- [x] **At the first Ceiling Failure** (`failed_oom`, `failed_killed` or `failed_oracle_limit`), the test ends as `ceiling_found`.
- [x] **If a step returns fewer rows than asked,** the test ends as `table_exhausted`: "table exhausted at N rows; ceiling not reached".
- [x] **Any other failure** is retried once, linked through `retry_of_job_id`. If it fails again, the test ends as `inconclusive`, with the reason, and no Ceiling is claimed.

**Result page (B), visible to every approved Account**
- [x] The headline reads "Can export up to <last pass> rows. Fails by <first fail> (<reason>)".
- [x] A chart shows Peak Memory against rows, with the cap line and the failure marker.
- [x] A per-step table shows: rows, fetch time, Excel build time, JSON build time, Peak Memory, sheets, xlsx size, json size and result.
- [x] The page also shows the Snapshot's details, the fetch method, which Outputs were measured, the server's RAM, and how many other Jobs were running during each step.
- [x] A print stylesheet produces a clean PDF.
- [x] Ramp Tests run in demo mode (fake data source) are flagged `is_demo` and show a DEMO DATA banner, both on screen and when printed.

**Other**
- [x] There's a Ramp Tests list page.
- [x] On startup, any unfinished Ramp Test is marked `interrupted`.
- [x] The Audit Log records Ramp Test starts.

**Carried over from 04**
- [x] A Ramp Test whose Definition has since been deleted stays readable and is labelled "definition deleted".
