@echo off
rem Double-click to build dist\SmartPCDiag.exe and dist\SmartPCDiagGUI.exe (needs Python 3.11+).
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0build_exe.ps1" %*
pause
