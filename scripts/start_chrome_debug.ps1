# Start Chrome with the CDP debug port on YOUR real profile, so ProjectXY can drive
# your logged-in browser (Gmail etc.). Closes any running Chrome first (it can't open
# the debug port while an instance is already using the default profile).
#
#   powershell -ExecutionPolicy Bypass -File scripts\start_chrome_debug.ps1
#
# Make a shortcut to this if you want the agent to always use your real profile.
# (Otherwise the agent auto-launches a separate automation profile — see roadmap.md.)

$port = if ($env:PROJECTXY_CDP_PORT) { $env:PROJECTXY_CDP_PORT } else { 9222 }
$chrome = if ($env:PROJECTXY_CHROME) { $env:PROJECTXY_CHROME } `
          else { "C:\Program Files\Google\Chrome\Application\chrome.exe" }

if (-not (Test-Path $chrome)) { Write-Host "Chrome not found at $chrome"; exit 1 }

$running = Get-Process chrome -ErrorAction SilentlyContinue
if ($running) {
    Write-Host "Closing $($running.Count) Chrome process(es) so the debug port can open on your profile..."
    $running | Stop-Process -Force
    Start-Sleep -Seconds 2
}

Start-Process -FilePath $chrome -ArgumentList "--remote-debugging-port=$port"
Write-Host "Chrome relaunched with --remote-debugging-port=$port on your default profile."
Write-Host "ProjectXY will now attach to it."
