<#
.SYNOPSIS
    Set up Archive Studio from a fresh clone: Python venv, packages, ffmpeg and a Desktop shortcut.

.DESCRIPTION
    One-shot setup for a new machine:
      1. finds (or installs via winget) Python 3.11
      2. creates .\venv and installs requirements.txt
      3. installs the speaker-diarization stack (PyTorch CUDA + pyannote.audio) unless -CoreOnly
      4. downloads static ffmpeg / ffprobe / ffplay into .\ffmpeg
      5. creates an "Archive Studio" Desktop shortcut
      6. runs a self-check of the installed pieces

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
    powershell -ExecutionPolicy Bypass -File scripts\setup.ps1 -CoreOnly      # skip PyTorch/pyannote
    powershell -ExecutionPolicy Bypass -File scripts\setup.ps1 -NoFfmpeg -NoShortcut
#>
param(
    [switch]$CoreOnly,      # skip PyTorch + pyannote.audio (speaker labels stay disabled in the app)
    [switch]$NoFfmpeg,      # do not download ffmpeg
    [switch]$NoShortcut,    # do not create the Desktop shortcut
    [switch]$Diarization    # accepted for backwards compatibility; diarization is on by default
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$WithDiar = -not $CoreOnly
Write-Host ""
Write-Host "=== Archive Studio setup ===" -ForegroundColor Cyan
Write-Host "Folder: $Root"
Write-Host ("Mode  : " + $(if ($WithDiar) { "full (core + speaker diarization)" } else { "core only" }))
Write-Host ""

function Invoke-Checked([scriptblock]$Block, [string]$What) {
    & $Block
    if ($LASTEXITCODE -ne 0) { throw "$What failed (exit code $LASTEXITCODE)" }
}

# ---------------------------------------------------------------- 1. Python 3.11
function Test-Py311([string]$Exe) {
    if (-not $Exe -or -not (Test-Path $Exe)) { return $false }
    $v = & $Exe -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
    return ($v -eq "3.11")
}

$py311 = $null
$candidates = @()
if (Get-Command py -ErrorAction SilentlyContinue) {
    $out = & py -3.11 -c "import sys; print(sys.executable)" 2>$null
    if ($LASTEXITCODE -eq 0 -and $out) { $candidates += $out }
}
$candidates += (Get-Command python3.11 -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source -ErrorAction SilentlyContinue)
$candidates += (Get-Command python -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source -ErrorAction SilentlyContinue)
$candidates += (Join-Path $env:LOCALAPPDATA "Programs\Python\Python311\python.exe")
$candidates += "C:\Program Files\Python311\python.exe"

foreach ($c in $candidates) { if (Test-Py311 $c) { $py311 = $c; break } }

if (-not $py311) {
    Write-Host "Python 3.11 not found - trying to install it with winget ..." -ForegroundColor Yellow
    if (Get-Command winget -ErrorAction SilentlyContinue) {
        & winget install --id Python.Python.3.11 -e --silent --accept-package-agreements --accept-source-agreements 2>&1 | Out-Host
        foreach ($c in $candidates + (Join-Path $env:LOCALAPPDATA "Programs\Python\Python311\python.exe")) {
            if (Test-Py311 $c) { $py311 = $c; break }
        }
    }
}
if (-not $py311) {
    throw "Python 3.11 is required. Install it from https://www.python.org/downloads/ (tick 'Add python.exe to PATH'), then run this script again."
}
Write-Host "[ok] Python 3.11: $py311" -ForegroundColor Green

# ---------------------------------------------------------------- 2. venv + core packages
$vpy = Join-Path $Root "venv\Scripts\python.exe"
if (-not (Test-Path $vpy)) {
    Write-Host "Creating venv ..."
    Invoke-Checked { & $py311 -m venv (Join-Path $Root "venv") } "Creating the venv"
} else {
    Write-Host "[ok] venv already exists - reusing it"
}
Invoke-Checked { & $vpy -m pip install --upgrade pip --quiet } "Upgrading pip"
Write-Host "Installing core requirements (PySide6, faster-whisper, yt-dlp, Pillow, CUDA libs ...)"
Invoke-Checked { & $vpy -m pip install -r (Join-Path $Root "requirements.txt") } "Installing core requirements"
Write-Host "[ok] core packages installed" -ForegroundColor Green

# ---------------------------------------------------------------- 3. diarization (optional)
if ($WithDiar) {
    Write-Host ""
    Write-Host "Installing speaker diarization packages (PyTorch CUDA + pyannote.audio) - this is a large download (~4 GB, several minutes) ..."
    Invoke-Checked { & $vpy -m pip install -r (Join-Path $Root "requirements-diarization.txt") } "Installing diarization requirements"
    Write-Host "[ok] diarization packages installed" -ForegroundColor Green
}

# ---------------------------------------------------------------- 4. ffmpeg
if (-not $NoFfmpeg) {
    $ffDir = Join-Path $Root "ffmpeg"
    $ffExe = Join-Path $ffDir "ffmpeg.exe"
    if ((Test-Path $ffExe) -and (Test-Path (Join-Path $ffDir "ffprobe.exe"))) {
        Write-Host "[ok] ffmpeg already present in .\ffmpeg"
    } else {
        $zip = Join-Path $env:TEMP "ffmpeg-release-essentials.zip"
        $tmp = Join-Path $env:TEMP "ffmpeg-setup-extract"
        Write-Host "Downloading ffmpeg (static essentials build from gyan.dev) ..."
        try {
            [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
            Invoke-WebRequest -Uri "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip" -OutFile $zip -UseBasicParsing
            if (Test-Path $tmp) { Remove-Item -Recurse -Force $tmp }
            Expand-Archive -Path $zip -DestinationPath $tmp -Force
            $bin = Get-ChildItem -Path $tmp -Recurse -Directory -Filter "bin" | Select-Object -First 1
            if (-not $bin) { throw "ffmpeg archive did not contain a bin folder" }
            New-Item -ItemType Directory -Force -Path $ffDir | Out-Null
            foreach ($exe in @("ffmpeg.exe", "ffprobe.exe", "ffplay.exe")) {
                $src = Join-Path $bin.FullName $exe
                if (Test-Path $src) { Copy-Item $src $ffDir -Force }
            }
            Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
            Remove-Item -Force $zip -ErrorAction SilentlyContinue
            Write-Host "[ok] ffmpeg installed into .\ffmpeg" -ForegroundColor Green
        } catch {
            Write-Warning "Automatic ffmpeg download failed: $_"
            Write-Host "Download ffmpeg manually from https://www.gyan.dev/ffmpeg/builds/ and put ffmpeg.exe + ffprobe.exe in .\ffmpeg"
        }
    }
}

# ---------------------------------------------------------------- 5. Desktop shortcut
$shortcutPath = $null
if (-not $NoShortcut) {
    try {
        $desktop = [Environment]::GetFolderPath("Desktop")
        $shortcutPath = Join-Path $desktop "Archive Studio.lnk"
        $sh = New-Object -ComObject WScript.Shell
        $sc = $sh.CreateShortcut($shortcutPath)
        $sc.TargetPath = Join-Path $Root "venv\Scripts\pythonw.exe"
        $sc.Arguments = '"' + (Join-Path $Root "app\main.py") + '"'
        $sc.WorkingDirectory = Join-Path $Root "app"
        $sc.Description = "Archive Studio - video archive clip editor"
        $icon = Join-Path $Root "app\assets\archive_studio.ico"
        if (Test-Path $icon) { $sc.IconLocation = "$icon,0" }
        $sc.Save()
        Write-Host "[ok] Desktop shortcut: $shortcutPath" -ForegroundColor Green
    } catch {
        Write-Warning "Could not create the Desktop shortcut: $_"
    }
}

# ---------------------------------------------------------------- 6. self-check
Write-Host ""
Write-Host "Running self-check ..."
$check = @'
import importlib, sys, os
sys.path.insert(0, os.path.join(os.getcwd(), "app"))
ok = True
for mod in ["PySide6.QtWidgets", "PySide6.QtMultimedia", "PIL", "faster_whisper", "yt_dlp",
            "soundfile", "yaml", "numpy"]:
    try:
        importlib.import_module(mod)
        print("  [ok]  ", mod)
    except Exception as e:
        ok = False
        print("  [FAIL]", mod, "-", e)
try:
    from archive_studio import engine_core, bridge
    ok = ok and hasattr(bridge, "set_root") and hasattr(bridge, "diarize_video")
    avail, msg = bridge.diarization_status()
    print("  [ok]   app engine + bridge | speaker labels:", "available" if avail else "unavailable - " + msg)
except Exception as e:
    ok = False
    print("  [FAIL] app import -", e)
sys.exit(0 if ok else 1)
'@
$checkFile = Join-Path $env:TEMP "archive_studio_check.py"
Set-Content -Path $checkFile -Value $check -Encoding UTF8
& $vpy $checkFile
$checkOk = ($LASTEXITCODE -eq 0)
Remove-Item -Force $checkFile -ErrorAction SilentlyContinue

$ffOk = $false
$ffExe = Join-Path $Root "ffmpeg\ffmpeg.exe"
if (Test-Path $ffExe) {
    $ver = & $ffExe -version 2>$null | Select-Object -First 1
    if ($ver) { $ffOk = $true; Write-Host "  [ok]   ffmpeg: $ver" }
}
if (-not $ffOk) { Write-Host "  [warn] ffmpeg.exe not found in .\ffmpeg - downloads and cutting need it" -ForegroundColor Yellow }

if (-not $checkOk) {
    Write-Host ""
    Write-Host "Self-check FAILED - see the [FAIL] lines above." -ForegroundColor Red
    exit 1
}

# diarization extra instructions
if ($WithDiar) {
    Write-Host ""
    $hfOk = $false
    try {
        $who = & $vpy -c "from huggingface_hub import HfApi; print(HfApi().whoami().get('name') or '')" 2>$null
        if ($LASTEXITCODE -eq 0 -and $who) { $hfOk = $true; Write-Host "[ok] Hugging Face token stored for account: $who" -ForegroundColor Green }
    } catch { }
    if (-not $hfOk) {
        Write-Host "Speaker labels need a one-time Hugging Face setup:" -ForegroundColor Yellow
        Write-Host "  1. sign in / sign up at https://huggingface.co and accept the terms on:"
        Write-Host "       https://huggingface.co/pyannote/speaker-diarization-community-1"
        Write-Host "       https://huggingface.co/pyannote/segmentation-3.0"
        Write-Host "       https://huggingface.co/pyannote/embedding"
        Write-Host "  2. create a read token at https://huggingface.co/settings/tokens"
        Write-Host "  3. run:  `"$Root\venv\Scripts\hf.exe`" auth login     (paste the token when prompted)"
        Write-Host "  Without this the app still works; the speaker mode simply stays disabled."
    }
}

Write-Host ""
Write-Host "=== Setup complete ===" -ForegroundColor Cyan
Write-Host "Launch:  `"$Root\Archive Studio.bat`"$(if ($shortcutPath) { "   (or the Desktop shortcut 'Archive Studio')" })"
Write-Host "Then :   Create new archive... / Open archive folder... / Import & Download from YouTube etc."
Write-Host ""
