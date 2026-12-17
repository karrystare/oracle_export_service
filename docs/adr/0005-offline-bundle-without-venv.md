# Offline bundle: portable Python plus target-installed packages, no virtual environment

The production server is offline Windows x64. `deploy.bat` builds a zip on an internet-connected machine containing:

- a portable CPython 3.12 from uv (python-build-standalone),
- every locked dependency installed into a plain `site-packages\` folder with `uv pip install --target`,
- the app,
- optionally, Oracle Instant Client.

`run.bat` points the bundled interpreter at that folder with `PYTHONPATH`.

We deliberately don't ship a virtual environment. A venv's `pyvenv.cfg` and launchers record absolute paths to the base interpreter, so a venv built on one machine breaks when unzipped into a different folder on another machine. Even uv's `--relocatable` flag doesn't remove the absolute `home` path. Don't "tidy" this into a venv.
