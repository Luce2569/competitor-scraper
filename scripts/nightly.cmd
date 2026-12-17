@echo off
rem Nightly scrape of every enabled retailer into the pilot database.
rem Scheduled with Windows Task Scheduler (see README, "Nightly runs").
rem Output goes to logs\run-YYYY-MM-DD.log.

cd /d "%~dp0.."
if not exist logs mkdir logs
for /f %%d in ('powershell -NoProfile -Command "Get-Date -Format yyyy-MM-dd"') do set TODAY=%%d
echo ==== %DATE% %TIME% ==== >> "logs\run-%TODAY%.log"
".venv\Scripts\ce.exe" --db sqlite:///pilot.db run >> "logs\run-%TODAY%.log" 2>&1
echo exit code %ERRORLEVEL% >> "logs\run-%TODAY%.log"
rem Then email each person their digest (or save previews to digests\ until SMTP is set up).
".venv\Scripts\ce.exe" --db sqlite:///pilot.db digest >> "logs\run-%TODAY%.log" 2>&1
