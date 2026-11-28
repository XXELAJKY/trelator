<#
 Nainstaluje a spusti Windows sluzbu TeleradMonitor (s kontrolou prostredia).
   -Exe         cesta k TeleradMonitor.exe (predvolene vedla skriptov, v ..\ alebo ..\dist\)
   -DataDir     datovy priecinok (predvolene %ProgramData%\TeleradMonitor)
   -Port        port (predvolene 8445)       -Bind  adresa (predvolene 0.0.0.0)
   -ServerName  DNS meno servera pre TLS certifikat a povolene hlavicky Host (predvolene meno tohto pocitaca)
   -NoCert      nevytvarat samopodpisany TLS certifikat
   -Firewall    pridat pravidlo brany firewall pre prichodzie spojenia na port
   -NoStart     sluzbu nespustat
   -Reinstall   existujucu sluzbu najprv odstrani (data zostavaju)
   -AdminUser   ak este nie je ziadny pouzivatel, vytvori admina; heslo z premennej TELERADMON_ADMIN_PASSWORD
   -User/-Password  ucet sluzby (predvolene LocalSystem)
 Skript sa sam vyziada opravnenia spravcu. Navratovy kod 0 = OK.
#>
[CmdletBinding()]
param([string]$Exe = "", [string]$DataDir = "", [int]$Port = 8445, [string]$Bind = "0.0.0.0", [string]$ServerName = "",
      [switch]$NoCert, [switch]$Firewall, [switch]$NoStart, [switch]$Reinstall, [string]$AdminUser = "", [string]$User = "", [string]$Password = "")
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$script:elevated = $false
$scheme = 'http'
function Ok($m)   { Write-Host "[ OK ] $m" -ForegroundColor Green }
function Info($m) { Write-Host "[ .. ] $m" -ForegroundColor Cyan }
function Fail($m) { Write-Host "[CHYBA] $m" -ForegroundColor Red; if ($script:elevated) { Start-Sleep 5 }; exit 1 }

# 1) Windows + opravnenia (samo-povysenie)
if ($env:OS -ne 'Windows_NT') { Fail "Skript je urceny pre Windows" }
$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $admin) {
    Info "Vyzadujem opravnenia spravcu..."
    $argl = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$PSCommandPath`"")
    foreach ($k in $PSBoundParameters.Keys) {
        $v = $PSBoundParameters[$k]
        if ($v -is [switch]) { if ($v.IsPresent) { $argl += "-$k" } } else { $argl += @("-$k", "`"$v`"") }
    }
    $p = Start-Process powershell -ArgumentList $argl -Verb RunAs -Wait -PassThru
    exit $p.ExitCode
}
$script:elevated = $true
try { New-Item -ItemType Directory -Force -Path (Join-Path $env:ProgramData 'TeleradMonitor') | Out-Null; Start-Transcript -Path (Join-Path $env:ProgramData 'TeleradMonitor\service-install.log') -Force | Out-Null } catch { }

# 2) exe
if (-not $Exe) {
    $Exe = @((Join-Path $PSScriptRoot '..\TeleradMonitor.exe'), (Join-Path $PSScriptRoot '..\dist\TeleradMonitor.exe'), (Join-Path $PSScriptRoot 'TeleradMonitor.exe')) |
        Where-Object { Test-Path $_ } | Select-Object -First 1
}
if (-not $Exe -or -not (Test-Path $Exe)) { Fail "TeleradMonitor.exe nenajdeny (pouzite -Exe cesta alebo spustite build.cmd)" }
$Exe = (Resolve-Path $Exe).Path
Ok "exe: $Exe"
Unblock-File -LiteralPath $Exe -ErrorAction SilentlyContinue

# 3) datovy priecinok + zapis
if (-not $DataDir) { $DataDir = Join-Path $env:ProgramData 'TeleradMonitor' }
$DataDir = [IO.Path]::GetFullPath($DataDir)
try {
    New-Item -ItemType Directory -Force -Path $DataDir | Out-Null
    $t = Join-Path $DataDir '.write-test'; Set-Content -Path $t -Value 'x'; Remove-Item $t
} catch { Fail "Do datoveho priecinka sa neda zapisovat: $DataDir ($($_.Exception.Message))" }
Ok "datovy priecinok: $DataDir"
$env:TELERADMON_DATA = $DataDir

# 4) existujuca sluzba
$st = (& $Exe service status 2>&1 | Out-String).Trim()
if ($st -ne 'NOT_INSTALLED') {
    if (-not $Reinstall) { Fail "Sluzba uz existuje (stav $st). Pouzite -Reinstall alebo service-uninstall.cmd" }
    Info "Odstranujem existujucu sluzbu..."
    & $Exe service remove; if ($LASTEXITCODE -ne 0) { Fail "Odstranenie sluzby zlyhalo" }
}

# 5) port (kontrola, ci ho nepouziva ina aplikacia)
$busy = Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue | Select-Object -First 1
if ($busy) {
    $pn = try { (Get-Process -Id $busy.OwningProcess -ErrorAction Stop).ProcessName } catch { "PID $($busy.OwningProcess)" }
    Fail "Port $Port uz pouziva proces '$pn'. Zvolte iny port (-Port) alebo ho uvolnite."
}
Ok "port $Port je volny"

# 6) config.json (zachova existujuce hodnoty)
$cfgPath = Join-Path $DataDir 'config.json'
$cfg = [ordered]@{}
if (Test-Path $cfgPath) { (Get-Content $cfgPath -Raw -Encoding UTF8 | ConvertFrom-Json).PSObject.Properties | ForEach-Object { $cfg[$_.Name] = $_.Value } }
if (-not $ServerName) { $ServerName = if ($env:USERDNSDOMAIN) { "$($env:COMPUTERNAME).$($env:USERDNSDOMAIN)".ToLower() } else { $env:COMPUTERNAME.ToLower() } }
if (-not $cfg.Contains('port'))        { $cfg['port'] = $Port }
if (-not $cfg.Contains('bind'))        { $cfg['bind'] = $Bind }
if (-not $cfg.Contains('server_name')) { $cfg['server_name'] = $ServerName }
if ($PSBoundParameters.ContainsKey('Port')) { $cfg['port'] = $Port }
$json = $cfg | ConvertTo-Json
[IO.File]::WriteAllText($cfgPath, $json, (New-Object Text.UTF8Encoding($false)))
Ok "config.json: port $($cfg['port']), server $($cfg['server_name'])"

# 7) TLS
$hasCert = ($cfg.Contains('tls_cert') -and $cfg['tls_cert']) -or (Test-Path (Join-Path $DataDir 'tls\cert.pem'))
if ($hasCert) { Ok "TLS certifikat uz je nastaveny" }
elseif ($NoCert) { Info "TLS nie je nastavene (-NoCert): aplikacia pobezi cez nesifrovane HTTP" }
else {
    Info "Vytvaram samopodpisany TLS certifikat..."
    $names = @($cfg['server_name'], $env:COMPUTERNAME.ToLower(), 'localhost', '127.0.0.1') | Select-Object -Unique
    $a = @('make-cert'); foreach ($n in $names) { $a += @('--name', $n) }
    & $Exe @a; if ($LASTEXITCODE -ne 0) { Fail "Vytvorenie certifikatu zlyhalo" }
}

# 8) prvy administrator
if ($AdminUser -and -not (Test-Path (Join-Path $DataDir 'telerad.db'))) {
    if (-not $env:TELERADMON_ADMIN_PASSWORD) { Fail "Heslo admina zadajte v premennej TELERADMON_ADMIN_PASSWORD" }
    & $Exe create-admin --admin-user $AdminUser; if ($LASTEXITCODE -ne 0) { Fail "Vytvorenie admina zlyhalo" }
    Ok "admin '$AdminUser' vytvoreny"
}

# 9) sluzba
$a = @('service', 'install', '--data', $DataDir); if ($User) { $a += @('--user', $User, '--password', $Password) }
& $Exe @a; if ($LASTEXITCODE -ne 0) { Fail "Instalacia sluzby zlyhala" }
Ok "sluzba nainstalovana (automaticky start, pri chybe sa sama restartuje)"

# 10) firewall
if ($Firewall) {
    $rule = "TeleradMonitor $($cfg['port'])"
    Get-NetFirewallRule -DisplayName $rule -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    New-NetFirewallRule -DisplayName $rule -Direction Inbound -Protocol TCP -LocalPort ([int]$cfg['port']) -Action Allow -Profile Domain,Private | Out-Null
    Ok "firewall: povoleny prichodzi TCP $($cfg['port']) (profily Domain, Private)"
}

# 11) start + overenie
$scheme = if ($hasCert -or -not $NoCert) { 'https' } else { 'http' }
if (-not $NoStart) {
    & $Exe service start; if ($LASTEXITCODE -ne 0) { Fail "Sluzbu sa nepodarilo spustit (pozrite $DataDir\logs\teleradmon.log)" }
        $url = "${scheme}://127.0.0.1:$($cfg['port'])/api/health"
    $okh = $false
if (-not ('TrustAll' -as [type])) { Add-Type -TypeDefinition 'using System.Net; using System.Net.Security; using System.Security.Cryptography.X509Certificates; public static class TrustAll { public static bool Ok(object s, X509Certificate c, X509Chain h, SslPolicyErrors e) { return true; } public static void Enable() { ServicePointManager.ServerCertificateValidationCallback = new RemoteCertificateValidationCallback(Ok); } }' }
    for ($i = 0; $i -lt 15 -and -not $okh; $i++) {
        try {
            if ($scheme -eq 'https') { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12; [TrustAll]::Enable() }
            $r = Invoke-WebRequest $url -UseBasicParsing -TimeoutSec 5; $okh = ($r.StatusCode -eq 200)
        } catch { Start-Sleep 1 }
    }
    if ($okh) { Ok "aplikacia odpoveda: $url" } else { Fail "Sluzba bezi, ale aplikacia neodpoveda na $url (pozrite $DataDir\logs\teleradmon.log)" }
}
Write-Host "`nHotovo. Adresa: ${scheme}://$($cfg['server_name']):$($cfg['port'])/" -ForegroundColor Green
Write-Host "Ak v databaze este nie je pouzivatel: create-admin.cmd" -ForegroundColor Yellow
exit 0
