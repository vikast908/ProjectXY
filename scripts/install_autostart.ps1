# Phase 3 (P3.4): run ProjectXY at logon via Windows Task Scheduler.
# Optional — for a personal tool this is the packaging story (no installer).
#   powershell -ExecutionPolicy Bypass -File scripts\install_autostart.ps1
# Remove with:  Unregister-ScheduledTask -TaskName "ProjectXY" -Confirm:$false
$root = Split-Path $PSScriptRoot -Parent
$runps1 = Join-Path $root "scripts\run.ps1"

$action = New-ScheduledTaskAction -Execute "powershell.exe" `
    -Argument "-WindowStyle Hidden -ExecutionPolicy Bypass -File `"$runps1`""
$trigger = New-ScheduledTaskTrigger -AtLogOn
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries

Register-ScheduledTask -TaskName "ProjectXY" -Action $action -Trigger $trigger `
    -Settings $settings -Description "ProjectXY voice/screen overlay agent" -Force

Write-Host "Registered scheduled task 'ProjectXY' (runs at logon)."
