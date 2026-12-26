# ProjectXY supervisor - keeps the always-on core actually always on.
# Health-checks the authenticated core every 20s; after 2 consecutive failures it
# relaunches the core (and the overlay if Electron is gone). Without this, one
# unhandled exception (a CUDA hiccup is enough) leaves Jarvis dead until a human
# notices the orb went grey.
#
#   powershell -ExecutionPolicy Bypass -File scripts\supervisor.ps1
#
# Registered at logon by install_autostart.ps1. While data\.maintenance exists
# (created by restart_and_update.ps1) all restarts are skipped, so an intentional
# stop/update can't race the supervisor.
$ErrorActionPreference = "Continue"
$root = Split-Path $PSScriptRoot -Parent
$py = Join-Path $root ".venv312\Scripts\python.exe"
if (-not (Test-Path $py)) { $py = Join-Path $root ".venv\Scripts\python.exe" }
if (-not (Test-Path $py)) { $py = "python" }
$marker = Join-Path $root "data\.maintenance"
$log = Join-Path $root "data\supervisor.log"

function Log($msg) {
    try {
        if ((Test-Path $log) -and ((Get-Item $log).Length -gt 2MB)) { Remove-Item $log -Force }
        "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')  $msg" | Add-Content $log
    } catch {}
}

function CoreAlive {
    & $py (Join-Path $root "scripts/core_health.py") 2>$null
    return $LASTEXITCODE -eq 0
}

function OverlayAlive {
    $exe = Join-Path $root "overlay/node_modules/electron/dist/electron.exe"
    return [bool](Get-Process -Name electron -ErrorAction SilentlyContinue |
        Where-Object { $_.Path -eq $exe })
}

function StartCore {
    # Only the core that published this profile's endpoint can be restarted here.
    $endpointPath = Join-Path $root "data/core-endpoint.json"
    if (Test-Path $endpointPath) {
        try {
            $coreId = [int](Get-Content -Raw -LiteralPath $endpointPath | ConvertFrom-Json).pid
            $proc = Get-CimInstance Win32_Process -Filter "ProcessId=$coreId"
            if ($proc.Name -eq 'python.exe' -and $proc.CommandLine -match ' -m core\.main( |$)') {
                Stop-Process -Id $coreId -Force
            }
        } catch { Log "could not verify previous core" }
    }
    Start-Sleep -Seconds 1
    Start-Process -FilePath $py -ArgumentList "-m", "core.main" -WorkingDirectory $root -WindowStyle Hidden
    Log "core relaunched"
}

function StartOverlay {
    Start-Process -FilePath "npm.cmd" -ArgumentList "start" `
        -WorkingDirectory (Join-Path $root "overlay") -WindowStyle Hidden
    Log "overlay relaunched"
}

Log "supervisor started (root=$root)"
$fails = 0
while ($true) {
    if (Test-Path $marker) {           # intentional maintenance (restart/update in progress)
        $fails = 0
        Start-Sleep -Seconds 20
        continue
    }
    if (CoreAlive) {
        $fails = 0
        if (-not (OverlayAlive)) { Log "overlay missing -> restart"; StartOverlay }
    } else {
        $fails++
        Log "core health check failed ($fails/2)"
        if ($fails -ge 2) {
            Log "core down -> restarting"
            StartCore
            Start-Sleep -Seconds 12    # give the port time to bind before re-checking
            if (-not (OverlayAlive)) { StartOverlay }
            $fails = 0
        }
    }
    Start-Sleep -Seconds 20
}
