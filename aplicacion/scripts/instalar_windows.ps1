$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $projectRoot

function Find-Python {
    # Missing launcher versions can write to stderr on Windows PowerShell 5.1.
    $ErrorActionPreference = 'Continue'
    $launcher = Get-Command py.exe -ErrorAction SilentlyContinue
    if ($launcher) {
        foreach ($version in @('3.12', '3.13', '3.14')) {
            $candidate = & $launcher.Source "-$version" -c 'import sys,venv,tkinter; print(sys.executable)' 2>$null
            if ($LASTEXITCODE -eq 0 -and $candidate -and (Test-Path -LiteralPath "$candidate")) {
                return "$candidate"
            }
        }
    }
    $candidates = @(
        "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe",
        "$env:LOCALAPPDATA\Programs\Python\Python313\python.exe",
        "$env:LOCALAPPDATA\Python\pythoncore-3.14-64\python.exe"
    )
    $pythonCommand = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($pythonCommand) { $candidates += $pythonCommand.Source }
    foreach ($candidate in $candidates) {
        if (Test-Path -LiteralPath $candidate) {
            & $candidate -c 'import sys,venv,tkinter; assert sys.version_info >= (3,12)' 2>$null
            if ($LASTEXITCODE -eq 0) { return $candidate }
        }
    }
    return $null
}

try {
    $pythonPath = Find-Python
    if (-not $pythonPath) {
        if (-not (Get-Command winget.exe -ErrorAction SilentlyContinue)) {
            throw 'Instala Python 3.12 de python.org (con Tcl/Tk) y ejecuta instalar.cmd otra vez.'
        }
        Write-Host '[1/4] Instalando Python 3.12 con winget...'
        & winget.exe install --id Python.Python.3.12 --exact --source winget --scope user --accept-package-agreements --accept-source-agreements
        if ($LASTEXITCODE -ne 0) { throw 'No se pudo instalar Python. Instala Python 3.12 manualmente.' }
        $pythonPath = Find-Python
        if (-not $pythonPath) { throw 'Python no esta disponible. Abre instalar.cmd de nuevo.' }
    }
    Write-Host '[2/4] Preparando entorno virtual de esta PC...'
    $venvPython = Join-Path $projectRoot '.venv\Scripts\python.exe'
    if (Test-Path -LiteralPath $venvPython) {
        & $venvPython -c 'import encodings,sys' 2>$null
        if ($LASTEXITCODE -ne 0) {
            throw 'El entorno .venv esta danado o pertenece a otra PC. Ejecuta iniciar.cmd para conservarlo y reconstruirlo.'
        }
    } else {
        & $pythonPath -m venv (Join-Path $projectRoot '.venv')
        if ($LASTEXITCODE -ne 0) { throw 'No se pudo crear el entorno virtual.' }
    }
    Write-Host '[3/4] Instalando dependencias...'
    & $venvPython -m pip install --disable-pip-version-check -r (Join-Path $projectRoot 'requirements.txt')
    if ($LASTEXITCODE -ne 0) { throw 'Fallo la descarga de dependencias. Comprueba Internet y vuelve a ejecutar instalar.cmd.' }
    foreach ($directory in @('database', 'logs', 'downloads', 'backups')) {
        [void][System.IO.Directory]::CreateDirectory((Join-Path $projectRoot $directory))
    }
    Write-Host '[4/4] Comprobando instalacion...'
    & (Join-Path $projectRoot 'iniciar.cmd') --check
    if ($LASTEXITCODE -ne 0) { throw 'La comprobacion de arranque fallo.' }
    if (-not (Test-Path -LiteralPath (Join-Path $projectRoot '.env'))) {
        Write-Host 'Copia tu .env junto a iniciar.cmd. Tambien puedes rellenar .env.example y guardarlo como .env.'
    }
    Write-Host '[OK] Instalacion lista. Abre iniciar.cmd para ejecutar la aplicacion.'
    exit 0
} catch {
    Write-Host "[ERROR] $($_.Exception.Message)" -ForegroundColor Red
    exit 1
}
