@echo off
setlocal EnableExtensions DisableDelayedExpansion
cd /d "%~dp0"
if errorlevel 1 exit /b 1
call "%~dp0iniciar.bat" %*
exit /b %ERRORLEVEL%
