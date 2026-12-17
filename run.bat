@echo off
rem Start the Oracle Export Service in the foreground.
rem Dev mode (this ticket): runs through uv. Bundled mode is added by the offline-package ticket.
setlocal
cd /d "%~dp0"

rem Keep every temp file inside the app folder (design spec 12.1).
set "APP_TMP=%~dp0var\tmp"
if not exist "%APP_TMP%" mkdir "%APP_TMP%"
set "TEMP=%APP_TMP%"
set "TMP=%APP_TMP%"
set "TMPDIR=%APP_TMP%"

uv run --frozen export-service
exit /b %ERRORLEVEL%
