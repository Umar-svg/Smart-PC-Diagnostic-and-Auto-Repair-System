@echo off
rem Runs a read-only scan and saves the output next to this script.
rem Right-click -> "Run as administrator" to include disk health (SMART).

cd /d "%~dp0.."
set "PYTHONPATH=%CD%\src;%PYTHONPATH%"
set "PY=python"
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"

set "OUT=%~dp0scan_output.txt"
echo Smart PC Diagnostic - read-only scan > "%OUT%"
net session >nul 2>&1
if %ERRORLEVEL%==0 (echo Running as: administrator >> "%OUT%") else (echo Running as: standard user >> "%OUT%")
echo. >> "%OUT%"

"%PY%" -m smart_pc_diag scan >> "%OUT%" 2>&1
echo. >> "%OUT%"
echo Exit code: %ERRORLEVEL% >> "%OUT%"

type "%OUT%"
echo.
echo Output saved to %OUT%
pause
