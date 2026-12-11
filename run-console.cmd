@echo off
setlocal
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
if not exist ".venv\Scripts\python.exe" (
  echo [!] .venv not found. See README.md
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m app.main %*
pause