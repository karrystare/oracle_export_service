# 12: Schedule to Latest Output

**What to build:** An Admin gives a Definition a cron Schedule. Scheduled Runs fire on time, and each Definition keeps a single Latest Output on disk that every approved Account can download. See spec §7.5 and ADR 0004.

**Blocked by:** 05 (First Export end-to-end)

**Status:** done

**Setting up a Schedule (in the editor)**
- [x] The Schedule section has an on/off switch and a 5-field cron expression. An invalid expression is rejected.
- [x] Each Parameter gets a value. A value is either fixed text or a date token: `{today:fmt}`, `{yesterday:fmt}`, `{month_start:fmt}` or `{prev_month:fmt}`.
- [x] The section previews the next 3 run times (in `SCHEDULE_TIMEZONE`, which defaults to the server's local zone) and the Parameter values the next run will use.
- [x] A Definition has at most one Schedule. Copying a Definition doesn't copy its Schedule.

**The poller**
- [x] It runs inside the service every `SCHEDULE_POLL_SECONDS` (30).
- [x] For each enabled Schedule that is due, it does two things in one SQLite transaction:
  - creates a Job (kind `scheduled`, started by Scheduler), recording the `schedule_id`, the Admin who last edited the Schedule, and the worked-out Parameter values;
  - moves `next_run_at` to the next cron time after now.
- [x] A long run is never picked up twice. A test proves this with a fake clock.
- [x] Scheduled Runs go through the same dispatcher, Worker Limit and Memory Cap as other Jobs.

**Writing the Latest Output**
- [x] The Worker writes each Output straight to `OUTPUT_DIR` (`var\outputs\<definition>\`) under a temporary name.
- [x] When every Output has succeeded, the `latest_outputs` reference is updated (path, size, sha256, Job, time produced) and the old files are deleted.
- [x] Only one Latest Output per Definition per Output type remains.

**Downloading**
- [x] The Definitions list has a "Latest" column with download links and the run time. Every approved Account can use it.
- [x] Files are streamed from disk and named "<Definition name>_<run time>.xlsx" or ".json".
- [x] The list also shows each Schedule's next run time.

**Run schedule now**
- [x] An Admin can press "Run schedule now" to create a Scheduled Run immediately.
- [x] The Audit Log records Schedule changes and every "Run schedule now".
