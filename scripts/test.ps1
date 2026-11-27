[CmdletBinding()] param()
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
& (Join-Path $PSScriptRoot 'check-env.ps1') -Fix
if ($LASTEXITCODE -ne 0) { throw "Kontrola prostredia zlyhala." }
Set-Location $root
& (Join-Path $root '.venv\Scripts\python.exe') -m pytest -q tests
