<# Zastavi a odstrani sluzbu TeleradMonitor. Data (databaza, zalohy, certifikat) ZOSTAVAJU. -Firewall zmaze aj pravidlo brany firewall. #>
[CmdletBinding()]
param([string]$Exe = "", [switch]$Firewall)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
if ($env:OS -ne 'Windows_NT') { Write-Host "[CHYBA] Skript je urceny pre Windows" -ForegroundColor Red; exit 1 }
$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $admin) {
    $argl = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$PSCommandPath`"")
    if ($Exe) { $argl += @('-Exe', "`"$Exe`"") }; if ($Firewall) { $argl += '-Firewall' }
    $p = Start-Process powershell -ArgumentList $argl -Verb RunAs -Wait -PassThru; exit $p.ExitCode
}
if (-not $Exe) {
    $Exe = @((Join-Path $PSScriptRoot '..\TeleradMonitor.exe'), (Join-Path $PSScriptRoot '..\dist\TeleradMonitor.exe'), (Join-Path $PSScriptRoot 'TeleradMonitor.exe')) |
        Where-Object { Test-Path $_ } | Select-Object -First 1
}
if (-not $Exe -or -not (Test-Path $Exe)) { Write-Host "[CHYBA] TeleradMonitor.exe nenajdeny (-Exe)" -ForegroundColor Red; exit 1 }
& $Exe service remove
if ($LASTEXITCODE -ne 0) { Write-Host "[CHYBA] Odstranenie zlyhalo" -ForegroundColor Red; exit 1 }
if ($Firewall) { Get-NetFirewallRule -DisplayName 'TeleradMonitor *' -ErrorAction SilentlyContinue | Remove-NetFirewallRule }
Write-Host "[ OK ] Sluzba odstranena. Data zostali v %ProgramData%\TeleradMonitor." -ForegroundColor Green
exit 0
