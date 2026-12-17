# 03: LDAP login and Access Requests

**What to build:** Anyone in LDAP can ask for access just by logging in. An Admin approves them with a Role, or rejects them. Admins can later change Roles, make others Admin, and disable or re-enable Accounts. See spec §6.3.

**Blocked by:** 02 (Local Admin login)

**Status:** ready-for-agent

**LDAP login**
- [ ] The LDAP authenticator supports two ways to log in. The first is a direct bind using `LDAP_USER_DN_TEMPLATE`. The second searches first with `LDAP_BIND_DN`, `LDAP_BIND_PASSWORD`, `LDAP_BASE_DN` and `LDAP_USER_FILTER`, then binds as the person found.
- [ ] The authenticator reads the person's display name and email. It honours `LDAP_USE_SSL` and `LDAP_TIMEOUT_SECONDS`. LDAP groups are never used.
- [ ] `AUTH_BACKEND=fake` swaps in a fake authenticator for demo mode and tests.

**Access Requests**
- [ ] The first successful LDAP login of an unknown person creates an Access Request (status pending, no Role). The page says "Your access request is waiting for approval".
- [ ] Logging in again doesn't create a second Access Request.
- [ ] A rejected or disabled Account that logs in sees "Access denied".

**Users and access screen (Admins only)**
- [ ] It has four tabs: Pending, Approved, Rejected and Disabled.
- [ ] The actions are: Approve (choosing Admin or User), Reject, change Role, Disable and Re-enable. An Account can also be approved from the Rejected tab.
- [ ] Any Admin can do these actions, not only the Local Admin.
- [ ] The Local Admin's row is shown but can't be changed. This is enforced in the service, not just hidden in the UI, and a test covers it.
- [ ] A disable or demotion takes effect on that Account's next request.
- [ ] Admins see the number of pending requests in the navigation.

**Audit**
- [ ] The Audit Log records access requests, approvals, rejections, Role changes, disables and re-enables.
