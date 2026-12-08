@echo off
rem ---------------------------------------------------------------
rem  QQ Group Link Watcher  (standalone helper)
rem  Runs beside the main grabber: watches QQ group messages via
rem  OneBot and opens any kdocs link it sees.
rem  NOTE: keep this file ASCII-only.
rem ---------------------------------------------------------------
cd /d "%~dp0"

where pythonw >nul 2>nul
if errorlevel 1 goto nopython

start "" pythonw "%~dp0qq_watcher.py"
exit /b 0

:nopython
echo.
echo   Python not found.
echo   Please install Python 3.10+ and check "Add python.exe to PATH".
echo.
pause
exit /b 1
