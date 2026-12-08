@echo off
rem ---------------------------------------------------------------
rem  Kdocs Sprint Launcher
rem  NOTE: keep this file ASCII-only. Mixing Chinese text with
rem  "chcp" makes cmd.exe mis-parse the rest of the batch file.
rem ---------------------------------------------------------------
cd /d "%~dp0"

where pythonw >nul 2>nul
if errorlevel 1 goto nopython

start "" pythonw "%~dp0app.py"
exit /b 0

:nopython
echo.
echo   Python not found.
echo   Please install Python 3.10+ and check "Add python.exe to PATH".
echo.
pause
exit /b 1
