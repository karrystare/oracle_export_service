# 10: Ramp Step exclusivity

**What to build:** Each Ramp Step runs with the server to itself, so nobody can dismiss its numbers. Other people's Exports are still not blocked for the whole Ramp Test. See spec §7.3, step 4.

**Blocked by:** 09 (Ramp Test core)

**Status:** ready-for-agent

- [ ] Only one Ramp Test can run at a time. Trying to start a second is refused with a clear message.
- [ ] **Before each step:** the dispatcher stops starting new Jobs and waits for the running ones to finish. Meanwhile, the Ramp Test shows "waiting for an idle server".
- [ ] **During a step:** newly queued Jobs, whether Exports or Scheduled Runs, wait. Their job page shows "queued: ramp test in progress".
- [ ] **Between steps:** the Jobs that queued during the step are released and run first. The next step then waits for an idle server again.
- [ ] Every step records `concurrent_jobs_at_start = 0`, and the result page shows it.
- [ ] Cancelling the Ramp Test releases the hold immediately.
