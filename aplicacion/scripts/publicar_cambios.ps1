$ErrorActionPreference = 'Stop'
Set-Location (Split-Path -Parent $PSScriptRoot)

function Invoke-Git {
    param([Parameter(ValueFromRemainingArguments = $true)][string[]]$GitArguments)
    # Windows PowerShell 5.1 puede tratar avisos normales de Git en stderr
    # como errores terminantes. El codigo de salida determina el resultado.
    $previousPreference = $ErrorActionPreference
    try {
        $ErrorActionPreference = 'Continue'
        & git @GitArguments
        $gitExitCode = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $previousPreference
    }
    if ($gitExitCode -ne 0) {
        throw "Git fallo. La publicacion se detuvo; los archivos locales se conservan."
    }
}

$expectedRemote = 'https://github.com/wbfuhn-cloud/SUPREMA-DE-GASTOS.git'
$actualRemote = & git remote get-url origin
if ($LASTEXITCODE -ne 0 -or $actualRemote -ne $expectedRemote) {
    throw 'El repositorio origin no coincide con wbfuhn-cloud/SUPREMA-DE-GASTOS.'
}
$branch = & git branch --show-current
if ($LASTEXITCODE -ne 0 -or $branch -ne 'main') {
    throw 'Ejecuta este script desde la rama main.'
}

# Comprobar acceso antes de preparar el commit. No sobrescribir cambios remotos.
Invoke-Git fetch origin main

# .env debe permanecer en la PC y fuera de los nuevos commits.
$trackedEnv = & git ls-files -- .env
if ($LASTEXITCODE -ne 0) { throw 'No fue posible comprobar el seguimiento de .env.' }
if ($trackedEnv) {
    Invoke-Git rm --cached -- .env
}

Invoke-Git add -- .gitignore .gitattributes .env.example README.md diagnostico.py iniciar.bat iniciar.cmd instalar.cmd requirements.txt requirements-prod.txt src tests docs scripts ':(glob)tools/NOTIFICADOR_BOT/*.py' ':(glob)tools/NOTIFICADOR_BOT/*.js' ':(glob)tools/NOTIFICADOR_BOT/*.html' ':(glob)tools/NOTIFICADOR_BOT/*.css'
$preparedPaths = & git diff --cached --name-only --diff-filter=ACMR
if ($LASTEXITCODE -ne 0) { throw 'No se pudo inspeccionar la publicacion.' }
foreach ($preparedPath in $preparedPaths) {
    if ($preparedPath -match '(^|/)(\.env|visor_config\.json|last_scan_results\.json)$|\.(db|sqlite)(-|$)|(^|/)(backups|logs|node_modules)/') {
        throw "Hay datos privados preparados: $preparedPath. Retiralos del staging antes de publicar."
    }
}
Invoke-Git diff --cached --check
Invoke-Git diff --cached --stat

& git diff --cached --quiet
$stagedResult = $LASTEXITCODE
if ($stagedResult -eq 1) {
    Invoke-Git commit -m 'fix: actualiza bolsa, interfaz y recuperacion de servicios'
} elseif ($stagedResult -ne 0) {
    throw 'No fue posible comprobar los cambios preparados.'
}

# Sin --force: Git rechazara la subida si hay cambios remotos por integrar.
Invoke-Git push origin main
$localHead = & git rev-parse HEAD
if ($LASTEXITCODE -ne 0) { throw 'No fue posible leer el commit local.' }
$remoteHead = & git ls-remote origin refs/heads/main
if ($LASTEXITCODE -ne 0) { throw 'No fue posible verificar el commit remoto.' }
if (($remoteHead -split '\s+')[0] -ne $localHead) {
    throw 'La verificacion remota no coincide. Revisa GitHub antes de continuar.'
}
Write-Host "Publicacion verificada en GitHub: $localHead"
