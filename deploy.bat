@echo off
rem Build the offline package on an internet-connected Windows x64 machine (design spec 12.1, ADR 0005).
rem Result: dist\oracle_export_service-<version>.zip. If the locked install or any test fails, it stops
rem and builds no zip. Set INSTANT_CLIENT_DIR first to bundle Oracle Instant Client.
setlocal
cd /d "%~dp0"

echo [1/3] Installing the locked dependencies...
uv sync --frozen || goto :failed

echo [2/3] Running the tests...
uv run --frozen pytest -q -n auto || goto :failed

echo [3/3] Building the package...
uv run --frozen python scripts\build_package.py || goto :failed
exit /b 0

:failed
echo.
echo Build stopped: nothing was packaged.
exit /b 1
