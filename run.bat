@echo off
rem Start the Oracle Export Service in the foreground; returns the service's exit code.
rem Arguments go to the service: run.bat reset-admin-password gives the Local Admin a one-time password.
rem In the offline package (python\ next to this file) it runs the bundled Python with the bundled
rem packages (design spec 12.1, ADR 0005). In a source checkout it runs through uv.
setlocal
cd /d "%~dp0"

rem Keep every temp file inside the app folder (design spec 12.1).
set "APP_TMP=%~dp0var\tmp"
if not exist "%APP_TMP%" mkdir "%APP_TMP%"
set "TEMP=%APP_TMP%"
set "TMP=%APP_TMP%"
set "TMPDIR=%APP_TMP%"

if exist "%~dp0python\python.exe" (
    rem Only the bundled folders: no user site-packages, no PYTHONHOME from elsewhere.
    set "PYTHONHOME="
    set "PYTHONNOUSERSITE=1"
    set "PYTHONPATH=%~dp0site-packages;%~dp0app"
    "%~dp0python\python.exe" -m export_service %*
) else (
    uv run --frozen export-service %*
)
exit /b %ERRORLEVEL%
