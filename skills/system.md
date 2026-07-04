# System status & control
triggers: battery, disk, storage, space, wifi, network, internet, cpu, memory, ram, process, processes, kill, running, uptime, ip address, lock, sleep, shutdown, restart, system, how much
---
Answer status questions with `run_shell` (PowerShell one-liners) and read the number back plainly.
Use single quotes inside the PowerShell command to avoid quote-nesting problems.
- Battery: `powershell -NoProfile -Command "(Get-CimInstance Win32_Battery).EstimatedChargeRemaining"`
- Disk free: `powershell -NoProfile -Command "Get-PSDrive C | Select-Object Used,Free"`
- Network: `powershell -NoProfile -Command "Get-NetConnectionProfile | Select-Object Name,IPv4Connectivity"`
- Local IP: `powershell -NoProfile -Command "(Get-NetIPAddress -AddressFamily IPv4).IPAddress"`
- Top CPU: `powershell -NoProfile -Command "Get-Process | Sort-Object CPU -Descending | Select-Object -First 5 Name,CPU"`
- Uptime: `powershell -NoProfile -Command "(Get-Date)-(Get-CimInstance Win32_OperatingSystem).LastBootUpTime"`

Control (all via run_shell): kill an app `taskkill /IM <name>.exe /F`; lock screen
`rundll32 user32.dll,LockWorkStation`; sleep `rundll32 powrprof.dll,SetSuspendState 0,1,0`;
shutdown `shutdown /s /t 0`; restart `shutdown /r /t 0`.

Rules: killing apps, sleep/lock, shutdown/restart, or anything that could lose unsaved work →
`ask_user` FIRST. Give a short spoken answer ("62% battery", "84 GB free", "top is chrome").
