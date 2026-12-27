@echo off
setlocal
cd /d "%~dp0"

where py >nul 2>nul
if errorlevel 1 (
  echo [setup] Python launcher "py" was not found.
  echo [setup] Install Python 3.12 or newer from https://www.python.org/downloads/
  echo [setup] and tick "Add python.exe to PATH", then run setup.bat again.
  exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
  echo [setup] Creating virtual environment in .venv ...
  py -3.12 -m venv .venv 2>nul
  if errorlevel 1 py -3 -m venv .venv
  if errorlevel 1 (
    echo [setup] Could not create the virtual environment.
    exit /b 1
  )
)

echo [setup] Installing dependencies ...
".venv\Scripts\python.exe" -m pip install --upgrade pip
if errorlevel 1 goto :fail
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto :fail

if not exist ".env" (
  copy /Y ".env.example" ".env" >nul
  echo [setup] Created .env from .env.example.
  echo [setup] Open .env and fill in DISCORD_TOKEN, DISCORD_CLIENT_ID,
  echo [setup] DISCORD_CLIENT_SECRET and a 32+ character DASHBOARD_SECRET_KEY.
)

echo.
echo [setup] Done. Next steps:
echo   1. Edit .env with your Discord credentials.
echo   2. Run run.bat to start the bot and dashboard.
exit /b 0

:fail
echo [setup] Dependency installation failed. Check your internet connection and Python version.
exit /b 1
