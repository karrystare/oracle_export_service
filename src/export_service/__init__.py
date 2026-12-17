"""Oracle Export Service."""

import os

# One BLAS thread, set before anything loads numpy. OpenBLAS commits a buffer per thread when numpy
# loads: hundreds of MB on a many-core server, in every Worker. That would count against each
# Worker's Memory Cap and Peak Memory without being part of the export. Nothing here uses BLAS.
# Worker processes inherit these. Set them in the environment to choose otherwise.
for _name in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_name, "1")


def main() -> None:
    """The `export-service` command: start the service, or run a console command (see export_service.cli)."""
    from export_service.cli import main as run

    run()
