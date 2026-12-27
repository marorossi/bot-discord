@echo off
setlocal
cd /d "%~dp0.."

if not exist ".venv\Scripts\python.exe" (
  echo [backup] Virtual environment not found. Run setup.bat first.
  exit /b 1
)

".venv\Scripts\python.exe" scripts\backup_db.py
exit /b %ERRORLEVEL%
