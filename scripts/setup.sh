#!/usr/bin/env bash
# Archive Studio setup for Linux (x86_64 / arm64) - and mostly macOS too.
#
#   ./scripts/setup.sh                 full install (core + speaker labels + ffmpeg)
#   ./scripts/setup.sh --core-only     skip PyTorch + pyannote.audio (speaker labels stay disabled)
#   ./scripts/setup.sh --no-ffmpeg     do not download ffmpeg (use the one on PATH)
#   ./scripts/setup.sh --no-desktop-entry   do not create a .desktop launcher
#
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

CORE_ONLY=0
NO_FFMPEG=0
NO_DESKTOP=0
for arg in "$@"; do
    case "$arg" in
        --core-only) CORE_ONLY=1 ;;
        --no-ffmpeg) NO_FFMPEG=1 ;;
        --no-desktop-entry|--no-shortcut) NO_DESKTOP=1 ;;
        -h|--help) sed -n '2,10p' "$0"; exit 0 ;;
        *) echo "Unknown option: $arg (try --help)" >&2; exit 2 ;;
    esac
done

say()  { printf '\033[1;36m%s\033[0m\n' "$*"; }
ok()   { printf '\033[1;32m[ok] %s\033[0m\n' "$*"; }
warn() { printf '\033[1;33m[warn] %s\033[0m\n' "$*"; }

say "=== Archive Studio setup ==="
echo "Folder: $ROOT"
if [ "$CORE_ONLY" = 1 ]; then echo "Mode  : core only (no speaker labels)"; else echo "Mode  : full (core + speaker labels)"; fi
echo

# ---------------------------------------------------------------- 1. Python 3.11 - 3.13
PY=""
for cand in python3.11 python3.12 python3.13 python3; do
    if command -v "$cand" >/dev/null 2>&1; then
        if "$cand" -c 'import sys; raise SystemExit(0 if (3,11) <= sys.version_info[:2] <= (3,13) else 1)' 2>/dev/null; then
            PY="$(command -v "$cand")"; break
        fi
    fi
done
if [ -z "$PY" ]; then
    cat >&2 <<'MSG'
Python 3.11-3.13 is required and was not found.
Install it, then run this script again:
  Debian/Ubuntu : sudo apt install python3 python3-venv python3-pip
  Fedora        : sudo dnf install python3 python3-pip
  Arch          : sudo pacman -S python python-pip
MSG
    exit 1
fi
ok "Python: $PY ($("$PY" --version 2>&1))"

# ---------------------------------------------------------------- 2. venv + core packages
if [ -x "venv/bin/python" ] && "$ROOT/venv/bin/python" -m pip --version >/dev/null 2>&1; then
    ok "venv already exists - reusing it"
else
    rm -rf venv
    echo "Creating venv ..."
    if ! "$PY" -m venv venv; then
        VER="$("$PY" -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null || echo 3)"
        echo >&2 "Could not create the venv (the 'venv' module / ensurepip is missing)."
        echo >&2 "  Debian/Ubuntu : sudo apt install python3-venv python3.${VER}-venv"
        echo >&2 "  Fedora        : sudo dnf install python3-pip"
        echo >&2 "  Arch          : sudo pacman -S python-pip"
        rm -rf venv
        exit 1
    fi
fi
VPY="$ROOT/venv/bin/python"
"$VPY" -m pip install --upgrade pip --quiet
echo "Installing core requirements (PySide6, faster-whisper, yt-dlp, Pillow, CUDA libs ...)"
"$VPY" -m pip install -r requirements.txt
ok "core packages installed"

# ---------------------------------------------------------------- 3. diarization (optional)
if [ "$CORE_ONLY" = 0 ]; then
    echo
    echo "Installing speaker-label packages (PyTorch CUDA + pyannote.audio) - large download (~4 GB) ..."
    if [ "$(uname -s)" = "Linux" ] && ! command -v nvidia-smi >/dev/null 2>&1; then
        warn "No NVIDIA GPU detected - the CUDA build still installs and runs on the CPU (slower)."
        warn "Use --core-only to skip speaker labels entirely."
    fi
    "$VPY" -m pip install -r requirements-diarization.txt
    ok "speaker-label packages installed"
fi

# ---------------------------------------------------------------- 4. ffmpeg
if [ "$NO_FFMPEG" = 0 ]; then
    if [ -x "ffmpeg/ffmpeg" ] && [ -x "ffmpeg/ffprobe" ]; then
        ok "ffmpeg already present in ./ffmpeg"
    elif command -v ffmpeg >/dev/null 2>&1 && command -v ffprobe >/dev/null 2>&1; then
        ok "ffmpeg found on PATH: $(command -v ffmpeg)"
    elif [ "$(uname -s)" = "Linux" ]; then
        ARCH="$(uname -m)"; case "$ARCH" in x86_64|amd64) ARCH=amd64 ;; aarch64|arm64) ARCH=arm64 ;; esac
        URL="https://johnvansickle.com/ffmpeg/releases/ffmpeg-release-${ARCH}-static.tar.xz"
        echo "Downloading ffmpeg ($ARCH static build) ..."
        TMP="$(mktemp -d)"
        mkdir -p ffmpeg
        if (command -v curl >/dev/null 2>&1 && curl -fsSL "$URL" -o "$TMP/ffmpeg.tar.xz") || \
           (command -v wget >/dev/null 2>&1 && wget -qO "$TMP/ffmpeg.tar.xz" "$URL"); then
            tar -xJf "$TMP/ffmpeg.tar.xz" -C "$TMP" --strip-components=1
            cp "$TMP/ffmpeg" "$TMP/ffprobe" ffmpeg/ && chmod +x ffmpeg/ffmpeg ffmpeg/ffprobe
            ok "ffmpeg installed into ./ffmpeg"
        else
            warn "Automatic ffmpeg download failed. Install it with your package manager (e.g. sudo apt install ffmpeg) or put ffmpeg + ffprobe in ./ffmpeg"
        fi
        rm -rf "$TMP"
    else
        warn "No ffmpeg found. Install it (e.g. brew install ffmpeg) or put ffmpeg + ffprobe in ./ffmpeg"
    fi
fi

# ---------------------------------------------------------------- 5. desktop launcher (.desktop, Linux only)
if [ "$NO_DESKTOP" = 0 ] && [ "$(uname -s)" = "Linux" ]; then
    APPS="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
    mkdir -p "$APPS"
    ENTRY="$APPS/archive-studio.desktop"
    cat > "$ENTRY" <<EOF
[Desktop Entry]
Type=Application
Name=Archive Studio
Comment=Video archive clip editor
Exec="$ROOT/archive-studio.sh"
Path=$ROOT
Icon=$ROOT/app/assets/archive_studio.png
Terminal=false
Categories=AudioVideo;Video;
StartupNotify=true
EOF
    chmod +x "$ENTRY"
    for desk in "$HOME/Desktop" "$(xdg-user-dir DESKTOP 2>/dev/null || true)"; do
        if [ -n "$desk" ] && [ -d "$desk" ] && [ "$desk" != "$HOME" ]; then
            cp "$ENTRY" "$desk/archive-studio.desktop" 2>/dev/null && chmod +x "$desk/archive-studio.desktop" 2>/dev/null || true
        fi
    done
    ok "Desktop entry: $ENTRY"
    chmod +x "$ROOT/archive-studio.sh" 2>/dev/null || true
fi

# ---------------------------------------------------------------- 6. self-check
echo
echo "Running self-check ..."
SELFCHECK_OK=1
"$VPY" - <<'PY' || SELFCHECK_OK=0
import importlib, os, sys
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
    avail, msg = bridge.diarization_status()
    print("  [ok]   app engine + bridge | speaker labels:", "available" if avail else "unavailable - " + msg)
    ff = bridge._resolve_ffmpeg(None)
    print("  [ok]   ffmpeg:", ff[0])
except Exception as e:
    ok = False
    print("  [FAIL] app import -", e)
sys.exit(0 if ok else 1)
PY

if [ "$SELFCHECK_OK" != 1 ]; then
    echo "Self-check FAILED - see the [FAIL] lines above." >&2
    exit 1
fi

if [ "$CORE_ONLY" = 0 ]; then
    echo
    if WHO=$("$VPY" -c "from huggingface_hub import HfApi; print(HfApi().whoami().get('name') or '')" 2>/dev/null) && [ -n "$WHO" ]; then
        ok "Hugging Face token stored for account: $WHO"
    else
        warn "Speaker labels need a one-time Hugging Face setup:"
        echo "  1. sign in / sign up at https://huggingface.co and accept the terms on:"
        echo "       https://huggingface.co/pyannote/speaker-diarization-community-1"
        echo "       https://huggingface.co/pyannote/segmentation-3.0"
        echo "       https://huggingface.co/pyannote/embedding"
        echo "  2. create a read token at https://huggingface.co/settings/tokens"
        echo "  3. run:  \"$ROOT/venv/bin/hf\" auth login     (paste the token when prompted)"
        echo "  Without this the app still works; the speaker mode simply stays disabled."
    fi
fi

echo
say "=== Setup complete ==="
echo "Launch:  $ROOT/archive-studio.sh   (or the Archive Studio desktop entry)"
echo "Then :   Create new archive... / Open archive folder... / Import & Download from YouTube etc."
echo
