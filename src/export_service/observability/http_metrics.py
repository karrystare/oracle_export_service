"""Count every HTTP request by route, method and status class, for the http_metrics table."""

import time
from collections.abc import Callable

from starlette.types import ASGIApp, Message, Receive, Scope, Send

UNMATCHED = "(unmatched)"
STATIC = "/static"

Record = Callable[[str, str, int, float], None]


class HttpMetricsMiddleware:
    def __init__(self, app: ASGIApp, record: Record) -> None:
        self.app = app
        self.record = record

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        started = time.perf_counter()
        status = 500

        async def capture_status(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, capture_status)
        finally:
            self.record(_route(scope), scope["method"], status, (time.perf_counter() - started) * 1000)


def _route(scope: Scope) -> str:
    """The matched route's path template (the router records it in the scope), so /jobs/7 and /jobs/8 add up."""
    route = scope.get("route")
    if route is not None and getattr(route, "path", None):
        return route.path
    if scope["path"].startswith(STATIC + "/"):
        return STATIC
    return UNMATCHED
