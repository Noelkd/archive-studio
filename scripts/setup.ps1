<#
.SYNOPSIS
    Set up Archive Studio from a fresh clone: venv + Python packages + ffmpeg.

.DESCRIPTION
    Creates .\venv with Python 3.11, installs requirements.txt, optionally installs the
    diarization stack (PyTorch CUDA + pyannote.audio), and downloads static ffmpeg into .\ffmpeg.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
    powershell -ExecutionPolicy Bypass -File scripts\setup.ps1 -Diarization
    powershell -ExecutionPolicy Bypass -File scripts\setup.ps1 -NoFfmpeg
#>
param(
    [switch]$Diarization,
    [switch]$NoFfmpeg
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
Write-Host "Archive Studio setup in $Root"

# ---------------------------------------------------------------- Python 3.11
$py = $null
if (Get-Command py -ErrorAction SilentlyContinue) {
    & py -3.11 --version *> $null
    if ($LASTEXITCODE -eq 0) { $py = @("py", "-3.11") }
}
if (-not $py) {
    foreach ($cand in @("python3.11", "python")) {
        $cmd = Get-Command $cand -ErrorAction SilentlyContinue
        if ($cmd) {
            $v = & $cmd.Source -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
            if ($v -eq "3.11") { $py = @($cmd.Source); break }
        }
    }
}
if (-not $py) {
    Write-Error "Python 3.11 was not found. Install it from https://www.python.org/downloads/ (tick 'Add to PATH') and re-run."
}
Write-Host "Python: $(& $py[0] @($py[1..($py.Count-1)]) --version 2>&1)"

# ---------------------------------------------------------------- venv
if (-not (Test-Path "venv\Scripts\python.exe")) {
    Write-Host "Creating venv ..."
    & $py[0] @($py[1..($py.Count-1)]) -m venv venv
} else {
    Write-Host "venv already exists - reusing it"
}
$vpy = Join-Path $Root "venv\Scripts\python.exe"
& $vpy -m pip install --upgrade pip

Write-Host "Installing requirements.txt ..."
& $vpy -m pip install -r requirements.txt

if ($Diarization) {
    Write-Host "Installing diarization requirements (PyTorch CUDA + pyannote.audio, large download) ..."
    & $vpy -m pip install -r requirements-diarization.txt
    Write-Host ""
    Write-Host "Speaker diarization note: the pyannote pipeline is gated on Hugging Face."
    Write-Host "  1. accept the terms at https://huggingface.co/pyannote/speaker-diarization-community-1,"
    Write-Host "     https://huggingface.co/pyannote/segmentation-3.0 and https://huggingface.co/pyannote/embedding"
    Write-Host "  2. create a read token at https://huggingface.co/settings/tokens"
    Write-Host "  3. run:  `"$Root\venv\Scripts\hf.exe`" auth login   and paste the token"
}

# ---------------------------------------------------------------- ffmpeg
if (-not $NoFfmpeg) {
    $ff = Join-Path $Root "ffmpeg\ffmpeg.exe"
    if (Test-Path $ff) {
        Write-Host "ffmpeg already present in .\ffmpeg"
    } else {
        $zip = Join-Path $env:TEMP "ffmpeg-release-essentials.zip"
        $tmp = Join-Path $env:TEMP "ffmpeg-setup-extract"
        Write-Host "Downloading ffmpeg (static essentials build from gyan.dev) ..."
        try {
            Invoke-WebRequest -Uri "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip" -OutFile $zip -UseBasicParsing
            if (Test-Path $tmp) { Remove-Item -Recurse -Force $tmp }
            Expand-Archive -Path $zip -DestinationPath $tmp -Force
            $bin = Get-ChildItem -Path $tmp -Recurse -Directory -Filter "bin" | Select-Object -First 1
            New-Item -ItemType Directory -Force -Path (Join-Path $Root "ffmpeg") | Out-Null
            foreach ($exe in @("ffmpeg.exe", "ffprobe.exe", "ffplay.exe")) {
                $src = Join-Path $bin.FullName $exe
                if (Test-Path $src) { Copy-Item $src (Join-Path $Root "ffmpeg") -Force }
            }
            Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
            Remove-Item -Force $zip -ErrorAction SilentlyContinue
            Write-Host "ffmpeg installed into .\ffmpeg"
        } catch {
            Write-Warning "Automatic ffmpeg download failed: $_"
            Write-Host "Download ffmpeg manually from https://www.gyan.dev/ffmpeg/builds/ and put ffmpeg.exe + ffprobe.exe in .\ffmpeg"
        }
    }
}

Write-Host ""
Write-Host "Setup complete. Launch with Archive Studio.bat (or: `"$vpy`" app\main.py)."
