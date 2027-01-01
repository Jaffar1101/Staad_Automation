@echo off
setlocal
cd /d "%~dp0"
set "ENV=%USERPROFILE%\.staad_reports\venv"
fc /b requirements.txt "%ENV%\requirements.txt" >nul 2>nul
if errorlevel 1 (
  echo Setting up. This happens once and needs the internet.
  where python >nul 2>nul || (echo Python 3.11 or newer is needed: https://www.python.org/downloads/ & pause & exit /b 1)
  if not exist "%ENV%\Scripts\python.exe" python -m venv "%ENV%" || (pause & exit /b 1)
  "%ENV%\Scripts\python.exe" -m pip install -q --disable-pip-version-check -r requirements.txt || (pause & exit /b 1)
  copy /y requirements.txt "%ENV%\requirements.txt" >nul
)
"%ENV%\Scripts\python.exe" -m staad_report %* --open
pause
