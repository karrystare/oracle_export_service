"""Jinja2 templates and static files bundled with the package (no CDN: the server is offline)."""

from pathlib import Path

from fastapi import Request
from fastapi.templating import Jinja2Templates

WEB_DIR = Path(__file__).resolve().parent
STATIC_DIR = WEB_DIR / "static"


def _navigation(request: Request) -> dict:
    """What every page's navigation needs: Admins see how many Access Requests are waiting."""
    account = getattr(request.state, "account", None)
    if account is None or not account.is_admin:
        return {}
    return {"pending_count": request.app.state.container.access.pending_count()}


templates = Jinja2Templates(directory=WEB_DIR / "templates", context_processors=[_navigation])

STATUS_LABELS = {
    "queued": "Queued",
    "running": "Running",
    "succeeded": "Succeeded",
    "skipped": "Skipped",
    "failed_disk": "Failed: disk full",
    "failed_oom": "Failed: out of memory",
    "failed_killed": "Failed: worker ended unexpectedly",
    "failed_oracle_limit": "Failed: Oracle cut the session",
    "failed_error": "Failed: error",
    "failed_timeout": "Failed: took too long",
    "failed_restart": "Failed: service restarted",
    "failed_shutdown": "Failed: service shut down",
    "cancelled": "Cancelled",
}
STAGE_LABELS = {
    "queued": "Queued",
    "starting": "Starting",
    "fetching": "Fetching",
    "building_excel": "Building Excel",
    "building_json": "Building JSON",
    "ready": "Ready",
}


def _seconds(milliseconds: int | None) -> str:
    if milliseconds is None:
        return "—"
    return f"{milliseconds / 1000:,.1f} s"


def _size(count: int | None) -> str:
    if count is None:
        return "—"
    for unit in ("bytes", "KB", "MB", "GB"):
        if count < 1024 or unit == "GB":
            return f"{count:,} {unit}" if unit == "bytes" else f"{count:,.1f} {unit}"
        count /= 1024
    return str(count)


CLEANING_LABELS = {
    "timezone": "converted to UTC (timezone dropped)",
    "illegal_characters": "had illegal characters removed",
    "long_text": "cut to 32,767 characters",
}

templates.env.globals.update(
    status_labels=STATUS_LABELS, stage_labels=STAGE_LABELS, cleaning_labels=CLEANING_LABELS, seconds=_seconds, size=_size
)
