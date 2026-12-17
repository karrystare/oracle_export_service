# Checking by hand against real servers

The automated tests use stand-ins for Oracle and LDAP. Run these checks once on the server, and again
after changing the Instant Client, the Oracle connections or the LDAP settings. You need an Admin
login, and a test database where a DBA can help with the session-limit check.

## Oracle in thick mode

1. **Instant Client.** Install Oracle Instant Client Basic (64-bit) and the Visual C++ Redistributable
   its README names. Set `ORACLE_CLIENT_LIB_DIR` to the Instant Client folder (or put it on `PATH`).
2. **Readiness.** Start the service. Logged in as an Admin, open `/health/ready`. Every `oracle:<name>`
   check should be `ok`, with a time in `ms`.
3. **Thick mode, for certain.** Create a Definition on that connection with JSON output and this SQL:
   ```sql
   select client_driver from v$session_connect_info where sid = sys_context('userenv', 'sid')
   ```
   Run it. The JSON should say `python-oracledb thk : ...`. `thk` is thick mode; `thn` would be thin.
4. **Both fetch methods.** Run a Definition with a few thousand rows. The job page says `read_sql`.
   Set `ORACLE_FETCH_METHOD=arrow`, restart, and run it again: same rows in the Outputs, and the job
   page says `arrow`.
5. **LOBs.** Run a Definition that selects a CLOB column. The Excel and JSON Outputs show the text.
6. **Oracle ends the session.** Start a Definition with a long fetch. While it fetches, ask the DBA to
   kill its session (`ALTER SYSTEM KILL SESSION '<sid>,<serial#>' IMMEDIATE`). The Job should end as
   "Failed: Oracle cut the session", saying after how many minutes and which ORA error.
7. **Connection retries.** Point a connection's `dsn` at a port nothing listens on, and restart. A Job on
   it fails after about 3 seconds with "Oracle didn't answer after 3 tries". Put the `dsn` back.
8. **Missing Instant Client.** Set `ORACLE_CLIENT_LIB_DIR` to a folder without it, and restart.
   `/health/ready` (as an Admin) and a Job on that connection both say the Instant Client wasn't found,
   and how to fix it. Put the setting back.

## LDAP

1. **Settings.** `AUTH_BACKEND=ldap`, `LDAP_URL=ldaps://<your domain controller>`, and either
   `LDAP_USER_DN_TEMPLATE` or the search settings (`LDAP_BIND_DN`, `LDAP_BIND_PASSWORD`, `LDAP_BASE_DN`,
   `LDAP_USER_FILTER`).
2. **Readiness.** `/health/ready` shows `ldap` as `ok`.
3. **Certificate.** If `ldap` fails with a certificate error, Windows doesn't trust the CA that signed
   the server's certificate. Set `LDAP_CA_CERTS_FILE` to that CA's certificate (PEM) and restart. Never
   work around it with a plain `ldap://` URL: people's passwords would cross the network unencrypted.
4. **Logging in.** With a real account, ask for access. The request shows your display name and email.
   The Local Admin approves it, and you can log in. A wrong password is refused.
5. **Unreachable server.** Set `LDAP_URL` to a host that doesn't answer, and restart. `/health/ready`
   shows `ldap` as `failed`, and the login page says the directory can't be reached (no password is
   reported as wrong). Put the setting back.
