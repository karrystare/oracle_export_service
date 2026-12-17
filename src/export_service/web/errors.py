"""Turn access failures into the right response for pages and for the API."""

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response

from export_service.web.deps import AdminRequired, LoginRequired, PasswordChangeRequired
from export_service.web.templating import templates


def _is_api(request: Request) -> bool:
    return request.url.path.startswith("/api/")


def install_access_handlers(app: FastAPI) -> None:
    @app.exception_handler(LoginRequired)
    async def login_required(request: Request, exc: LoginRequired) -> Response:
        if _is_api(request):
            return JSONResponse({"detail": "login required"}, status_code=401)
        return RedirectResponse("/login", status_code=303)

    @app.exception_handler(PasswordChangeRequired)
    async def password_change_required(request: Request, exc: PasswordChangeRequired) -> Response:
        if _is_api(request):
            return JSONResponse({"detail": "password change required"}, status_code=403)
        return RedirectResponse("/change-password", status_code=303)

    @app.exception_handler(AdminRequired)
    async def admin_required(request: Request, exc: AdminRequired) -> Response:
        if _is_api(request):
            return JSONResponse({"detail": "admin role required"}, status_code=403)
        return templates.TemplateResponse(request, "forbidden.html", {"account": exc.account}, status_code=403)
