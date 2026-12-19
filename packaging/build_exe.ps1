<#
.SYNOPSIS
    Builds dist\SmartPCDiag.exe (command line) and dist\SmartPCDiagGUI.exe (window) with PyInstaller.

.DESCRIPTION
    1. Creates a clean virtual environment (.venv-build) so the exe contains
       only the project's own dependencies.
    2. Installs the project with its [build] extra (PyInstaller).
    3. Records the exact package versions in packaging\requirements-lock.txt.
    4. Builds both programs, checks that the console one starts, and writes SHA-256 hashes.

    Run from anywhere:  powershell -ExecutionPolicy Bypass -File packaging\build_exe.ps1
    Or double-click:    packaging\build_exe.bat
#>
param(
    [string]$Python = "python"
)
$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent
Set-Location $root

Write-Host "== Smart PC Diagnostic: building the Windows executable =="
& $Python -c "import sys; assert sys.version_info >= (3, 11), 'Python 3.11 or newer is required'"
if ($LASTEXITCODE -ne 0) { throw "Python 3.11 or newer is required." }

if (-not (Test-Path ".venv-build\Scripts\python.exe")) {
    Write-Host "Creating build environment .venv-build ..."
    & $Python -m venv .venv-build
}
$venvPython = Join-Path $root ".venv-build\Scripts\python.exe"

& $venvPython -m pip install --quiet --upgrade pip
& $venvPython -m pip install --quiet ".[build]"
if ($LASTEXITCODE -ne 0) { throw "Installing the project failed." }

& $venvPython -m pip freeze | Where-Object { $_ -notmatch "^smart-pc-diag" } |
    Set-Content -Encoding UTF8 "packaging\requirements-lock.txt"
Write-Host "Pinned dependency versions written to packaging\requirements-lock.txt"

& $venvPython -m PyInstaller --noconfirm --clean --distpath dist --workpath build\pyinstaller `
    packaging\smart_pc_diag.spec
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed." }

$exe = Join-Path $root "dist\SmartPCDiag.exe"
& $exe --version
if ($LASTEXITCODE -ne 0) { throw "The built exe did not start." }

Write-Host ""
foreach ($name in @("SmartPCDiag.exe", "SmartPCDiagGUI.exe")) {
    $path = Join-Path $root "dist\$name"
    if (-not (Test-Path $path)) { throw "$name was not built." }
    $hash = (Get-FileHash $path -Algorithm SHA256).Hash
    Set-Content -Encoding ASCII "$path.sha256" "$hash  $name"
    $size = [math]::Round((Get-Item $path).Length / 1MB, 1)
    Write-Host "Built $path ($size MB)  SHA-256 $hash"
}
Write-Host "Try it:  dist\SmartPCDiag.exe scan     or double-click dist\SmartPCDiagGUI.exe"
