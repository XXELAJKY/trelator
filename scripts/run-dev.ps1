<# Spusti aplikaciu vo vyvojovom rezime (HTTP, port 8445). -Demo zalozi demo data. #>
[CmdletBinding()]
param([switch]$Demo, [int]$Port = 8445, [string]$DataDir = "")
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
& (Join-Path $PSScriptRoot 'check-env.ps1') -Fix
if ($LASTEXITCODE -ne 0) { throw "Kontrola prostredia zlyhala." }
if (-not $DataDir) { $DataDir = Join-Path $root 'data' }
$env:TELERADMON_DATA = $DataDir
$py = Join-Path $root '.venv\Scripts\python.exe'
Set-Location $root
if ($Demo -and -not (Test-Path (Join-Path $DataDir 'telerad.db'))) { & $py -m teleradmon demo }
Write-Host "Spustam na http://localhost:$Port  (Ctrl+C ukonci)" -ForegroundColor Cyan
& $py -m teleradmon run --port $Port --bind 127.0.0.1
