"""Oracle Export Service."""


def main() -> None:
    """Start the service with uvicorn, using settings from the environment or `.env`."""
    from export_service.adapters.runtime.environment import RuntimePaths, force_temp_dir
    from export_service.config import Settings

    settings = Settings()
    # Point temp at var\tmp before importing anything that might cache the system temp path.
    paths = RuntimePaths.under(settings.var_dir)
    paths.tmp_dir.mkdir(parents=True, exist_ok=True)
    force_temp_dir(paths.tmp_dir)

    import uvicorn

    from export_service.main import create_app

    # log_config=None keeps uvicorn from replacing the app's JSON logging, and its own
    # access log is off because the app already writes one line per request.
    uvicorn.run(
        create_app(settings),
        host=settings.host,
        port=settings.port,
        log_config=None,
        access_log=False,
    )
