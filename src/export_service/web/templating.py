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
