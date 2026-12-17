"""The Users and access requests screen (Admins only): one tab per Account status."""

from enum import StrEnum

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from export_service.container import Container
from export_service.domain.accounts import Account, AccountStatus, Role
from export_service.services.access import AccessChangeRefused
from export_service.web.deps import admin_account, get_container
from export_service.web.templating import templates

router = APIRouter()

TABS = [AccountStatus.PENDING, AccountStatus.APPROVED, AccountStatus.REJECTED, AccountStatus.DISABLED]


class AccessAction(StrEnum):
    APPROVE = "approve"
    REJECT = "reject"
    ROLE = "role"
    DISABLE = "disable"
    RE_ENABLE = "re-enable"


@router.get("/users", response_class=HTMLResponse)
def users(
    request: Request,
    tab: str = AccountStatus.PENDING.value,
    account: Account = Depends(admin_account),
    container: Container = Depends(get_container),
) -> HTMLResponse:
    return _render(request, container, account, tab)


@router.post("/users/{account_id}/{action}")
def change_access(
    request: Request,
    account_id: int,
    action: AccessAction,
    role: Role | None = Form(None),
    tab: str = Form(AccountStatus.PENDING.value),
    account: Account = Depends(admin_account),
    container: Container = Depends(get_container),
) -> Response:
    access = container.access
    try:
        if action in (AccessAction.APPROVE, AccessAction.ROLE) and role is None:
            raise AccessChangeRefused("Choose a Role first.")
        if action is AccessAction.APPROVE:
            access.approve(account, account_id, role)
        elif action is AccessAction.REJECT:
            access.reject(account, account_id)
        elif action is AccessAction.ROLE:
            access.change_role(account, account_id, role)
        elif action is AccessAction.DISABLE:
            access.disable(account, account_id)
        else:
            access.re_enable(account, account_id)
    except AccessChangeRefused as refused:
        return _render(request, container, account, tab, error=str(refused), status_code=409)
    return RedirectResponse(f"/users?tab={_tab(tab).value}", status_code=303)


def _tab(tab: str) -> AccountStatus:
    try:
        return AccountStatus(tab)
    except ValueError:
        return AccountStatus.PENDING


def _render(
    request: Request,
    container: Container,
    account: Account,
    tab: str,
    error: str | None = None,
    status_code: int = 200,
) -> HTMLResponse:
    current = _tab(tab)
    return templates.TemplateResponse(
        request,
        "users.html",
        {
            "account": account,
            "tabs": [(status, len(container.access.accounts_with_status(status))) for status in TABS],
            "current": current,
            "rows": container.access.accounts_with_status(current),
            "roles": list(Role),
            "error": error,
        },
        status_code=status_code,
    )
