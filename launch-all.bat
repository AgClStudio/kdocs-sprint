@echo off
rem ===============================================================
rem  One-Click Launcher  (NapCat + watcher)
rem  The real work is done by tools\launch_all.py -- cmd.exe's
rem  "start" raises a bogus "not enough memory" error on some
rem  machines, so we avoid it entirely.
rem  Needs admin for DLL injection, so this file re-launches itself.
rem  NOTE: keep this file ASCII-only.
rem ===============================================================
net session >nul 2>&1
if not "%errorlevel%"=="0" (
    powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    exit /b 0
)
cd /d "%~dp0"

set "PY="
where python >nul 2>nul && set "PY=python"
if not defined PY if exist "D:\Program Files\Python313\python.exe" set "PY=D:\Program Files\Python313\python.exe"
if not defined PY (
    echo [X] Python not found.
    pause
    exit /b 1
)

"%PY%" "%~dp0tools\launch_all.py"
echo.
pause
