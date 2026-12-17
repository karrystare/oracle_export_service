"""App factory: builds the FastAPI app from settings."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from export_service.adapters.runtime.environment import prepare_runtime
from export_service.config import Settings
from export_service.container import Container, build_container
from export_service.observability.access_log import AccessLogMiddleware
from export_service.observability.logging_setup import configure_logging
from export_service.observability.request_context import RequestIdMiddleware
from export_service.web import health
from export_service.web.api import me
from export_service.web.errors import install_access_handlers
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
            container.jobs.start()
            container.schedule_poller.start()
            logger.info(
                "service started",
                extra={"var_dir": str(container.paths.var_dir), "schema_version": schema_version},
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
        finally:
            logging_handle.close()

    app = FastAPI(title="Oracle Export Service", lifespan=lifespan)
    app.state.container = container
    # Starlette runs the last-added middleware outermost: the request ID is set
    # before the access log line is written.
    app.add_middleware(AccessLogMiddleware)
    app.add_middleware(RequestIdMiddleware)
    install_access_handlers(app)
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
