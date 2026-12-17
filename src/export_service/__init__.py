"""Oracle Export Service."""

import os

# One BLAS thread, set before anything loads numpy. OpenBLAS commits a buffer per thread when numpy
# loads: hundreds of MB on a many-core server, in every Worker. That would count against each
# Worker's Memory Cap and Peak Memory without being part of the export. Nothing here uses BLAS.
# Worker processes inherit these. Set them in the environment to choose otherwise.
for _name in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_name, "1")


def main() -> None:
    """Start the service with uvicorn, using settings from the environment or `.env`."""
    from pydantic import ValidationError

    from export_service.adapters.runtime.environment import RuntimePaths, force_temp_dir
    from export_service.config import Settings

    try:
        settings = Settings()
    except ValidationError as error:
        raise SystemExit(
            "Can't start: settings are missing or invalid. Copy .env.example to .env "
            f"in the app folder and fill it in.\n\n{error}"
        ) from None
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
