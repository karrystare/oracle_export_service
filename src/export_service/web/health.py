from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from export_service.container import Container
from export_service.web.deps import get_container
from export_service.web.session import COOKIE_NAME

router = APIRouter(prefix="/health", tags=["health"])


@router.get("/live")
def live() -> dict[str, str]:
    """Answers as long as the process is up. Checks no dependencies."""
    return {"status": "ok"}


@router.get("/ready")
async def ready(request: Request, container: Container = Depends(get_container)) -> JSONResponse:
    """SQLite, each Oracle connection and LDAP, with a status and time for each. No login needed,
    so monitors can call it; why a check failed is shown only to Admins (it names servers), and logged."""
    report = await run_in_threadpool(container.readiness.report)
    show_detail = _viewer_is_admin(request, container)
    return JSONResponse(
        {
            "status": "ok" if report.ok else "failing",
            "checked_at": report.checked_at.isoformat(),
            "checks": [
                {"name": check.name, "status": "ok" if check.ok else "failed", "ms": check.ms}
                | ({"detail": check.detail} if show_detail and check.detail else {})
                for check in report.checks
            ],
        },
        status_code=200 if report.ok else 503,
    )


def _viewer_is_admin(request: Request, container: Container) -> bool:
    account_id = container.sessions.account_id(request.cookies.get(COOKIE_NAME))
    account = container.auth.account_for_session(account_id) if account_id is not None else None
    return bool(account and account.is_admin and not account.must_change_password)
