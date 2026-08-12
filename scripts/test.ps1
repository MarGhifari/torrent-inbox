[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$venvPython = Join-Path $projectRoot '.venv\Scripts\python.exe'

if (-not (Test-Path -LiteralPath $venvPython)) {
    throw 'The local environment is missing. Run scripts\setup.ps1 first.'
}

Set-Location -LiteralPath $projectRoot
$testWork = Join-Path $projectRoot 'work'
$testTemp = Join-Path $testWork 'pytest-temp'
$testCache = Join-Path $testWork 'pytest-cache'
New-Item -ItemType Directory -Path $testTemp, $testCache -Force | Out-Null
$env:TEMP = $testTemp
$env:TMP = $testTemp
& $venvPython -m pytest -q --basetemp (Join-Path $testTemp 'cases') -o "cache_dir=$testCache"
