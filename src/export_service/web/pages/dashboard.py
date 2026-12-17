"""The dashboard (screen A). For now a shell with navigation."""

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from export_service.domain.accounts import Account
from export_service.web.deps import current_account
from export_service.web.templating import templates

router = APIRouter()


@router.get("/", response_class=HTMLResponse)
def dashboard(request: Request, account: Account = Depends(current_account)) -> HTMLResponse:
    return templates.TemplateResponse(request, "dashboard.html", {"account": account})
