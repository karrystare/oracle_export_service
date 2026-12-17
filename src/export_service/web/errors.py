"""Turn access failures and other errors into the right response for pages and for the API."""

import logging

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse, Response
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from export_service.observability.request_context import request_id_var

from export_service.web.deps import AdminRequired, LoginRequired, PasswordChangeRequired
from export_service.web.templating import templates

logger = logging.getLogger("export_service.errors")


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


# Errors in general: one shape everywhere, carrying the request ID (spec §11) --------------------------

TITLES = {400: "Bad request", 403: "Not allowed", 404: "Not found", 405: "Not allowed", 409: "Can't do that now",
          413: "Too large", 422: "Check the form", 500: "Something went wrong", 503: "Service unavailable"}
UNEXPECTED = "Something went wrong on the server."


def error_response(request: Request, status: int, message: str) -> Response:
    """JSON for /api, an error page for everything else; both say which request it was."""
    request_id = request_id_var.get()
    if _is_api(request):
        return JSONResponse({"detail": message, "request_id": request_id}, status_code=status)
    title = TITLES.get(status, "Something went wrong" if status >= 500 else "Can't do that")
    return templates.TemplateResponse(request, "error.html",
                                      {"title": title, "message": message, "request_id": request_id},
                                      status_code=status)


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException) -> Response:
        message = exc.detail if isinstance(exc.detail, str) else "The request couldn't be handled."
        if message in ("Not Found", "Method Not Allowed"):
            message = {"Not Found": "There's nothing at this address.",
                       "Method Not Allowed": "This address doesn't take that kind of request."}[message]
        response = error_response(request, exc.status_code, message)
        for name, value in (exc.headers or {}).items():
            response.headers[name] = value
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, exc: RequestValidationError) -> Response:
        if _is_api(request):
            return JSONResponse({"detail": jsonable_encoder(exc.errors()), "request_id": request_id_var.get()},
                                status_code=422)
        return error_response(request, 422, "Part of the request is missing or not valid. Go back and try again.")


class UnhandledErrorMiddleware:
    """Turns an unexpected error into an error response, logged with its stack trace.

    It sits inside the request-ID, access-log and metrics middleware, so they all see the 500 and the
    response still carries the request ID.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = False

        async def watch(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, receive, watch)
        except Exception:
            logger.exception("unhandled error", extra={"method": scope["method"], "path": scope["path"],
                                                       "request_id": request_id_var.get()})
            if started:  # too late for an error response; the client sees a cut-off one
                raise
            response = error_response(Request(scope), 500, UNEXPECTED)
            await response(scope, receive, send)
