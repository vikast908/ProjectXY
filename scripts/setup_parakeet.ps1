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
# onnx-asr runs Parakeet TDT via ONNX/onnxruntime — no NeMo, no torch (NeMo crashes on Windows).
Write-Output "Installing onnx-asr (Parakeet via ONNX)..."
& $py -m pip install "onnx-asr[cpu]" huggingface_hub   # [cpu] omits huggingface_hub (needed to fetch the model)

Write-Output "Verifying (downloads the ONNX model on first run)..."
& $py -c "import onnx_asr; m=onnx_asr.load_model('nemo-parakeet-tdt-0.6b-v2'); print('parakeet OK')"
Write-Output "Parakeet venv ready: $venv"
