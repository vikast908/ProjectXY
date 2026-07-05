# Create the isolated Parakeet STT venv (NeMo + torch-CUDA; conflicts with the core).
# Usage:  powershell -ExecutionPolicy Bypass -File scripts\setup_parakeet.ps1
$ErrorActionPreference = "Stop"

$venv = $env:PROJECTXY_PARAKEET_VENV
if (-not $venv) { $venv = "$env:LOCALAPPDATA\ProjectXY\venvs\parakeet" }

$base = "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe"
if (-not (Test-Path $base)) { $base = (Get-Command py -ErrorAction SilentlyContinue) ? "py" : "python" }

Write-Output "Creating Parakeet venv at: $venv"
& $base -m venv $venv
$py = "$venv\Scripts\python.exe"

& $py -m pip install --upgrade pip
Write-Output "Installing CUDA torch..."
& $py -m pip install --index-url https://download.pytorch.org/whl/cu124 torch torchaudio
Write-Output "Installing NeMo ASR (large)..."
& $py -m pip install "nemo_toolkit[asr]"

Write-Output "Verifying (downloads the model on first run)..."
& $py -c "import nemo.collections.asr as a; m=a.models.ASRModel.from_pretrained('nvidia/parakeet-tdt-0.6b-v3'); print('parakeet OK')"
Write-Output "Parakeet venv ready: $venv"
