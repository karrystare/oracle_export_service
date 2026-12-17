# 14: Request metrics and error handling

**What to build:**
- Operators get per-route request metrics stored in SQLite.
- Errors come back in a consistent shape that carries a request ID.
- The service refuses bad configuration up front.

See spec §10, §11 and §12.

**Blocked by:** 01 (Walking skeleton)

**Status:** ready-for-agent

**Request metrics**
- [ ] Middleware writes per-minute totals to `http_metrics`, for each route, method and status class: count, `total_ms` and `max_ms`.
- [ ] A daily cleanup deletes `job_events` and `http_metrics` rows older than `METRICS_RETENTION_DAYS` (30). `jobs`, `ramp_tests` and `audit_log` are kept.

**Error handling**
- [ ] `/api` errors return a JSON error body, and HTML pages show an error page. Both include the request ID.
- [ ] Unexpected errors are logged with their stack trace.

**Startup checks and HTTPS**
- [ ] Settings are validated at startup. If any required setting is missing, the service refuses to start and its message names each missing setting.
- [ ] If neither `SSL_CERTFILE`/`SSL_KEYFILE` nor `TRUST_PROXY_HEADERS` is configured, the service logs a loud warning at startup.
- [ ] Proxy headers are honoured only when `TRUST_PROXY_HEADERS=true`.
- [ ] uvicorn serves HTTPS directly when a certificate and key are set.
