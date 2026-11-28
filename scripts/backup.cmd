@echo off
rem Vytvori zalohu databazy.
setlocal
set "EXE=%~dp0..\TeleradMonitor.exe"
if not exist "%EXE%" set "EXE=%~dp0..\dist\TeleradMonitor.exe"
if not exist "%EXE%" set "EXE=%~dp0TeleradMonitor.exe"
if not exist "%EXE%" (echo [CHYBA] TeleradMonitor.exe nenajdeny & exit /b 1)
"%EXE%" backup %*
exit /b %ERRORLEVEL%
