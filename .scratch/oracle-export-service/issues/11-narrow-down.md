# 11: Narrow down

**What to build:** After a Ramp Test's first Ceiling Failure, optional extra steps pin the Ceiling down to a narrow range. See spec §7.3, step 1.

**Blocked by:** 09 (Ramp Test core)

**Status:** ready-for-agent

**Starting it**
- [ ] "Narrow down" can be ticked at setup.
- [ ] It can also be started later from the result page of a `ceiling_found` Ramp Test. It then continues the same Ramp Test with the same Snapshot.

**How it narrows**
- [ ] It runs a step at the midpoint between the last pass and the first failure, moves the matching end of the range, and repeats until the gap is under `NARROW_RESOLUTION` (default 50,000 rows).
- [ ] Narrowing steps follow the same rules as other steps: the stop rules, the retry rule and exclusivity.
- [ ] If a failure that isn't a Ceiling Failure happens while narrowing, narrowing stops but the range already found is kept. The result page notes that narrowing was incomplete.

**Result page**
- [ ] The headline and chart update to show the narrowed range.
- [ ] Narrowing steps are labelled as such in the step table.
