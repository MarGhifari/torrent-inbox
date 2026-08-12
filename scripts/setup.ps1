[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$venvPython = Join-Path $projectRoot '.venv\Scripts\python.exe'
$requirements = Join-Path $projectRoot 'requirements-dev.txt'
$envFile = Join-Path $projectRoot '.env'
$envExample = Join-Path $projectRoot '.env.example'

Write-Host 'Setting up Torrent Inbox...' -ForegroundColor Cyan

if (-not (Test-Path -LiteralPath $venvPython)) {
    $pyLauncher = Get-Command 'py.exe' -ErrorAction SilentlyContinue
    $python = Get-Command 'python.exe' -ErrorAction SilentlyContinue
    if ($pyLauncher) {
        & $pyLauncher.Source -3.12 -m venv (Join-Path $projectRoot '.venv')
    }
    elseif ($python) {
        & $python.Source -m venv (Join-Path $projectRoot '.venv')
    }
    else {
        throw 'Python 3.12 or newer was not found. Install Python, then run this script again.'
    }
}

& $venvPython -m pip install --disable-pip-version-check --upgrade pip
& $venvPython -m pip install --disable-pip-version-check -r $requirements

if (-not (Test-Path -LiteralPath $envFile)) {
    Copy-Item -LiteralPath $envExample -Destination $envFile
    Write-Host 'Created .env from the safe example. Add your local paths and API credentials before running.' -ForegroundColor Yellow
}
else {
    Write-Host 'Existing .env was preserved.' -ForegroundColor Green
}

Write-Host ''
Write-Host 'Setup complete.' -ForegroundColor Green
Write-Host '1. Edit .env with qBittorrent, Jellyfin, and media-path values.'
Write-Host '2. Run scripts\run.ps1.'
Write-Host '3. Configure Tailscale Serve and create the administrator in the browser.'
