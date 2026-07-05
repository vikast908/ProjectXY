# Create the isolated Chatterbox TTS venv (its deps conflict with the core, so it lives apart).
# Usage:  powershell -ExecutionPolicy Bypass -File scripts\setup_chatterbox.ps1
$ErrorActionPreference = "Stop"

$venv = $env:PROJECTXY_CHATTERBOX_VENV
if (-not $venv) { $venv = "$env:LOCALAPPDATA\ProjectXY\venvs\chatterbox" }

# base interpreter: prefer python 3.12 (Chatterbox has cp312 wheels)
$base = "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe"
if (-not (Test-Path $base)) { $base = (Get-Command py -ErrorAction SilentlyContinue) ? "py" : "python" }

Write-Output "Creating Chatterbox venv at: $venv"
& $base -m venv $venv
$py = "$venv\Scripts\python.exe"

& $py -m pip install --upgrade pip
Write-Output "Installing chatterbox-tts (this is large; pulls torch 2.6, diffusers, etc.)..."
& $py -m pip install chatterbox-tts
Write-Output "Installing CUDA build of torch 2.6.0 for GPU synthesis..."
# --force-reinstall: chatterbox-tts pulls torch 2.6.0 CPU first; plain install sees 2.6.0 'already
# satisfied' and keeps CPU. Force the +cu124 build so it actually uses the GPU.
& $py -m pip install --force-reinstall --no-deps --index-url https://download.pytorch.org/whl/cu124 torch==2.6.0 torchaudio==2.6.0

Write-Output "Verifying..."
& $py -c "import torch; from chatterbox.tts import ChatterboxTTS; print('chatterbox OK | cuda:', torch.cuda.is_available())"
Write-Output "Chatterbox venv ready: $venv"
