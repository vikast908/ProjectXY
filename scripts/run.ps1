# Launch the ProjectXY core + overlay together.
#   powershell -ExecutionPolicy Bypass -File scripts\run.ps1
$root = Split-Path $PSScriptRoot -Parent
Set-Location $root

$py = Join-Path $root ".venv312\Scripts\python.exe"   # Kokoro voice env (Python 3.12)
if (-not (Test-Path $py)) { $py = Join-Path $root ".venv\Scripts\python.exe" }
if (-not (Test-Path $py)) { $py = "python" }

# An intentional launch re-arms the supervisor (a "Turn off" leaves this marker so
# scripts\supervisor.ps1 doesn't resurrect a core the user meant to stop).
Remove-Item (Join-Path $root "data\.maintenance") -Force -ErrorAction SilentlyContinue

# Core service (Python) in its own window
Start-Process -FilePath $py -ArgumentList "-m", "core.main" -WorkingDirectory $root

# Overlay (Electron) in its own window
Start-Process -FilePath "cmd.exe" -ArgumentList "/c", "npm start" `
    -WorkingDirectory (Join-Path $root "overlay")

Write-Host "Launched core + overlay. Start the core first if the overlay says 'disconnected'."
