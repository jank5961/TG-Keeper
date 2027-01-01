@echo off
setlocal
cd /d "%~dp0" || exit /b 1
if not exist ".venv\Scripts\pythonw.exe" (
  echo TG Keeper environment missing. See README.md.
  pause
  exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" -E -s "desktop.py" --portable
