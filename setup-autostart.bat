@echo off
rem ---------------------------------------------------------------
rem  Install autostart (NapCat via scheduled task, watcher via Run key)
rem  Must run as administrator -- this file re-launches itself elevated.
rem  NOTE: keep this file ASCII-only.
rem ---------------------------------------------------------------
net session >nul 2>&1
if not "%errorlevel%"=="0" (
    powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    exit /b 0
)

cd /d "%~dp0"
set "PY="
where python >nul 2>nul && set "PY=python"
if not defined PY (
    if exist "D:\Program Files\Python313\python.exe" set "PY=D:\Program Files\Python313\python.exe"
)
if not defined PY (
    echo Python not found.
    pause
    exit /b 1
)

"%PY%" "%~dp0tools\setup_autostart.py" %*
echo.
pause
