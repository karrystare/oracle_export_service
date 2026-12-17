"""The dashboard (screen A, spec §8). The tiles and the running-now table refresh every 2 seconds."""

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from export_service.container import Container
from export_service.domain.accounts import Account
from export_service.web.charts import ceiling_text, peak_chart
from export_service.web.deps import current_account, get_container
from export_service.web.templating import templates

router = APIRouter()


@router.get("/", response_class=HTMLResponse)
def dashboard(request: Request, account: Account = Depends(current_account),
              container: Container = Depends(get_container)) -> HTMLResponse:
    service = container.dashboard
    return templates.TemplateResponse(request, "dashboard.html", {
        "account": account,
        "failing": container.schedules.failing(),
        "live": service.live(),
        "ceiling_text": ceiling_text,
        "chart": peak_chart(service.peaks(), account, container.schedules.zone),
        "http": service.http_panel(account) if account.is_admin else None,
    })


@router.get("/dashboard/live", response_class=HTMLResponse)
def dashboard_live(request: Request, account: Account = Depends(current_account),
                   container: Container = Depends(get_container)) -> HTMLResponse:
    return templates.TemplateResponse(request, "_dashboard_live.html", {
        "account": account, "live": container.dashboard.live(), "ceiling_text": ceiling_text})
