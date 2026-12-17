# 15: Dashboard

**What to build:** After logging in, every Account sees what the server is doing now and how exports have behaved recently. Admins also see how the web service itself is doing. See spec §8 (screen A).

**Blocked by:** 07 (Memory guard and job lifecycle), 09 (Ramp Test core), 12 (Schedule to Latest Output), 14 (Request metrics and error handling)

**Status:** ready-for-agent

**Tiles**
- [ ] Workers busy out of `WORKER_MAX`.
- [ ] Server RAM in use out of the total.
- [ ] Jobs today and failures today.
- [ ] Failed Scheduled Runs.
- [ ] Free disk on the `OUTPUT_DIR` drive.
- [ ] The last measured Ceiling for each ramp-tested Definition, linking to its result page.

**Running now**
- [ ] A table that refreshes every 1 to 2 s, with these columns: Job, Definition, who started it (an Account, Scheduler, or "Ramp step n/m"), stage, rows, RAM now and elapsed time.

**Peak Memory chart**
- [ ] Peak Memory per Job over the last 7 days, with failed Jobs in red. It uses Chart.js, bundled locally.

**Admins only**
- [ ] A panel of HTTP errors and the slowest routes, from `http_metrics`.

**Data source**
- [ ] Every figure is read from the SQLite tables, so the team's own dashboard can read the same data.
