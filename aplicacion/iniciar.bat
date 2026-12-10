@echo off
setlocal EnableExtensions DisableDelayedExpansion
title Asistente Financiero
cd /d "%~dp0"
if errorlevel 1 exit /b 1

if /I "%~1"=="--diagnose" goto :run_diagnostic
echo ===================================================
echo   ASISTENTE FINANCIERO
echo ===================================================

:launch_options
set "APP_PYTHON=%~dp0.venv\Scripts\python.exe"
set "BOOTSTRAP_PYTHON="
set "APP_CHECK_ONLY=0"
if /I "%~1"=="--check" set "APP_CHECK_ONLY=1"
if /I "%~1"=="--update" call :update_source

rem A venv can exist but still be unusable when its base Python was moved or
rem was installed without the standard library. Test the interpreter itself.
if exist "%APP_PYTHON%" (
    "%APP_PYTHON%" -c "import encodings,sys; print(sys.version)" >nul 2>&1
    if not errorlevel 1 goto :check_dependencies
    echo [AVISO] El Python de .venv esta incompleto. Se reparara el entorno.
)
call :find_python
if not defined BOOTSTRAP_PYTHON goto :missing_python
if "%APP_CHECK_ONLY%"=="1" goto :environment_not_ready
if exist "%~dp0.venv" call :backup_venv
if errorlevel 1 goto :venv_move_failed
echo [*] Creando entorno virtual con %BOOTSTRAP_LABEL%...
call %BOOTSTRAP_PYTHON% -m venv "%~dp0.venv"
if errorlevel 1 goto :venv_create_failed
if not exist "%APP_PYTHON%" goto :venv_create_failed

:check_dependencies
if /I "%~1"=="--setup" goto :install_dependencies
"%APP_PYTHON%" -c "import importlib.util; names=['customtkinter','dotenv','flask','flask_cors','apscheduler','msal','httpx','socksio','telegram','pandas','sklearn','joblib','openpyxl','bs4','google.genai']; raise SystemExit(0 if all(importlib.util.find_spec(n) for n in names) else 1)" >nul 2>&1
if not errorlevel 1 goto :ready
if "%APP_CHECK_ONLY%"=="1" goto :missing_dependencies

:install_dependencies
echo [*] Instalando dependencias necesarias...
"%APP_PYTHON%" -m pip install --disable-pip-version-check --retries 1 --timeout 15 -r "%~dp0requirements.txt"
if errorlevel 1 goto :missing_dependencies
goto :ready

:ready
if /I "%~1"=="--diagnose" (
    "%APP_PYTHON%" "%~dp0diagnostico.py" todo --json
    exit /b
)
if "%APP_CHECK_ONLY%"=="1" (
    echo [OK] Python y dependencias disponibles. Arranque local listo.
    exit /b 0
)
if not exist ".env" echo [AVISO] Falta .env. Copia la configuracion de tu instalacion anterior para conectar tus servicios.
echo [*] Abriendo el programa local...
echo [*] Para actualizar GitHub usa: iniciar.bat --update
"%APP_PYTHON%" -u "%~dp0src\app.py"
set "APP_EXIT_CODE=%ERRORLEVEL%"
if "%APP_EXIT_CODE%"=="0" exit /b 0
echo.
echo [ERROR] El programa termino con codigo %APP_EXIT_CODE%.
echo Copia las ultimas lineas del error para identificar el problema.
pause
exit /b %APP_EXIT_CODE%

:missing_python
echo [ERROR] No se encontro una instalacion completa de Python.
echo Instala Python 3.12 o posterior y vuelve a abrir iniciar.cmd.
if "%APP_CHECK_ONLY%"=="0" pause
exit /b 1

:run_diagnostic
call :find_python
if not defined BOOTSTRAP_PYTHON goto :missing_python
call %BOOTSTRAP_PYTHON% "%~dp0diagnostico.py" todo --json
exit /b %ERRORLEVEL%

:missing_dependencies
echo [ERROR] Faltan dependencias o fallo su instalacion.
echo Revisa tu conexion a Internet y ejecuta iniciar.cmd --setup.
if "%APP_CHECK_ONLY%"=="0" pause
exit /b 1

:environment_not_ready
echo [ERROR] Python esta disponible, pero .venv falta o esta incompleto.
echo Ejecuta iniciar.cmd --setup para reconstruir el entorno e instalar dependencias.
exit /b 1

:find_python
set "BOOTSTRAP_LABEL=Python"
for %%P in (
    "%USERPROFILE%\AppData\Local\Python\pythoncore-3.14-64\python.exe"
    "%USERPROFILE%\AppData\Local\Python\pythoncore-3.13-64\python.exe"
    "%USERPROFILE%\AppData\Local\Programs\Python\Python314\python.exe"
    "%USERPROFILE%\AppData\Local\Programs\Python\Python313\python.exe"
    "%USERPROFILE%\AppData\Local\Programs\Python\Python312\python.exe"
    "%LOCALAPPDATA%\Python\pythoncore-3.14-64\python.exe"
    "%LOCALAPPDATA%\Programs\Python\Python314\python.exe"
    "%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
    "%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
    "%ProgramFiles%\Python314\python.exe"
    "%ProgramFiles%\Python313\python.exe"
    "%ProgramFiles%\Python312\python.exe"
) do call :try_python %%P
if defined BOOTSTRAP_PYTHON exit /b 0
where py >nul 2>&1
if not errorlevel 1 (
    for %%V in (3.14 3.13 3.12 3.11) do (
        py -%%V -c "import encodings,sys" >nul 2>&1
        if not errorlevel 1 (
            set "BOOTSTRAP_PYTHON=py -%%V"
            set "BOOTSTRAP_LABEL=Python %%V"
            exit /b 0
        )
    )
)
where python >nul 2>&1
if not errorlevel 1 (
    python -c "import encodings,sys" >nul 2>&1
    if not errorlevel 1 (
        set "BOOTSTRAP_PYTHON=python"
        set "BOOTSTRAP_LABEL=Python del sistema"
    )
)
exit /b 0

:try_python
if not exist "%~1" exit /b 0
"%~1" -c "import encodings,sys" >nul 2>&1
if errorlevel 1 exit /b 0
set "BOOTSTRAP_PYTHON="%~1""
for %%F in ("%~1") do set "BOOTSTRAP_LABEL=Python %%~nxF"
exit /b 0

:backup_venv
set "VENV_BACKUP=%~dp0.venv.incompleto"
if exist "%VENV_BACKUP%" set "VENV_BACKUP=%~dp0.venv.incompleto.%RANDOM%"
move "%~dp0.venv" "%VENV_BACKUP%" >nul
if errorlevel 1 exit /b 1
echo [OK] Entorno anterior conservado en "%VENV_BACKUP%".
exit /b 0

:venv_move_failed
echo [ERROR] No se pudo conservar el entorno anterior. Cierra procesos de Python y vuelve a intentar.
exit /b 1

:venv_create_failed
echo [ERROR] No se pudo crear .venv. Revisa la instalacion de Python seleccionada.
if "%APP_CHECK_ONLY%"=="0" pause
exit /b 1

:update_source
if not exist "..\.git" (
    echo [AVISO] Copia descargada sin Git. Se abrira la version local.
    exit /b 0
)
where git >nul 2>&1
if errorlevel 1 (
    echo [AVISO] Git no esta instalado. Se abrira la version local.
    exit /b 0
)
if exist ".env" (
    if not exist "backups" mkdir "backups"
    copy /y ".env" "backups\.env.before-update" >nul
    if errorlevel 1 (
        echo [AVISO] No se pudo respaldar .env. No se actualizara el codigo.
        exit /b 0
    )
)
set "GIT_TERMINAL_PROMPT=0"
git pull --ff-only origin main
if errorlevel 1 echo [AVISO] No se pudo actualizar. Se abrira la version local.
if not exist ".env" if exist "backups\.env.before-update" copy /y "backups\.env.before-update" ".env" >nul
exit /b 0
