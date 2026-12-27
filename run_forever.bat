@echo off
setlocal
cd /d "%~dp0"
title Discord Management - auto restart loop

if not exist ".venv\Scripts\python.exe" (
  echo [run_forever] Virtual environment not found. Run setup.bat first.
  exit /b 1
)

:loop
echo [%date% %time%] Starting Discord Management ...
".venv\Scripts\python.exe" main.py
set "EXITCODE=%ERRORLEVEL%"
echo [%date% %time%] App exited with code %EXITCODE%. Restarting in 10 seconds.
echo [%date% %time%] Press Ctrl+C and answer Y to stop the loop.
timeout /t 10 /nobreak >nul
goto loop
