# ProjectXY (Jarvis): stop the app, update Hermes, restart the app.
# Invoked by Desktop\hermes.bash (or run directly). Safe to re-run anytime.
$ErrorActionPreference = "SilentlyContinue"
$root = Split-Path $PSScriptRoot -Parent
$py   = "$root\.venv312\Scripts\python.exe"

# Maintenance marker: tells scripts\supervisor.ps1 this stop is INTENTIONAL, so it
# doesn't relaunch the core mid-update. Removed at the end.
New-Item -ItemType File -Path "$root\data\.maintenance" -Force | Out-Null

Write-Host "== Stopping ProjectXY (core, engine workers, overlay)..." -ForegroundColor Cyan
$epFile = "$root\data\core-endpoint.json"
if (Test-Path $epFile) {
  $endpoint = Get-Content -LiteralPath $epFile -Raw | ConvertFrom-Json
  if ($endpoint.pid) {
    Get-CimInstance Win32_Process -Filter "ProcessId=$([int]$endpoint.pid)" |
      Where-Object { $_.Name -eq 'python.exe' -and $_.CommandLine -match ' -m core\.main( |$)' } |
      ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
  }
}
Get-Process -Name electron | Where-Object { $_.Path -eq "$root\overlay\node_modules\electron\dist\electron.exe" } |
  Stop-Process -Force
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
& $py "$root\scripts\core_health.py"
if ($LASTEXITCODE -eq 0) {
  Write-Host "   core authenticated" -ForegroundColor Green
} else { Write-Host "   WARN: core not ready" -ForegroundColor Yellow }

Write-Host "== Starting overlay..." -ForegroundColor Cyan
Start-Process -FilePath "npm.cmd" -ArgumentList "start" -WorkingDirectory "$root\overlay" -WindowStyle Hidden

Remove-Item "$root\data\.maintenance" -Force -ErrorAction SilentlyContinue   # supervisor may watch again

Write-Host "== Done. Jarvis is restarting - the orb appears shortly; models warm in ~30s." -ForegroundColor Green
Start-Sleep -Seconds 2
