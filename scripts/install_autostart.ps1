# Phase 3 (P3.4): run ProjectXY at logon via Windows Task Scheduler.
# Optional — for a personal tool this is the packaging story (no installer).
#   powershell -ExecutionPolicy Bypass -File scripts\install_autostart.ps1
# Remove with:  Unregister-ScheduledTask -TaskName "ProjectXY" -Confirm:$false
#
# Registers the SUPERVISOR (not a one-shot launch): it starts core+overlay when
# they're down and keeps restarting them if the core ever crashes — always-on
# means recovering at 2pm, not at the next reboot.
$root = Split-Path $PSScriptRoot -Parent
$supervisor = Join-Path $root "scripts\supervisor.ps1"

$action = New-ScheduledTaskAction -Execute "powershell.exe" `
    -Argument "-WindowStyle Hidden -ExecutionPolicy Bypass -File `"$supervisor`""
$trigger = New-ScheduledTaskTrigger -AtLogOn
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit ([TimeSpan]::Zero)   # the supervisor loop runs indefinitely

Register-ScheduledTask -TaskName "ProjectXY" -Action $action -Trigger $trigger `
    -Settings $settings -Description "ProjectXY voice/screen overlay agent (supervised)" -Force

Write-Host "Registered scheduled task 'ProjectXY' (supervisor at logon — auto-restarts the core)."
