"""The Users screen (Admins only). Access Requests and Role changes arrive with ticket 03."""

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from export_service.domain.accounts import Account
from export_service.web.deps import admin_account
from export_service.web.templating import templates

router = APIRouter()


@router.get("/users", response_class=HTMLResponse)
def users(request: Request, account: Account = Depends(admin_account)) -> HTMLResponse:
    return templates.TemplateResponse(request, "users.html", {"account": account})
