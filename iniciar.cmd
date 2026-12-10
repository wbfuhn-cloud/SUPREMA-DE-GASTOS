@echo off
setlocal EnableExtensions DisableDelayedExpansion
cd /d "%~dp0aplicacion" || exit /b 1
if /I "%~1"=="--instalar" goto instalar
if not "%~1"=="" goto iniciar
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "scripts\acceso_bolsa.ps1"
:iniciar
call iniciar.bat %*
exit /b %errorlevel%
:instalar
call instalar.cmd
exit /b %errorlevel%
