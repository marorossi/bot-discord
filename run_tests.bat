@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo [tests] Virtual environment not found. Run setup.bat first.
  exit /b 1
)

if not exist ".venv\Scripts\pytest.exe" (
  echo [tests] pytest is not installed. Installing development requirements ...
  ".venv\Scripts\python.exe" -m pip install -r requirements-dev.txt
  if errorlevel 1 exit /b 1
)

".venv\Scripts\python.exe" -m pytest -q %*
exit /b %ERRORLEVEL%
