$ErrorActionPreference = 'Stop'
$app = Split-Path -Parent $PSScriptRoot
$root = Split-Path -Parent $app
$desktop = [Environment]::GetFolderPath('DesktopDirectory')
$shell = New-Object -ComObject WScript.Shell
$link = $shell.CreateShortcut((Join-Path $desktop 'Bolsa.lnk'))
$link.TargetPath = Join-Path $root 'iniciar.cmd'
$link.WorkingDirectory = $root
$link.IconLocation = (Join-Path $PSScriptRoot 'bolsa.ico') + ',0'
try {
    $link.Save()
} catch {
    $localLink = $shell.CreateShortcut((Join-Path $app 'Bolsa.lnk'))
    $localLink.TargetPath = $link.TargetPath
    $localLink.WorkingDirectory = $link.WorkingDirectory
    $localLink.IconLocation = $link.IconLocation
    $localLink.Save()
}
