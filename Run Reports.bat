@echo off
setlocal
cd /d "%~dp0"
set "ENV=%LOCALAPPDATA%\StaadReports\venv"
if not exist "%ENV%\ready.txt" (
  echo First run: setting up. This needs the internet once.
  where python >nul 2>nul || (echo Python 3.11 or newer is needed: https://www.python.org/downloads/ & pause & exit /b 1)
  python -m venv "%ENV%" || (pause & exit /b 1)
  "%ENV%\Scripts\python.exe" -m pip install -q --disable-pip-version-check -r requirements.txt || (pause & exit /b 1)
  echo ok> "%ENV%\ready.txt"
)
"%ENV%\Scripts\python.exe" -m staad_report %* --open
pause
