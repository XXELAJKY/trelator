@echo off
rem Vytvori samopodpisany TLS certifikat (pouzitie: make-cert.cmd --name server.domena).
setlocal
set "EXE=%~dp0..\TeleradMonitor.exe"
if not exist "%EXE%" set "EXE=%~dp0..\dist\TeleradMonitor.exe"
if not exist "%EXE%" set "EXE=%~dp0TeleradMonitor.exe"
if not exist "%EXE%" (echo [CHYBA] TeleradMonitor.exe nenajdeny & exit /b 1)
"%EXE%" make-cert %*
exit /b %ERRORLEVEL%
