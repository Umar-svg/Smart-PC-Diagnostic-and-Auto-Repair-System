@echo off
rem Copies the CI workflow into .github\workflows (the file bridge cannot write there).
cd /d "%~dp0.."
if not exist ".github\workflows" mkdir ".github\workflows"
copy /Y "packaging\ci.yml" ".github\workflows\ci.yml"
echo Done: .github\workflows\ci.yml
pause
