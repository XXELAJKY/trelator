@echo off
rem Spustenie service-uninstall.ps1 bez ohladu na PowerShell Execution Policy (plati len pre tento proces).
powershell -NoProfile -Command "Get-ChildItem -LiteralPath '%~dp0' -Filter *.ps1 | Unblock-File" >nul 2>&1
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0service-uninstall.ps1" %*
exit /b %ERRORLEVEL%
