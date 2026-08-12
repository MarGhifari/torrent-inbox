[CmdletBinding(SupportsShouldProcess)]
param(
    [string]$TaskName = 'Torrent Inbox'
)

$ErrorActionPreference = 'Stop'
if ($PSCmdlet.ShouldProcess($TaskName, 'Unregister scheduled task')) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    Write-Host "Removed startup task '$TaskName'." -ForegroundColor Green
}

