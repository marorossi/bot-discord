@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo [run] Virtual environment not found. Run setup.bat first.
  exit /b 1
)

".venv\Scripts\python.exe" main.py
set "EXITCODE=%ERRORLEVEL%"
if not "%EXITCODE%"=="0" (
  echo.
  echo [run] The app exited with code %EXITCODE%.
  echo [run] Check logs\error.log and logs\app.log for details.
)
exit /b %EXITCODE%
