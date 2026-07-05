# ProjectXY (Jarvis): stop the app, update Hermes, restart the app.
# Invoked by Desktop\hermes.bash (or run directly). Safe to re-run anytime.
$ErrorActionPreference = "SilentlyContinue"
$root = "C:\Users\vikas\OneDrive\Documents\MY PROJECTS GITHUB\ProjectXY"
$py   = "$root\.venv312\Scripts\python.exe"

# Maintenance marker: tells scripts\supervisor.ps1 this stop is INTENTIONAL, so it
# doesn't relaunch the core mid-update. Removed at the end.
New-Item -ItemType File -Path "$root\data\.maintenance" -Force | Out-Null

Write-Host "== Stopping ProjectXY (core, engine workers, overlay)..." -ForegroundColor Cyan
Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
  Where-Object { $_.CommandLine -match 'core\.main|_worker|mcp_actuators' } |
  ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
Get-Process electron | Stop-Process -Force

Write-Host "== Stopping Hermes (so 'hermes update' isn't blocked by a locked exe)..." -ForegroundColor Cyan
Get-Process hermes | Stop-Process -Force
Start-Sleep -Seconds 2

Write-Host "== Syncing Hermes to the latest (NousResearch/hermes-agent)..." -ForegroundColor Cyan
# The Hermes brain spawns `hermes acp` from THIS install, so syncing it here (before the core
# starts below) guarantees the brain always runs the latest Hermes when you use the Hermes brain.
$hdir   = "$env:LOCALAPPDATA\hermes\hermes-agent"
$hermes = "$hdir\venv\Scripts\hermes.exe"
$before = & git -C $hdir rev-parse --short HEAD 2>$null
if (Test-Path "$hdir\.git") {                       # pull the latest source (non-fatal if it can't ff)
  & git -C $hdir fetch --quiet
  & git -C $hdir pull --ff-only 2>&1 | Out-Host
}
if (Test-Path $hermes)                                     { & $hermes update }   # deps + finalize
elseif (Get-Command hermes -ErrorAction SilentlyContinue) { hermes update }
else { Write-Host "  (hermes.exe not found - skipping update)" -ForegroundColor Yellow }
$after = & git -C $hdir rev-parse --short HEAD 2>$null
if ($before -and $after) {
  if ($before -eq $after) { Write-Host "   Hermes already at latest ($after)" -ForegroundColor Green }
  else                    { Write-Host "   Hermes synced $before -> $after" -ForegroundColor Green }
}

Write-Host "== Starting core..." -ForegroundColor Cyan
Start-Process -FilePath $py -ArgumentList "-m","core.main" -WorkingDirectory $root -WindowStyle Hidden
Start-Sleep -Seconds 6
if (Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue) {
  Write-Host "   core is up on ws://127.0.0.1:8765" -ForegroundColor Green
} else { Write-Host "   WARN: core did not bind :8765 yet" -ForegroundColor Yellow }

Write-Host "== Starting overlay..." -ForegroundColor Cyan
Start-Process -FilePath "npm.cmd" -ArgumentList "start" -WorkingDirectory "$root\overlay" -WindowStyle Hidden

Remove-Item "$root\data\.maintenance" -Force -ErrorAction SilentlyContinue   # supervisor may watch again

Write-Host "== Done. Jarvis is restarting - the orb appears shortly; models warm in ~30s." -ForegroundColor Green
Start-Sleep -Seconds 2
