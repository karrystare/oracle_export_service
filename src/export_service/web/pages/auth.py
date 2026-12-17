"""Login, password change and logout pages."""

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from export_service.container import Container
from export_service.domain.accounts import Account
from export_service.services.auth import PasswordRejected
from export_service.web.deps import get_container, signed_in_account
from export_service.web.templating import templates

router = APIRouter()

INVALID_LOGIN = "Invalid username or password."


@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request, "login.html", {})


@router.post("/login")
def login(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    container: Container = Depends(get_container),
) -> Response:
    client_ip = request.client.host if request.client else None
    account = container.auth.log_in(username, password, client_ip=client_ip)
    if account is None:
        return templates.TemplateResponse(
            request, "login.html", {"error": INVALID_LOGIN, "username": username}, status_code=401
        )
    response = RedirectResponse("/change-password" if account.must_change_password else "/", status_code=303)
    container.sessions.start(response, account.id)
    return response


@router.get("/change-password", response_class=HTMLResponse)
def change_password_page(request: Request, account: Account = Depends(signed_in_account)) -> HTMLResponse:
    return templates.TemplateResponse(request, "change_password.html", {"account": account})


@router.post("/change-password")
def change_password(
    request: Request,
    new_password: str = Form(...),
    confirm_password: str = Form(...),
    account: Account = Depends(signed_in_account),
    container: Container = Depends(get_container),
) -> Response:
    try:
        container.auth.change_password(account.id, new_password, confirm_password)
    except PasswordRejected as rejected:
        return templates.TemplateResponse(
            request, "change_password.html", {"account": account, "error": str(rejected)}, status_code=400
        )
    return RedirectResponse("/", status_code=303)


@router.post("/logout")
def logout(container: Container = Depends(get_container)) -> Response:
    response = RedirectResponse("/login", status_code=303)
    container.sessions.end(response)
    return response
