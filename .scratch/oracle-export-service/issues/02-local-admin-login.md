# 02: Local Admin login

**What to build:** The built-in Local Admin logs in through the web UI. On first login they are forced to change the initial password, then land on a dashboard shell with navigation. Every other page requires login. See spec §6.2 and §6.4.

**Blocked by:** 01 (Walking skeleton)

**Status:** ready-for-agent

**The Local Admin account**
- [ ] On first start, the Local Admin Account is created. The username is `LOCAL_ADMIN_USERNAME` (default `admin`). The password comes from `LOCAL_ADMIN_INITIAL_PASSWORD` and is stored hashed.
- [ ] Later starts never reset the password.

**Login**
- [ ] The login form checks the password locally when the username is the Local Admin's.
- [ ] On the first login, the change-password page is forced. No other page can be reached until the password is changed.

**Sessions**
- [ ] The session is a signed, HTTP-only, SameSite=Lax cookie that holds the Account id.
- [ ] The cookie's Secure flag follows `SESSION_COOKIE_SECURE` (default true). Its lifetime is `SESSION_TTL_MINUTES` (default 480).
- [ ] The Account's status and Role are read again from SQLite on every request.
- [ ] Logout clears the session.

**Access control**
- [ ] When not logged in, page requests redirect to the login page and `/api` requests get 401.
- [ ] Admin-only routes return 403 for the User Role.
- [ ] Every successful and failed login is written to the Audit Log, with the actor and the time.

**UI**
- [ ] The dashboard shell has navigation: Dashboard, Definitions, Jobs, Ramp tests, and Users (Admins only). It shows the Account's name and Role, and a Logout link.
- [ ] The UI uses Jinja2 and HTMX. All static files are bundled with the app; nothing loads from a CDN.
