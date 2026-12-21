# Oracle Export Service

This service exports large Oracle query results into Excel templates and JSON, entirely in memory. It also measures how many rows the server can export before it runs out of resources, so the team can show business users where the limit is.

## Language

### Exports

**Definition**:
A saved, named export. It holds the SQL, which Oracle connection to use, which Outputs to produce, and whether the Excel Output fills a Template or is a Plain Workbook.
_Avoid_: report, query, saved query

**Parameter**:
A named `:placeholder` in a Definition's SQL. The person running the Definition fills it in as text.
_Avoid_: filter, argument, variable

**Template**:
The Excel workbook a Definition's data is written into, for a Definition that has one.
_Avoid_: base file, skeleton, layout

**Plain Workbook**:
An Excel Output built without a Template: pandas writes the rows into a new workbook, on a sheet called Data, with no formatting except dates.
_Avoid_: default workbook, blank template, raw export

**Target Sheet**:
The sheet in the Template that receives the data.
_Avoid_: data tab

**Start Cell**:
The cell that receives the first data value. In a Template, its row is the Style Row.
_Avoid_: anchor, dump cell, origin

**Style Row**:
The Template row at the Start Cell. Its formatting is repeated, column by column, onto every data row, including cells whose value is empty.
_Avoid_: format row, sample row

**Split Sheet**:
The next sheet the data continues on once the current one has reached its row limit: a fresh copy of the untouched Target Sheet, or in a Plain Workbook a new sheet.
_Avoid_: overflow sheet, page, part

**Output**:
A file a Job builds in memory: either the Excel Output or the JSON Output.
_Avoid_: result, report, attachment, dump

### Jobs

**Job**:
One execution of a Definition, from queued to a final status, run by a single Worker.
_Avoid_: task, run, process

**Export**:
A Job that a person starts to get Outputs to download. Its Outputs live only in memory.
_Avoid_: download, extract

**Worker**:
A short-lived child process that runs exactly one Job and then exits.
_Avoid_: thread, slot, executor

**Snapshot**:
A frozen copy of a Definition, taken when a Job or Ramp Test begins. The Job is always judged against its Snapshot, even if the Definition is edited later.
_Avoid_: version, revision

**Peak Memory**:
The most private committed memory a Worker used during its Job.
_Avoid_: max RAM, RSS, memory usage

**Memory Cap**:
The memory limit at which a Worker is stopped and its Job counts as out of memory.
_Avoid_: RAM limit, quota

**Memory Ballast**:
RAM the service holds on purpose while it runs, so Exports see a server that much busier. Used only for testing.
_Avoid_: data pack, pre-allocated RAM, dummy load

**Schedule**:
A Definition's cron timing, together with the Parameter values to use when it fires. A Definition has at most one Schedule.
_Avoid_: cron job, timer, trigger

**Scheduled Run**:
A Job that a Schedule starts, as opposed to an Export started by a person.
_Avoid_: batch, cron job, automatic export

**Latest Output**:
The Outputs of a Definition's most recent successful Scheduled Run. They are kept on disk until the next Scheduled Run succeeds.
_Avoid_: version, snapshot, archive, last file

**Job Log**:
The stored record of every Job: its timings, row counts, Peak Memory, Output sizes and final status.
_Avoid_: history, audit log

### Ramp testing

**Ramp Test**:
A series of Ramp Steps run on one Definition at increasing row counts, to find how many rows the server can export.
_Avoid_: stress test, load test, benchmark

**Ramp Step**:
A Job inside a Ramp Test. It is limited to a set number of rows, and its Outputs are measured and then thrown away.
_Avoid_: iteration, trial

**Ceiling Failure**:
A Ramp Step failure caused by a resource running out: the Memory Cap is hit, the Worker is killed, or Oracle ends the session during the fetch.
_Avoid_: error, crash

**Ceiling**:
The range between a Ramp Test's last passing row count and its first Ceiling Failure. The last passing count is the number that gets quoted.
_Avoid_: max rows, limit, capacity

### Access

**Account**:
A person known to the service, either the Local Admin or someone who has logged in through LDAP. It has a status and, once approved, a Role.
_Avoid_: user (for the person), login, member

**Local Admin**:
The one built-in account that does not come from LDAP. It is the first Admin and the fallback when LDAP is unavailable.
_Avoid_: root, superuser, service account

**Access Request**:
The record created the first time an unknown LDAP person logs in successfully. It waits until an Admin approves it with a Role or rejects it.
_Avoid_: signup, registration

**Role**:
What an approved Account may do: either **Admin** or **User**. "User" means only this Role, never a person in general.
_Avoid_: group, permission level

**Audit Log**:
The stored record of who changed access, Definitions or Ramp Tests, and when.
_Avoid_: Job Log, activity log
