<#
 Kontrola a (volitelne) automaticke doplnenie prostredia pre vyvoj / kompilaciu.
   -Fix        chybajuce sucasti sa pokusi doinstalovat (winget / pip)
   -WheelDir   priecinok s lokalnymi wheel balikmi (server bez internetu): pip --no-index --find-links
   -PipIndex   interne PyPI zrkadlo
 Navratovy kod 0 = vsetko v poriadku, 1 = nieco chyba.
#>
[CmdletBinding()]
param([switch]$Fix, [string]$WheelDir = "", [string]$PipIndex = "", [switch]$NeedInstaller)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$missing = @()
function Ok($m)   { Write-Host "[ OK ] $m" -ForegroundColor Green }
function Bad($m)  { Write-Host "[CHYBA] $m" -ForegroundColor Red; $script:missing += $m }
function Info($m) { Write-Host "[ .. ] $m" -ForegroundColor Cyan }

function Find-Python {
    foreach ($c in @('py -3.13', 'python')) {
        try {
            $exe, $arg = $c -split ' ', 2
            $out = if ($arg) { & $exe $arg -c "import sys,struct;print(sys.version_info[0],sys.version_info[1],struct.calcsize('P')*8)" 2>$null }
                   else      { & $exe -c "import sys,struct;print(sys.version_info[0],sys.version_info[1],struct.calcsize('P')*8)" 2>$null }
            if ($LASTEXITCODE -eq 0 -and $out) {
                $v = "$out".Trim() -split ' '
                if ([int]$v[0] -eq 3 -and [int]$v[1] -ge 13 -and [int]$v[2] -eq 64) { return $c }
            }
        } catch { }
    }
    return $null
}

# 1) Windows + opravnenia
if ($env:OS -ne 'Windows_NT') { Bad "Skript je urceny pre Windows" } else { Ok "Windows" }
$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if ($Fix -and -not $admin) { Info "Instalacia sucasti cez winget moze vyzadovat spustenie ako Administrator" }

# 2) Python 3.13 x64
$py = Find-Python
if (-not $py -and $Fix) {
    if (Get-Command winget -ErrorAction SilentlyContinue) {
        Info "Instalujem Python 3.13 (winget)..."
        winget install --id Python.Python.3.13 -e --silent --accept-package-agreements --accept-source-agreements
        $env:Path = [Environment]::GetEnvironmentVariable('Path','Machine') + ';' + [Environment]::GetEnvironmentVariable('Path','User')
        $py = Find-Python
    } else { Info "winget nie je dostupny - nainstalujte Python 3.13 x64 rucne z python.org alebo z lokalneho instalatora" }
}
if ($py) { Ok "Python 3.13+ x64 ($py)" } else { Bad "Python 3.13 x64 nenajdeny" }

# 3) virtualne prostredie + baliky
$venv = Join-Path $root '.venv'
$vpy  = Join-Path $venv 'Scripts\python.exe'
if ($py -and -not (Test-Path $vpy) -and $Fix) {
    Info "Vytvaram virtualne prostredie .venv..."
    $exe, $arg = $py -split ' ', 2
    if ($arg) { & $exe $arg -m venv $venv } else { & $exe -m venv $venv }
}
if (Test-Path $vpy) {
    Ok ".venv existuje"
    $need = @{ 'PyInstaller' = 'pyinstaller'; 'win32service' = 'pywin32'; 'keyring' = 'keyring'; 'pytest' = 'pytest'; 'tzdata' = 'tzdata'; 'ldap3' = 'ldap3'; 'cryptography' = 'cryptography' }
    $absent = @()
    foreach ($k in $need.Keys) {
        & $vpy -c "import importlib.util,sys;sys.exit(0 if importlib.util.find_spec('$k') else 1)" 2>$null
        if ($LASTEXITCODE -eq 0) { Ok "modul $k" } else { $absent += $need[$k] }
    }
    if ($absent.Count -gt 0) {
        if ($Fix) {
            Info "Doinstalovavam: $($absent -join ', ')"
            $pipArgs = @('-m','pip','install','--disable-pip-version-check') + $absent
            if ($WheelDir) { $pipArgs += @('--no-index','--find-links',$WheelDir) }
            elseif ($PipIndex) { $pipArgs += @('--index-url',$PipIndex) }
            & $vpy @pipArgs
            if ($LASTEXITCODE -ne 0) { Bad "pip install zlyhal (server bez internetu? pouzite -WheelDir alebo -PipIndex)" }
        } else { Bad "chybaju Python baliky: $($absent -join ', ')  (spustite s -Fix)" }
    }
} elseif ($py) { Bad ".venv neexistuje (spustite s -Fix)" }

# 4) Inno Setup 6 (len pre tvorbu instalatora)
if ($NeedInstaller) {
    $iscc = @("${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe", "${env:ProgramFiles}\Inno Setup 6\ISCC.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
    if (-not $iscc -and $Fix -and (Get-Command winget -ErrorAction SilentlyContinue)) {
        Info "Instalujem Inno Setup 6 (winget)..."
        winget install --id JRSoftware.InnoSetup -e --silent --accept-package-agreements --accept-source-agreements
        $iscc = @("${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe", "${env:ProgramFiles}\Inno Setup 6\ISCC.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
    }
    if ($iscc) { Ok "Inno Setup 6 ($iscc)" } else { Bad "Inno Setup 6 nenajdeny (potrebny len na tvorbu instalatora)" }
}

if ($missing.Count -gt 0) { Write-Host "`nChyba: $($missing.Count) veci." -ForegroundColor Yellow; exit 1 }
Write-Host "`nProstredie je v poriadku." -ForegroundColor Green; exit 0
