[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$venvPython = Join-Path $projectRoot '.venv\Scripts\python.exe'
$envFile = Join-Path $projectRoot '.env'

if (-not (Test-Path -LiteralPath $venvPython)) {
    throw 'The local environment is missing. Run scripts\setup.ps1 first.'
}
if (-not (Test-Path -LiteralPath $envFile)) {
    throw '.env is missing. Copy .env.example to .env and configure it first.'
}

Set-Location -LiteralPath $projectRoot
& $venvPython -m app.run

