# 08: Oracle fetch options, session-limit failures and readiness

**What to build:**
- Admins can choose how rows are fetched from Oracle.
- When Oracle cuts a session, that's reported as its own kind of failure.
- Brief network errors when connecting are retried.
- A readiness check tells operators whether SQLite, Oracle and LDAP can be reached.

See spec §7.1 step 5, §7.3 and §11.

**Blocked by:** 05 (First Export end-to-end)

**Status:** ready-for-agent

**Fetching**
- [ ] `ORACLE_FETCH_METHOD` is `read_sql` (the default) or `arrow` (oracledb's `fetch_df_all`, converted to pandas). The method used is recorded on the Job.
- [ ] `ORACLE_FETCH_ARRAYSIZE` defaults to 5000.
- [x] LOBs come back as plain `str` or `bytes`, because LOB fetching is turned off. The Worker never holds LOB locators. *(Done in 05: the Oracle source sets `fetch_lobs = False`.)*

**Oracle failures**
- [ ] These errors during the fetch mean Oracle ended the session: ORA-00028, ORA-02392, ORA-02396, ORA-03113 and ORA-03135. They make the Job `failed_oracle_limit`, with the message "Oracle cut the session after X min of fetching".
- [ ] Opening an Oracle or LDAP connection is retried with backoff on network errors, up to 3 times.
- [ ] SQL errors are not retried. They make the Job `failed_error`, with the ORA message.

**Readiness**
- [ ] `GET /health/ready` checks three things and reports a status and time for each:
  - SQLite;
  - each configured Oracle connection (connect, then `SELECT 1 FROM dual`);
  - LDAP (connect).

  Results are cached for 15 s.
- [ ] A missing Instant Client or a missing Visual C++ runtime is reported with a clear message, both in `/health/ready` and when a Job fails because of it.

**Testing**
- [ ] Automated tests cover the error classification, using fakes.
- [ ] A short checklist documents how to verify thick mode and real LDAP by hand against the team's environment.
