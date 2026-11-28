<# Zostavi TeleradMonitor.exe (PyInstaller --onefile) a - ak je k dispozicii installer\TeleradMonitor.iss - aj instalator. #>
[CmdletBinding()]
param([string]$WheelDir = "", [string]$PipIndex = "", [switch]$SkipTests, [switch]$NoInstaller)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$needInst = (-not $NoInstaller) -and (Test-Path (Join-Path $root 'installer\TeleradMonitor.iss'))
$a = @('-Fix'); if ($WheelDir) { $a += @('-WheelDir', $WheelDir) }; if ($PipIndex) { $a += @('-PipIndex', $PipIndex) }; if ($needInst) { $a += '-NeedInstaller' }
& (Join-Path $PSScriptRoot 'check-env.ps1') @a
if ($LASTEXITCODE -ne 0) { throw "Kontrola prostredia zlyhala." }
$py = Join-Path $root '.venv\Scripts\python.exe'
if (-not $SkipTests) { & $py -m pytest -q tests; if ($LASTEXITCODE -ne 0) { throw "Testy zlyhali - kompilacia zastavena." } }
& $py -m PyInstaller --noconfirm --clean --onefile --name TeleradMonitor `
    --add-data "teleradmon\static;teleradmon\static" `
    --collect-data tzdata --hidden-import win32timezone --hidden-import keyring.backends.Windows --hidden-import ldap3 --hidden-import cryptography `
    run_teleradmon.py
if ($LASTEXITCODE -ne 0) { throw "PyInstaller zlyhal." }
Write-Host "Hotovo: dist\TeleradMonitor.exe" -ForegroundColor Green
if ($needInst) {
    $iscc = @("${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe", "${env:ProgramFiles}\Inno Setup 6\ISCC.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
    $ver = (& $py -c "import teleradmon;print(teleradmon.__version__)").Trim()
    & $iscc "/DAppVersion=$ver" (Join-Path $root 'installer\TeleradMonitor.iss')
    if ($LASTEXITCODE -ne 0) { throw "Inno Setup zlyhal." }
    Write-Host "Instalator: installer\Output" -ForegroundColor Green
}
