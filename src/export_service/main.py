"""App factory: builds the FastAPI app from settings."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from pydantic import ByteSize

from export_service.adapters.runtime.environment import prepare_runtime
from export_service.config import Settings
from export_service.container import Container, build_container
from export_service.observability.access_log import AccessLogMiddleware
from export_service.observability.http_metrics import HttpMetricsMiddleware
from export_service.observability.logging_setup import configure_logging
from export_service.observability.request_context import RequestIdMiddleware
from export_service.web import health
from export_service.web.api import me
from export_service.web.errors import UnhandledErrorMiddleware, install_access_handlers, install_error_handlers
from export_service.web.pages import auth, dashboard, definitions, jobs, ramp, schedules, users
from export_service.web.templating import STATIC_DIR

logger = logging.getLogger("export_service")


def create_app(settings: Settings, container: Container | None = None) -> FastAPI:
    """Build the app. Tests may pass a container wired with fakes."""
    container = container or build_container(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        prepare_runtime(container.paths)
        logging_handle = configure_logging(
            container.paths.logs_dir,
            level=settings.log_level,
            max_bytes=settings.log_file_max_bytes,
            backups=settings.log_file_backups,
        )
        try:
            schema_version = container.database.initialise()
            container.auth.ensure_local_admin()
            container.jobs.recover_after_restart()
            container.ramps.recover_after_restart()
            container.latest_outputs.recover_after_restart()
            container.schedules.recover_after_restart()
            if settings.memory_ballast:
                container.memory_ballast = _hold_memory_ballast(settings.memory_ballast)
            container.jobs.start()
            container.schedule_poller.start()
            container.housekeeping_poller.start()
            logger.info(
                "service started",
                extra={"var_dir": str(container.paths.var_dir), "schema_version": schema_version},
            )
            if not (settings.ssl_certfile or settings.trust_proxy_headers):
                logger.warning(
                    "NO HTTPS: neither SSL_CERTFILE/SSL_KEYFILE nor TRUST_PROXY_HEADERS is set, so passwords "
                    "typed at login cross the network in clear text. Serve HTTPS directly (SSL_CERTFILE and "
                    "SSL_KEYFILE) or put a TLS proxy such as IIS in front (TRUST_PROXY_HEADERS=true)."
                )
            if settings.auth_backend == "fake":
                logger.warning(
                    "DEMO MODE: AUTH_BACKEND=fake, so LDAP is not checked. Anyone can ask for access "
                    "with the demo password; an Admin still has to approve them."
                )
            yield
            logger.info("service stopping")
            container.schedule_poller.stop()
            container.jobs.stop()
            container.housekeeping_poller.stop()
            container.http_metrics.flush()  # what the last few seconds counted
        finally:
            container.memory_ballast = None
            logging_handle.close()

    app = FastAPI(title="Oracle Export Service", lifespan=lifespan)
    app.state.container = container
    # Starlette runs the last-added middleware outermost. From the inside out: unexpected errors become
    # a 500 response, which the metrics and the access log then see; the request ID is set before all of them.
    app.add_middleware(UnhandledErrorMiddleware)
    app.add_middleware(HttpMetricsMiddleware, record=container.http_metrics.record)
    app.add_middleware(AccessLogMiddleware)
    app.add_middleware(RequestIdMiddleware)
    install_access_handlers(app)
    install_error_handlers(app)
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(dashboard.router)
    app.include_router(users.router)
    app.include_router(definitions.router)
    app.include_router(jobs.router)
    app.include_router(ramp.router)
    app.include_router(schedules.router)
    app.include_router(me.router)
    return app


def _hold_memory_ballast(size: ByteSize) -> bytearray:
    """Take `size` of RAM and keep it, so Exports run on a server that looks that much busier.

    Windows hands over zeroed pages for it straight away, so it shows in Task Manager at once.
    """
    try:
        ballast = bytearray(size)
    except MemoryError:
        logger.error(f"Can't hold MEMORY_BALLAST={size.human_readable()}: the server can't give that much "
                     "memory. Lower MEMORY_BALLAST, or set it to 0 to turn it off.")
        raise
    logger.warning(f"MEMORY_BALLAST: holding {size.human_readable()} of RAM on purpose, so Exports run on a "
                   "server that looks this much busier. Set MEMORY_BALLAST=0 to turn it off.")
    return ballast
