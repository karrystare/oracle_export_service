# 07: Memory guard and job lifecycle

**What to build:** Every Job's Peak Memory is measured and shown live. A Job can fail by going over its Memory Cap, running out of memory, being killed, or running too long. Whichever happens, it fails cleanly with the reason recorded, and the service stays up. Admins can cancel Jobs, and a restart or shutdown never leaves a Job stuck. See spec §7.2 and §7.4.

**Blocked by:** 05 (First Export end-to-end), 03 (LDAP login and Access Requests)

**Status:** ready-for-agent

**Measuring memory**
- [ ] The watchdog samples each Worker's private committed memory every `WATCHDOG_INTERVAL` (0.25 s) and keeps the highest value per Job.
- [ ] About once a second it writes a `job_events` sample with the memory, rows done and stage.
- [ ] Peak Memory is the higher of two numbers: the watchdog's highest sample, and the Worker's own peak commit reading at exit.
- [ ] The job page shows RAM now and the peak so far.

**The Memory Cap**
- [ ] The default Memory Cap is physical RAM minus `MEMORY_RESERVE` (4 GB).
- [ ] Each Worker is also placed in a Windows Job Object with the cap as its process memory limit.

**How a Job can fail**
- [ ] **Over the cap:** the watchdog kills the Worker. The Job is `failed_oom`, with the cap, the last stage and `rows_done_at_failure`.
- [ ] **A real `MemoryError` in the Worker:** the Job is `failed_oom`, with the reason "MemoryError".
- [ ] **The Worker dies without reporting:** the Job is `failed_killed` ("worker ended unexpectedly, likely out of memory").
- [ ] **Longer than `JOB_MAX_SECONDS` (default 4 h):** the Worker is killed and the Job is `failed_timeout`.
- [ ] In all these cases, the service keeps answering requests during and after the failure. A test covers this.

**What a Job records about the server**
- [ ] `host_total_mem`, `host_avail_mem_at_start`, `concurrent_jobs_at_start` and `memory_cap_bytes`.

**Lifecycle**
- [ ] A queued Job doesn't start while the server's available memory is below `MIN_HOST_FREE_MEMORY`.
- [ ] An Admin can cancel a queued or running Job. It becomes `cancelled`.
- [ ] **On startup:** Jobs left `queued` or `running` become `failed_restart` ("service restarted").
- [ ] **On shutdown:** the service stops accepting new Jobs and waits up to `SHUTDOWN_GRACE_SECONDS`. It then kills what's still running and marks those Jobs `failed_shutdown`.
- [ ] **Disabling an Account** cancels its queued Exports. Its running Export finishes.

**Tests**
- [ ] Tests cover:
  - going over the cap, using a fake source that allocates more than a small cap;
  - the `MemoryError` path;
  - the timeout;
  - a cancel;
  - restart recovery.
