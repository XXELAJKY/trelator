; Inno Setup 6 - instalator Teleradiologia Monitor (Windows sluzba + HTTPS na porte 8445)
; Zostavenie: scripts\build.cmd   (vstup: dist\TeleradMonitor.exe, vystup: installer\Output\TeleradMonitor-Setup-<verzia>.exe)
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
AppId={{8C1F6D52-5B3E-4B8E-9A55-7E0B6C7A1D01}
AppName=Teleradiologia Monitor
AppVersion={#AppVersion}
AppPublisher=VIAIMAGIA.COM
DefaultDirName={autopf}\TeleradMonitor
DefaultGroupName=Teleradiologia Monitor
PrivilegesRequired=admin
ArchitecturesAllowed=x64
ArchitecturesInstallIn64BitMode=x64
OutputDir=Output
OutputBaseFilename=TeleradMonitor-Setup-{#AppVersion}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
DisableProgramGroupPage=yes
UninstallDisplayName=Teleradiologia Monitor
CloseApplications=no

[Tasks]
Name: "service"; Description: "Nainstalovat a spustit Windows sluzbu (automaticky start)"; Flags: checkedonce
Name: "firewall"; Description: "Povolit prichodzie spojenia v branke firewall (vsetky profily vratane Public)"; Flags: checkedonce

[Files]
Source: "..\dist\TeleradMonitor.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\scripts\service-install.ps1"; DestDir: "{app}\scripts"; Flags: ignoreversion
Source: "..\scripts\service-uninstall.ps1"; DestDir: "{app}\scripts"; Flags: ignoreversion
Source: "..\scripts\service-*.cmd"; DestDir: "{app}\scripts"; Flags: ignoreversion
Source: "..\scripts\backup.cmd"; DestDir: "{app}\scripts"; Flags: ignoreversion
Source: "..\scripts\make-cert.cmd"; DestDir: "{app}\scripts"; Flags: ignoreversion
Source: "..\scripts\create-admin.cmd"; DestDir: "{app}\scripts"; Flags: ignoreversion
Source: "..\README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\workplaces.example.json"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\Stav sluzby"; Filename: "{app}\scripts\service-status.cmd"
Name: "{group}\Restart sluzby"; Filename: "{app}\scripts\service-restart.cmd"
Name: "{group}\Dokumentacia"; Filename: "{app}\README.md"

[Code]
function SetEnvironmentVariable(lpName, lpValue: String): Boolean;
  external 'SetEnvironmentVariableW@kernel32.dll stdcall';

var
  Page: TInputQueryWizardPage;

function ExePath: String; begin Result := ExpandConstant('{app}\TeleradMonitor.exe'); end;

procedure InitializeWizard;
begin
  Page := CreateInputQueryPage(wpSelectTasks, 'Nastavenie servera',
    'Sluzba pobezi na tomto serveri. Hodnoty sa daju neskor zmenit v %ProgramData%\TeleradMonitor\config.json.', '');
  Page.Add('Port (iny ako pouziva druha aplikacia na serveri):', False);
  Page.Add('DNS meno servera (pre TLS certifikat a pristup cez prehliadac):', False);
  Page.Add('Prvy administrator - meno (nechajte prazdne, ak uz pouzivatelia existuju):', False);
  Page.Add('Heslo administratora (min. 10 znakov):', True);
  { hodnoty sa daju zadat aj pri tichej instalacii: /Port=8445 /Server=meno /Admin=meno /AdminPw=heslo }
  Page.Values[0] := ExpandConstant('{param:Port|8445}');
  Page.Values[1] := ExpandConstant('{param:Server|' + GetComputerNameString + '}');
  Page.Values[2] := ExpandConstant('{param:Admin|admin}');
  Page.Values[3] := ExpandConstant('{param:AdminPw|}');
end;

function NextButtonClick(CurPageID: Integer): Boolean;
var P: Integer;
begin
  Result := True;
  if CurPageID = Page.ID then begin
    P := StrToIntDef(Page.Values[0], 0);
    if (P < 1) or (P > 65535) then begin MsgBox('Port musi byt cislo 1 az 65535.', mbError, MB_OK); Result := False; exit; end;
    if Trim(Page.Values[1]) = '' then begin MsgBox('Zadajte meno servera.', mbError, MB_OK); Result := False; exit; end;
    if (Trim(Page.Values[2]) <> '') and (Length(Page.Values[3]) < 10) then begin MsgBox('Heslo administratora musi mat aspon 10 znakov.', mbError, MB_OK); Result := False; exit; end;
  end;
end;

function ShouldSkipPage(PageID: Integer): Boolean;
begin
  Result := (PageID = Page.ID) and (not WizardIsTaskSelected('service'));
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var RC: Integer;
begin
  Result := '';
  if FileExists(ExePath) then
    Exec(ExePath, 'service stop', '', SW_HIDE, ewWaitUntilTerminated, RC);   { pri aktualizacii uvolni exe }
end;

procedure CurStepChanged(CurStep: TSetupStep);
var RC: Integer; Args: String;
begin
  if (CurStep = ssPostInstall) and WizardIsTaskSelected('service') then begin
    Args := '-NoProfile -ExecutionPolicy Bypass -File "' + ExpandConstant('{app}\scripts\service-install.ps1') + '"' +
            ' -Exe "' + ExePath + '" -Reinstall -Port ' + Page.Values[0] + ' -ServerName "' + Trim(Page.Values[1]) + '"';
    if WizardIsTaskSelected('firewall') then Args := Args + ' -Firewall';
    if Trim(Page.Values[2]) <> '' then begin
      Args := Args + ' -AdminUser "' + Trim(Page.Values[2]) + '"';
      SetEnvironmentVariable('TELERADMON_ADMIN_PASSWORD', Page.Values[3]);   { heslo nejde cez prikazovy riadok }
    end;
    WizardForm.StatusLabel.Caption := 'Instalujem a spustam sluzbu...';
    if not Exec('powershell.exe', Args, '', SW_SHOW, ewWaitUntilTerminated, RC) or (RC <> 0) then
      MsgBox('Instalacia sluzby zlyhala (kod ' + IntToStr(RC) + '). Spustite znova scripts\service-install.cmd -Reinstall a pozrite vypis, ' +
             'alebo logy v %ProgramData%\TeleradMonitor\logs.', mbError, MB_OK);
    SetEnvironmentVariable('TELERADMON_ADMIN_PASSWORD', '');
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var RC: Integer;
begin
  if CurUninstallStep = usUninstall then
    Exec('powershell.exe', '-NoProfile -ExecutionPolicy Bypass -File "' + ExpandConstant('{app}\scripts\service-uninstall.ps1') + '" -Exe "' + ExePath + '" -Firewall',
         '', SW_HIDE, ewWaitUntilTerminated, RC);
  if CurUninstallStep = usDone then
    MsgBox('Sluzba bola odstranena. Databaza, zalohy a certifikat zostali v %ProgramData%\TeleradMonitor - zmazte ich rucne, ak ich uz nepotrebujete.', mbInformation, MB_OK);
end;
