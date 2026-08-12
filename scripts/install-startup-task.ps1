[CmdletBinding()]
param(
    [string]$TaskName = 'Torrent Inbox'
)

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$runScript = Join-Path $PSScriptRoot 'run.ps1'
$venvPython = Join-Path $projectRoot '.venv\Scripts\python.exe'
$envFile = Join-Path $projectRoot '.env'

if (-not (Test-Path -LiteralPath $venvPython)) {
    throw 'The local environment is missing. Run scripts\setup.ps1 first.'
}
if (-not (Test-Path -LiteralPath $envFile)) {
    throw '.env is missing. Configure the application before installing startup.'
}

$powerShell = (Get-Command 'powershell.exe').Source
$arguments = "-NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$runScript`""
$action = New-ScheduledTaskAction -Execute $powerShell -Argument $arguments -WorkingDirectory $projectRoot
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit (New-TimeSpan -Days 3650)

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings -Description 'Runs the private Torrent Inbox web application after Windows sign-in.' -Force | Out-Null
Write-Host "Installed startup task '$TaskName'. It will start at sign-in." -ForegroundColor Green

