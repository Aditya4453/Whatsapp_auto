@echo off
setlocal EnableExtensions
title ATW WhatsApp Lab Launcher
cd /d "%~dp0"

echo.
echo ================================================================
echo   ATW WhatsApp Lab - One-Click Local Startup
echo ================================================================
echo.

REM 1. Create .env with random secrets only if missing (never overwrites existing .env)
if exist ".env" goto :env_exists
echo [1/4] No .env found - creating .env with random local secrets...
powershell -NoProfile -Command "$ErrorActionPreference='Stop'; function New-Secret { $b=New-Object byte[] 32; $r=[System.Security.Cryptography.RandomNumberGenerator]::Create(); try { $r.GetBytes($b) } finally { $r.Dispose() }; return (-join ($b | ForEach-Object { $_.ToString('x2') })) }; 'WAHA_API_KEY','WAHA_DASHBOARD_PASSWORD','ATW_N8N_KEY','ATW_N8N_ENCRYPTION_KEY' | ForEach-Object { $_ + '=' + (New-Secret) } | Set-Content -Encoding ascii '.env'"
if errorlevel 1 (
  echo [ERROR] Could not create .env file.
  goto :fail
)
echo       Created .env locally. Values are hidden - keep it private.
goto :check_docker

:env_exists
echo [1/4] Existing .env found - kept unchanged.

:check_docker
REM 2. Check Docker Desktop is running in Linux container mode
echo [2/4] Checking Docker Desktop...
set "DOCKER_OS="
for /f "delims=" %%I in ('docker info --format "{{.OSType}}" 2^>nul') do set "DOCKER_OS=%%I"
if /I "%DOCKER_OS%"=="linux" goto :docker_ok
echo [ERROR] Docker Desktop is not running with Linux containers.
echo         Open Docker Desktop, wait until it is ready, then run start.bat again.
goto :fail

:docker_ok
echo       Docker Linux engine is ready.

REM 3. Start existing WAHA and n8n containers without recreating volumes or pulling images
echo [3/4] Starting WAHA and n8n containers...
docker compose -f compose.yaml -f compose.n8n.yaml -f compose.interactive.yaml up -d --pull never
if errorlevel 1 (
  echo [ERROR] Could not start containers with --pull never.
  echo         If images are missing on a fresh machine, run:
  echo         docker compose -f compose.yaml -f compose.n8n.yaml -f compose.interactive.yaml up -d
  goto :fail
)
docker compose -f compose.yaml -f compose.n8n.yaml -f compose.interactive.yaml ps

REM 4. Detect Python (prefers Python 3.12) and install dashboard deps only if missing
echo.
echo [4/4] Checking Python and dashboard dependencies...
set "PY_CMD="
py -3.12 -c "import sys" >nul 2>&1
if not errorlevel 1 set "PY_CMD=py -3.12"
if defined PY_CMD goto :python_found
python -c "import sys" >nul 2>&1
if not errorlevel 1 set "PY_CMD=python"
if defined PY_CMD goto :python_found
echo [ERROR] Python 3.12 was not found on PATH.
echo         Install Python 3.12 or start only Docker services using README.md.
goto :fail

:python_found
%PY_CMD% -c "import fastapi, uvicorn, httpx, openpyxl, pydantic, multipart" >nul 2>&1
if not errorlevel 1 goto :deps_ok
echo       Installing missing packages from requirements.txt...
%PY_CMD% -m pip install -r requirements.txt
if errorlevel 1 (
  echo [ERROR] Failed to install Python dependencies.
  goto :fail
)
goto :show_links

:deps_ok
echo       Dependencies already installed (%PY_CMD%).

:show_links
REM 5. Print all local links before launching the single-file dashboard server
echo.
echo ================================================================
echo   Local Links (ready while this window stays open)
echo ================================================================
echo   Companion Dashboard : http://127.0.0.1:8765
echo   WAHA Dashboard      : http://localhost:3000/dashboard
echo                         user: lab / password: WAHA_DASHBOARD_PASSWORD in .env
echo   WAHA Swagger Docs   : http://localhost:3000/swagger
echo   n8n Workflow Editor : http://localhost:5678
echo   n8n Health Check    : http://127.0.0.1:5678/healthz
echo   Internal Webhook    : http://n8n:5678/webhook/atw-interactive-menu
echo                         Docker-internal URL for WAHA only, not for browsers
echo ================================================================
echo.
echo Starting companion dashboard - press Ctrl+C to stop dashboard; Docker stays running.
echo.
%PY_CMD% server.py
if errorlevel 1 goto :fail
exit /b 0

:fail
echo.
echo Startup stopped. Fix the message above and run start.bat again.
pause
exit /b 1
