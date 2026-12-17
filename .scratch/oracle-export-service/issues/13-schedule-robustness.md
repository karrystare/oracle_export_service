# 13: Schedule robustness

**What to build:** Schedules behave sensibly when runs overlap, the service was down, a run fails, the disk is short, or a Definition is deleted. A failure never loses the previous good Latest Output. See spec §7.5, steps 3 to 10.

**Blocked by:** 12 (Schedule to Latest Output)

**Status:** ready-for-agent

**Overlap and downtime**
- [ ] If a Schedule comes due while the same Definition's previous Scheduled Run is still queued or running, a `skipped` Job is recorded ("previous run still in progress") and the Schedule moves to its next time.
- [ ] If the service was down past one or more due times, exactly one catch-up run happens when it starts (`is_catch_up`, noted "catch-up run"). After that the Schedule continues from the next future time. Missed runs are not backfilled.

**Failures**
- [ ] When a run fails, its temporary files are deleted. The previous Latest Output is left untouched and can still be downloaded. There's no automatic retry.
- [ ] Before writing, the Worker checks the free space on the `OUTPUT_DIR` drive. If there isn't enough, the Job is `failed_disk` ("not enough disk space") and the old Latest Output is untouched.
- [ ] The Definitions list and the dashboard show "last scheduled run failed" in red.

**Cleanup**
- [ ] Soft-deleting a Definition turns its Schedule off and deletes its Latest Output files. The Job Log is kept.
- [ ] On startup, files in `OUTPUT_DIR` that no `latest_outputs` reference points to are deleted.

**Tests**
- [ ] Tests use a fake clock and a fake disk monitor.
