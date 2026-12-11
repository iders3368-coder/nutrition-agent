@echo off
rem  One-click start: opens a console window that keeps running.
rem  Press Ctrl+C in that window to stop API + testbench (+ redis if present).
setlocal
cd /d "%~dp0"

if not exist "%~dp0.venv\Scripts\python.exe" (
  echo [!] .venv\Scripts\python.exe not found. Restore the virtualenv first.
  pause
  exit /b 1
)

start "Nutrition Agent" "%~dp0.venv\Scripts\python.exe" -u "%~dp0scripts\serve.py"
exit /b 0
