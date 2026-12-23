"""bridge.py - generic video-archive engine for Archive Studio.

Uses the bundled engine_core.py (fuzzy transcript search, Whisper word alignment, ffmpeg
cutting) and adds treatment-aware cutting, title cards, assembly, loudness, SRT, archive
creation and yt-dlp downloading. Everything ships inside the Archive Studio folder.

The workspace is chosen at runtime: an archive folder (all top-level *.mp4 + optional
Transcripts/ folder) or a single video file. Nothing is hard-coded to one project.
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import functools
import shutil
import subprocess
import sys
import threading
import time
import unicodedata

from PIL import Image, ImageDraw, ImageFont

APP_NAME = "Archive Studio"
_IS_WIN = os.name == "nt"
_IS_MAC = sys.platform == "darwin"
_EXE = ".exe" if _IS_WIN else ""
APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # <app>/app
_APP_PARENT = os.path.dirname(APP_DIR)                                    # <app>
_BUNDLED_FFMPEG = os.path.join(_APP_PARENT, "ffmpeg", "ffmpeg" + _EXE)
_BUNDLED_FFPROBE = os.path.join(_APP_PARENT, "ffmpeg", "ffprobe" + _EXE)
if _IS_WIN:
    CONFIG_DIR = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), APP_NAME)
elif _IS_MAC:
    CONFIG_DIR = os.path.join(os.path.expanduser("~"), "Library", "Application Support", APP_NAME)
else:
    CONFIG_DIR = os.path.join(os.environ.get("XDG_CONFIG_HOME") or
                              os.path.join(os.path.expanduser("~"), ".config"), APP_NAME)
if os.environ.get("ARCHIVE_STUDIO_CONFIG_DIR"):          # lets tests / portable installs redirect it
    CONFIG_DIR = os.environ["ARCHIVE_STUDIO_CONFIG_DIR"]
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")
FONT_DIR = r"C:\Windows\Fonts"
AMBER = (224, 160, 48)

# runtime workspace state (set by set_root)
ROOT: str | None = None
SINGLE: str | None = None
BUILD = CLIPS = STUDIO = CARDS_DIR = PROJECTS = None
FFMPEG = _BUNDLED_FFMPEG
FFPROBE = _BUNDLED_FFPROBE
INDEX = ASR_DIR = WAV_DIR = None
_VIDEOS: list[dict] = []
_TR_LOCK = {"ok": False}

from . import engine_core as core

# CUDA libraries installed by pip into this venv's site-packages (cublas / cudnn / nvrtc) must be
# visible to ctranslate2 (faster-whisper). Windows: prepend the bin dirs to PATH + add_dll_directory.
# Linux: preload them with RTLD_GLOBAL so dlopen finds them without LD_LIBRARY_PATH.
def _setup_cuda_libs():
    import site
    try:
        sps = site.getsitepackages()
    except Exception:  # noqa: BLE001
        sps = [os.path.join(sys.prefix, "Lib", "site-packages")]
    for _sub in ("cublas", "cudnn", "cuda_nvrtc"):
        for _sp in sps:
            for _leaf in ("bin", "lib"):
                _p = os.path.join(_sp, "nvidia", _sub, _leaf)
                if not os.path.isdir(_p):
                    continue
                if _p not in os.environ.get("PATH", ""):
                    os.environ["PATH"] = _p + os.pathsep + os.environ.get("PATH", "")
                if _IS_WIN:
                    try:
                        os.add_dll_directory(_p)
                    except (AttributeError, OSError):
                        pass
                else:
                    import ctypes
                    for _f in sorted(os.listdir(_p)):
                        if ".so" not in _f:
                            continue
                        try:
                            ctypes.CDLL(os.path.join(_p, _f), mode=ctypes.RTLD_GLOBAL)
                        except OSError:
                            pass


if not _IS_MAC:
    _setup_cuda_libs()

_core_models: dict = {}
_models_ready: set = set()


def ensure_model_files(name: str, log=None) -> None:
    """Make sure the Whisper model is in the local cache: use it offline-style, download if missing.

    faster-whisper is always loaded with local_files_only=True so a cached model never touches the
    network; when the model isn't on this PC yet we fetch it once here (unless Hugging Face offline
    mode is on) so selecting a new model or re-transcribing just works instead of failing with
    “LocalEntryNotFoundError”.
    """
    if name in _models_ready:
        return
    log = log or (lambda s: None)
    try:
        inf = next((m for m in model_cache_info()["models"] if m["name"] == name), None)
    except Exception:  # noqa: BLE001
        inf = None
    if inf is not None and not inf["downloaded"]:
        try:
            from huggingface_hub import constants as _hf
            offline = bool(getattr(_hf, "HF_HUB_OFFLINE", False))
        except Exception:  # noqa: BLE001
            offline = False
        if offline:
            raise RuntimeError(
                f"Whisper model “{name}” is not downloaded yet and Hugging Face offline mode is on "
                f"(HF_HUB_OFFLINE). Open Settings → Transcription → “Whisper models on this PC” and press "
                f"“Download / refresh selected model” while online, or pick a model marked downloaded.")
        log(f"Whisper model “{name}” is not on this PC yet — downloading it once "
            f"(about {inf['approx_mb']:,} MB) …")
        try:
            download_model(name, log=log)
        except Exception as e:  # noqa: BLE001
            raise RuntimeError(
                f"Could not download Whisper model “{name}”: {e}. Check your internet connection, or "
                f"download it in Settings → Transcription → “Whisper models on this PC”.") from e
    _models_ready.add(name)


def _get_model(name: str, device: str):
    key = (name, device)
    if key not in _core_models:
        ensure_model_files(name)
        from faster_whisper import WhisperModel
        kw = dict(device=device, compute_type="float16" if device == "cuda" else "int8",
                  local_files_only=True)
        if device != "cuda":
            kw["cpu_threads"] = 8
        try:
            _core_models[key] = WhisperModel(name, **kw)
        except Exception as e:  # noqa: BLE001
            raise RuntimeError(
                f"Could not load Whisper model “{name}” on {device}: {e}. "
                f"If the model is missing, download it in Settings → Transcription → “Whisper models on "
                f"this PC”; if the GPU ran out of memory, try a smaller model or the cpu device.") from e
    return _core_models[key]


core.get_model = _get_model  # lets the UI switch model/device without a restart


# ----------------------------------------------------------------------------- config

# Transcription settings (edited in Settings -> Transcription settings, stored in config.json)
TR_MODELS = ["medium", "small.en", "large-v3", "large-v2", "base.en", "tiny.en"]
TR_DEVICES = ["auto", "cuda", "cpu"]
TR_MODES = [("Text only", "text"), ("Text + speaker labels", "speakers")]


DIAR_DEVICES = ["auto", "cuda", "cpu"]
SPEAKER_COUNTS = [("auto", "Auto (let pyannote decide)"), (1, "1 speaker"), (2, "2 speakers"),
                  (3, "3 speakers"), ("4+", "4 or more speakers — less accurate")]
DL_QUALITIES = ["1080", "720", "480", "best"]
TREAT_CHOICES = [("Auto (pick by orientation)", "auto"),
                 ("A — full frame", "A"), ("B — blur-fill", "B"), ("C — audio over card", "C")]
WHISPER_LANGS = ["", "en", "es", "fr", "de", "it", "pt", "nl", "ru", "uk", "pl", "tr", "ar", "hi", "zh", "ja", "ko"]
CARD_STYLES = ["Title card", "Quote beat", "What follows tile"]

# every user preference lives here; Settings dialog edits these, stored in config.json
SETTINGS_DEFAULTS = {
    # transcription
    "whisper_model": "medium", "whisper_device": "auto", "transcribe_mode": "speakers",
    "whisper_lang": "", "whisper_prompt": "", "diar_device": "auto",
    "keep_speakers": True, "corrections": [],
    # VAD (voice activity detection) - skips silence before Whisper sees the audio
    "vad_filter": True, "vad_threshold": 0.5, "vad_min_speech_ms": 250,
    "vad_min_silence_ms": 2000, "vad_speech_pad_ms": 400, "vad_max_speech_s": 0.0,
    # import & download
    "dl_quality": "1080", "dl_max": 0, "dl_playlist": True, "dl_subs": True, "auto_transcribe": False,
    "dl_tabs": ["videos"],
    # editing defaults
    "edit_treat": "auto", "edit_flip": False, "edit_add_timeline": True, "verify_clips": True,
    # phrase hunt over cached channel videos: wide window around the phrase, drop the full video afterwards
    "hunt_before_s": 20.0, "hunt_after_s": 30.0, "hunt_delete_video": True,
    # title cards
    "card_style": 0, "card_seconds": 4.0,
    # timeline & export
    "tl_norm": True, "tl_lufs": -14.0, "tl_srt": True, "tl_reenc": False,
    "tl_target_min": 20.0, "tl_out_name": "studio_cut",
    # behaviour & paths
    "keep_vtt": False, "reopen_last": True, "confirm_overwrite": True,
    "confirm_retranscribe": True, "show_task_log": True, "new_archive_parent": "",
}


_OVERRIDE: dict = {}


def settings() -> dict:
    """All user settings with defaults + type/choice coercion (plus a temporary job override)."""
    cfg = load_config()
    if _OVERRIDE:
        cfg = {**cfg, **_OVERRIDE}
    out: dict = {}
    for k, dv in SETTINGS_DEFAULTS.items():
        v = cfg.get(k, dv)
        try:
            if isinstance(dv, bool):
                v = bool(v)
            elif isinstance(dv, int):
                v = int(v)
            elif isinstance(dv, float):
                v = float(v)
            elif isinstance(dv, list):
                v = list(v) if isinstance(v, (list, tuple)) else list(dv)
            elif isinstance(dv, str):
                v = "" if v is None else str(v)
        except (TypeError, ValueError):
            v = dv
        out[k] = v
    if out["whisper_model"] not in TR_MODELS:
        out["whisper_model"] = "medium"
    if out["whisper_device"] not in TR_DEVICES:
        out["whisper_device"] = "auto"
    if out["transcribe_mode"] not in ("text", "speakers"):
        out["transcribe_mode"] = "speakers"
    if out["diar_device"] not in DIAR_DEVICES:
        out["diar_device"] = "auto"
    if out["dl_quality"] not in DL_QUALITIES:
        out["dl_quality"] = "1080"
    if out["edit_treat"] not in ("auto", "A", "B", "C"):
        out["edit_treat"] = "auto"
    if out["whisper_lang"] not in WHISPER_LANGS:
        out["whisper_lang"] = ""
    if not (0 <= out["card_style"] <= 2):
        out["card_style"] = 0
    out["vad_threshold"] = min(0.95, max(0.05, out["vad_threshold"]))
    out["vad_min_speech_ms"] = min(5000, max(0, out["vad_min_speech_ms"]))
    out["vad_min_silence_ms"] = min(15000, max(0, out["vad_min_silence_ms"]))
    out["vad_speech_pad_ms"] = min(2000, max(0, out["vad_speech_pad_ms"]))
    out["vad_max_speech_s"] = min(300.0, max(0.0, out["vad_max_speech_s"]))
    out["corrections"] = [[str(p[0]), str(p[1])] for p in out["corrections"]
                      if isinstance(p, (list, tuple)) and len(p) == 2 and str(p[0]).strip()]
    out["dl_tabs"] = [t for t in out["dl_tabs"] if t in YT_CHANNEL_TABS] or ["videos"]
    out["hunt_before_s"] = min(600.0, max(0.0, out["hunt_before_s"]))
    out["hunt_after_s"] = min(600.0, max(0.0, out["hunt_after_s"]))
    return out


@contextlib.contextmanager
def settings_override(updates: dict):
    """Temporarily override settings for one job (in memory only - config.json is untouched)."""
    global _OVERRIDE
    prev = _OVERRIDE
    _OVERRIDE = {**(prev or {}), **updates}
    try:
        yield
    finally:
        _OVERRIDE = prev


def save_settings(updates: dict):
    """Persist any subset of SETTINGS_DEFAULTS keys into config.json (values coerced to their type)."""
    cfg = load_config()
    for k, v in updates.items():
        if k not in SETTINGS_DEFAULTS:
            continue
        dv = SETTINGS_DEFAULTS[k]
        try:
            if isinstance(dv, bool):
                v = bool(v)
            elif isinstance(dv, int):
                v = int(v)
            elif isinstance(dv, float):
                v = float(v)
            elif isinstance(dv, list):
                v = [list(x) if isinstance(x, (list, tuple)) else x for x in v] \
                    if isinstance(v, (list, tuple)) else list(dv)
            elif isinstance(dv, str):
                v = "" if v is None else str(v)
        except (TypeError, ValueError):
            continue
        cfg[k] = v
    save_config(cfg)


def tr_settings() -> dict:
    """Current transcription options: {'model', 'device', 'mode'} (mode is 'text' or 'speakers')."""
    s = settings()
    return {"model": s["whisper_model"], "device": s["whisper_device"], "mode": s["transcribe_mode"]}


def save_tr_settings(model: str | None = None, device: str | None = None, mode: str | None = None):
    up = {}
    if model is not None:
        up["whisper_model"] = model
    if device is not None:
        up["whisper_device"] = device
    if mode is not None:
        up["transcribe_mode"] = mode
    save_settings(up)


def resolve_treatment(treatment: str | None = None, probe_info: dict | None = None) -> str:
    """'auto'/'None' -> the Edit-defaults setting -> by orientation (portrait gets blur-fill)."""
    t = treatment or "auto"
    if t == "auto":
        t = settings()["edit_treat"]
    if t == "auto":
        pr = probe_info or {}
        t = "B" if (pr.get("h") or 0) > (pr.get("w") or 0) else "A"
    return t if t in ("A", "B", "C") else "A"


_CUDA_INFO: dict | None = None


def cuda_info() -> dict:
    """{'available', 'name', 'error'} — cached; imports torch once."""
    global _CUDA_INFO
    if _CUDA_INFO is None:
        try:
            import torch
            if torch.cuda.is_available():
                _CUDA_INFO = {"available": True, "name": torch.cuda.get_device_name(0), "error": None}
            else:
                _CUDA_INFO = {"available": False, "name": None, "error": "no CUDA device found"}
        except Exception as e:  # noqa: BLE001
            _CUDA_INFO = {"available": False, "name": None, "error": str(e)}
    return _CUDA_INFO


def resolve_device(device: str | None) -> str:
    """'auto' -> cuda when usable, else cpu. An explicit 'cuda' falls back to cpu if unavailable."""
    d = (device or "auto").lower()
    if d == "cpu":
        return "cpu"
    return "cuda" if cuda_info()["available"] else "cpu"


# --- word / name corrections --------------------------------------------------------------
def corrections() -> list[tuple[str, str]]:
    """User find → replace pairs applied to transcripts (timings unchanged)."""
    return [(a, b) for a, b in settings()["corrections"] if a]


def apply_corrections(text: str) -> str:
    for a, b in corrections():
        if a:
            text = re.sub(re.escape(a), lambda _m, to=b: to, text)
    return text


def _effective_prompt() -> str:
    """Whisper initial prompt: the Prompt setting + correction targets as vocabulary hints."""
    p = settings()["whisper_prompt"].strip()
    terms: list[str] = []
    for _a, b in corrections():
        b = (b or "").strip()
        if b and b not in terms and b.lower() not in p.lower():
            terms.append(b)
    return (p + " " + ", ".join(terms)).strip()


def vad_signature() -> dict | None:
    """Current VAD settings as a JSON-safe dict, or None when the VAD filter is off."""
    s = settings()
    if not s["vad_filter"]:
        return None
    return {"filter": True, "threshold": round(float(s["vad_threshold"]), 3),
            "min_speech_ms": int(s["vad_min_speech_ms"]),
            "min_silence_ms": int(s["vad_min_silence_ms"]),
            "pad_ms": int(s["vad_speech_pad_ms"]),
            "max_speech_s": float(s["vad_max_speech_s"])}


def _vad_params(sig: dict | None) -> dict | None:
    """faster-whisper vad_parameters for a signature (max_speech_s 0 means no limit)."""
    if not sig:
        return None
    return {"threshold": sig["threshold"],
            "min_speech_duration_ms": sig["min_speech_ms"],
            "min_silence_duration_ms": sig["min_silence_ms"],
            "speech_pad_ms": sig["pad_ms"],
            "max_speech_duration_s": float(sig["max_speech_s"]) if sig["max_speech_s"] > 0 else float("inf")}


# --- Whisper model cache ------------------------------------------------------------------
MODEL_APPROX_MB = {"tiny.en": 75, "base.en": 145, "small.en": 480, "medium": 1530,
                   "large-v2": 3090, "large-v3": 3090}


def _hf_cache_dir() -> str:
    try:
        from huggingface_hub.constants import HF_HUB_CACHE
        return HF_HUB_CACHE
    except Exception:  # noqa: BLE001
        return os.path.join(os.path.expanduser("~"), ".cache", "huggingface", "hub")


def model_cache_info() -> dict:
    """Per-model local cache status + sizes, plus free disk space where models are stored."""
    cache = _hf_cache_dir()
    models, used = [], 0
    for name in TR_MODELS:
        repo = os.path.join(cache, "models--Systran--faster-whisper-" + name)
        size, ok = 0, False
        if os.path.isdir(repo):
            for root, _dirs, files in os.walk(repo):
                for f in files:
                    p = os.path.join(root, f)
                    try:
                        size += os.path.getsize(p)
                    except OSError:
                        pass
                    if f.endswith(".bin") and "snapshots" in root:
                        ok = True
            if ok:
                used += size
        models.append({"name": name, "downloaded": ok, "bytes": size if ok else 0,
                       "approx_mb": MODEL_APPROX_MB.get(name, 0)})
    free = total = None
    try:
        os.makedirs(cache, exist_ok=True)
        du = shutil.disk_usage(cache)
        free, total = du.free, du.total
    except OSError:
        pass
    return {"cache_dir": cache, "models": models, "used_bytes": used,
            "disk_free": free, "disk_total": total}


def download_model(name: str, log=None) -> dict:
    """Fetch a faster-whisper model into the local cache (needs internet)."""
    log = log or (lambda s: None)
    if name not in TR_MODELS:
        raise ValueError("Unknown Whisper model: " + str(name))
    log(f"Downloading Whisper model {name} …")
    from faster_whisper.utils import download_model as _dl
    path = _dl(name)
    log(f"Model {name} ready: {path}")
    inf = next(m for m in model_cache_info()["models"] if m["name"] == name)
    return {"name": name, "path": path, "bytes": inf["bytes"]}


# --- cancelling a transcription / diarization batch ---------------------------------------
class Cancelled(Exception):
    """Raised inside a batch job when the user pressed Stop."""


_CANCEL = threading.Event()


def cancel_transcription():
    _CANCEL.set()


def transcription_cancelled() -> bool:
    return _CANCEL.is_set()


def clear_transcription_cancel():
    _CANCEL.clear()


def _diar_kwargs(num_speakers) -> tuple[dict, object]:
    """Turn a SPEAKER_COUNTS choice into pyannote kwargs: auto | 1 | 2 | 3 | '4+' (min 4)."""
    nsp = num_speakers
    if isinstance(nsp, str):
        s = nsp.strip().lower()
        if s in ("", "auto", "none"):
            return {}, "auto"
        if s.startswith("4"):
            return {"min_speakers": 4}, "4+"
        nsp = int(s) if s.isdigit() else None
    if isinstance(nsp, int) and nsp >= 1:
        if nsp >= 4:
            return {"min_speakers": 4}, "4+"
        return {"num_speakers": nsp}, nsp
    return {}, "auto"


def load_config() -> dict:
    try:
        with open(CONFIG_PATH, encoding="utf-8") as fh:
            return json.load(fh) or {}
    except Exception:
        return {}


def save_config(cfg: dict):
    os.makedirs(CONFIG_DIR, exist_ok=True)
    with open(CONFIG_PATH, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, indent=1)


def last_target() -> dict | None:
    cfg = load_config()
    root, single = cfg.get("root"), cfg.get("single")
    if single and os.path.exists(single):
        return {"root": os.path.dirname(single), "single": single}
    if root and os.path.isdir(root):
        return {"root": root, "single": None}
    for r in cfg.get("recent", []):
        if isinstance(r, str) and os.path.isdir(r):
            return {"root": r, "single": None}
    return None


def recent_folders() -> list[str]:
    return [r for r in load_config().get("recent", []) if isinstance(r, str) and os.path.isdir(r)]


def _resolve_ffmpeg(root: str | None) -> tuple[str, str]:
    cfg = load_config()
    exe = _EXE
    candidates = []
    if cfg.get("ffmpeg") and os.path.exists(cfg["ffmpeg"]):
        d = os.path.dirname(cfg["ffmpeg"])
        candidates.append((cfg["ffmpeg"], os.path.join(d, "ffprobe" + exe)))
    candidates.insert(1, (_BUNDLED_FFMPEG, _BUNDLED_FFPROBE))   # the app's own bundled ffmpeg
    if root:
        candidates.append((os.path.join(root, "tools", "ffmpeg", "ffmpeg" + exe),
                           os.path.join(root, "tools", "ffmpeg", "ffprobe" + exe)))
    w = shutil.which("ffmpeg")
    if w:
        candidates.append((w, shutil.which("ffprobe") or
                           os.path.join(os.path.dirname(w), "ffprobe" + exe)))
    for f, p in candidates:
        if os.path.exists(f) and os.path.exists(p):
            return f, p
    raise RuntimeError("ffmpeg/ffprobe not found. Put ffmpeg" + exe + " and ffprobe" + exe +
                       " in the app's ffmpeg folder (next to the app), or set 'ffmpeg' in " + CONFIG_PATH)


def open_folder(path: str | None):
    """Show a folder in the OS file manager (Explorer / Finder / xdg-open)."""
    if not path or not os.path.isdir(path):
        return
    try:
        if _IS_WIN:
            os.startfile(path)  # type: ignore[attr-defined]
        elif _IS_MAC:
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:  # noqa: BLE001
        pass


# ----------------------------------------------------------------------------- workspace

def set_root(root: str, single: str | None = None, log=None) -> None:
    """Point the app at an archive folder or a single video file."""
    global ROOT, SINGLE, BUILD, CLIPS, STUDIO, CARDS_DIR, PROJECTS, FFMPEG, FFPROBE, INDEX, ASR_DIR, WAV_DIR
    global _VIDEOS
    root = os.path.abspath(root)
    if not os.path.isdir(root):
        raise RuntimeError(f"Folder not found: {root}")
    if single:
        single = os.path.abspath(single)
        if not os.path.exists(single):
            raise RuntimeError(f"Video not found: {single}")
    ROOT, SINGLE = root, single
    BUILD = os.path.join(root, "build")
    CLIPS = os.path.join(BUILD, "clips")
    STUDIO = os.path.join(BUILD, "studio")
    CARDS_DIR = os.path.join(STUDIO, "cards")
    PROJECTS = os.path.join(STUDIO, "projects")
    INDEX = os.path.join(STUDIO, "index")
    ASR_DIR = os.path.join(INDEX, "asr")
    WAV_DIR = os.path.join(INDEX, "wav16k")
    for d in (BUILD, CLIPS, STUDIO, CARDS_DIR, PROJECTS, INDEX, ASR_DIR, WAV_DIR):
        os.makedirs(d, exist_ok=True)
    FFMPEG, FFPROBE = _resolve_ffmpeg(root)

    # patch the shared engine so its search/locate/verify work against this workspace
    core.ROOT = root
    core.TR = os.path.join(root, "Transcripts")
    core.BUILD = BUILD
    core.CLIPS = CLIPS
    core.FFMPEG = FFMPEG
    core.FFPROBE = FFPROBE
    core.INDEX = INDEX
    core.ASR_DIR = ASR_DIR
    core.WAV_DIR = WAV_DIR
    core.DUR_CACHE = os.path.join(STUDIO, "durations.json")
    core._durs = read_json(core.DUR_CACHE, {}) or {}
    core.video_list = video_list

    _VIDEOS = scan_videos()
    cfg = load_config()
    recent = [r for r in cfg.get("recent", []) if isinstance(r, str) and os.path.isdir(r) and r != root]
    cfg["recent"] = ([root] + recent)[:8]
    cfg.update({"root": root, "single": single or ""})
    save_config(cfg)
    if log:
        log(f"Workspace: {root}  ({'single video: ' + os.path.basename(single) if single else str(len(_VIDEOS)) + ' video(s)'})")


def workspace_label() -> str:
    if not ROOT:
        return "no folder open"
    if SINGLE:
        return os.path.basename(SINGLE)
    return os.path.basename(ROOT.rstrip("\\/")) or ROOT


def default_slug() -> str:
    """Bottom slug on title cards: derived from the opened folder, never hard-coded."""
    if not ROOT:
        return ""
    return (os.path.basename(ROOT.rstrip("\\/")) or "").upper()[:40]


_NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _hidden() -> dict:
    """Keep console windows from flashing when the GUI runs under pythonw."""
    return {"creationflags": _NO_WIN} if os.name == "nt" else {}


def run(cmd: list[str], log=None, check: bool = True, cwd=None) -> subprocess.CompletedProcess:
    if log:
        log("$ " + " ".join(os.path.basename(c) if i == 0 else c for i, c in enumerate(cmd))[:200])
    p = subprocess.run(cmd, capture_output=True, text=True, cwd=cwd, stdin=subprocess.DEVNULL,
                       encoding="utf-8", errors="replace", **_hidden())
    if p.returncode != 0 and check:
        err = (p.stderr or p.stdout or "").strip()[-800:]
        raise RuntimeError(f"command failed ({p.returncode}): {err}")
    return p


def slug(s: str, n: int = 60) -> str:
    return re.sub(r"[^a-z0-9]+", "_", (s or "").lower())[:n].strip("_")


def probe(path: str) -> dict:
    out = subprocess.run([FFPROBE, "-v", "error", "-print_format", "json", "-show_format",
                          "-show_streams", path], capture_output=True, text=True,
                         encoding="utf-8", errors="replace", **_hidden()).stdout
    j = json.loads(out)
    v = next((s for s in j.get("streams", []) if s.get("codec_type") == "video"), {})
    a = next((s for s in j.get("streams", []) if s.get("codec_type") == "audio"), {})
    num, den = (v.get("r_frame_rate") or "0/1").split("/")
    try:
        fps = round(float(num) / float(den or 1), 2)
    except Exception:
        fps = 0.0
    ct = (j.get("format", {}).get("tags", {}) or {}).get("creation_time")
    return {"path": path, "dur": round(float(j["format"]["duration"]), 2),
            "w": v.get("width"), "h": v.get("height"), "fps": fps,
            "vcodec": v.get("codec_name"), "acodec": a.get("codec_name"),
            "creation_time": ct}


def fmt_time(t: float | None) -> str:
    if t is None:
        return "--:--"
    t = max(0.0, float(t))
    m, s = divmod(t, 60)
    if m >= 60:
        h, m = divmod(int(m), 60)
        return f"{h}:{int(m):02d}:{int(s):02d}"
    return f"{int(m)}:{int(s):02d}"


def fmt_tc(t: float | None) -> str:
    """mm:ss.cc"""
    if t is None:
        return "--:--.--"
    t = max(0.0, float(t))
    m, s = divmod(t, 60)
    return f"{int(m)}:{s:05.2f}"


def read_json(path: str, default=None):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return default


def write_json(path: str, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=1, ensure_ascii=False)


# ----------------------------------------------------------------------------- video index

def _transcript_dirs(root: str) -> list[str]:
    out = []
    try:
        for d in os.listdir(root):
            if d.lower() in ("transcripts", "transcript", "text", "subtitles") and os.path.isdir(os.path.join(root, d)):
                out.append(os.path.join(root, d))
    except OSError:
        pass
    return out


def _norm_key(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "", s)


def _find_transcript(mp4: str, tr_maps: list[dict]) -> str | None:
    stem = os.path.splitext(os.path.basename(mp4))[0]
    for m in tr_maps:
        for key in (stem.lower(), _norm_key(stem)):
            if key in m and os.path.exists(m[key]):
                return m[key]
    return None


def scan_videos() -> list[dict]:
    """Index top-level videos of the workspace (or the single opened file)."""
    if not ROOT:
        return []
    cache_path = os.path.join(STUDIO, "videos.json") if STUDIO else None
    cache = read_json(cache_path, {}) if cache_path else {}
    old = {v["mp4"]: v for v in (_VIDEOS or [])}

    if SINGLE:
        mp4s = [SINGLE]
    else:
        mp4s = []
        try:
            for f in sorted(os.listdir(ROOT)):
                if f.lower().endswith((".mp4", ".mov", ".mkv", ".webm", ".m4v")) and not f.startswith("_"):
                    p = os.path.join(ROOT, f)
                    if os.path.isfile(p):
                        mp4s.append(p)
        except OSError:
            mp4s = []

    tr_maps = []
    # explicit order.json (mp4 -> txt) if the archive provides one
    for cand in (os.path.join(ROOT, "tools", "index", "order.json"), os.path.join(ROOT, "order.json")):
        od = read_json(cand)
        if isinstance(od, list):
            m: dict = {}
            for row in od:
                try:
                    mp4n, txtn = row[1], row[2]
                except Exception:
                    continue
                if txtn:
                    for td in _transcript_dirs(ROOT):
                        tp = os.path.join(td, txtn)
                        if os.path.exists(tp):
                            for key in {os.path.splitext(mp4n)[0].lower(), _norm_key(os.path.splitext(mp4n)[0]),
                                        os.path.splitext(mp4n)[0].lower() + ".mp4", _norm_key(mp4n)}:
                                m[key] = tp
            if m:
                tr_maps.append(m)
    for td in _transcript_dirs(ROOT):
        m = {}
        try:
            for f in os.listdir(td):
                if f.lower().endswith((".txt", ".srt", ".md")):
                    st = os.path.splitext(f)[0]
                    m.setdefault(st.lower(), os.path.join(td, f))
                    m.setdefault(_norm_key(st), os.path.join(td, f))
        except OSError:
            pass
        tr_maps.append(m)
    # transcripts sitting next to the videos
    m = {}
    for p in mp4s:
        st = os.path.splitext(os.path.basename(p))[0]
        for ext in (".txt", ".srt"):
            tp = os.path.join(ROOT, st + ext)
            if os.path.exists(tp) and st not in m:
                m[st.lower()] = tp
    tr_maps.append(m)

    out = []
    for i, p in enumerate(mp4s):
        try:
            mt = os.path.getmtime(p)
        except OSError:
            mt = 0
        hit = cache.get(p) if isinstance(cache.get(p), dict) else None
        if hit and abs(hit.get("mtime", 0) - mt) < 1e-3 and "probe" in hit:
            pr = hit["probe"]
        else:
            try:
                pr = probe(p)
            except Exception as e:  # noqa: BLE001
                pr = {"error": str(e), "dur": 0}
        date = (pr.get("creation_time") or "")[:10]
        if not date:
            date = time.strftime("%Y-%m-%d", time.localtime(mt))
        txt = _find_transcript(p, tr_maps)
        title = os.path.splitext(os.path.basename(p))[0]
        out.append({"id": i, "date": date, "title": title, "mp4": p, "txt": txt,
                    "probe": pr, "has_transcript": bool(txt)})
        cache[p] = {"mtime": mt, "probe": pr}
    if cache_path:
        write_json(cache_path, cache)
    return out


def rescan():
    global _VIDEOS
    _VIDEOS = scan_videos()
    return _VIDEOS


def all_videos() -> list[dict]:
    return _VIDEOS


def video_list() -> list[dict]:
    """Videos that have a usable transcript (what the shared engine searches)."""
    return [v for v in _VIDEOS if v.get("txt") and os.path.exists(v["txt"])]


def read_transcript(v: dict) -> str:
    if not v.get("txt"):
        return ""
    try:
        return open(v["txt"], encoding="utf-8", errors="replace").read()
    except Exception:
        return ""


def search_transcripts(phrase: str) -> list[dict]:
    if not video_list():
        return []
    words = core.norm_words(phrase)
    if len(words) < 2:
        # the engine's prefilter needs 2+ tokens; short queries are answered by plain substring search
        out = []
        needle = (phrase or "").strip().lower()
        if needle:
            for v in video_list():
                text = read_transcript(v)
                low = text.lower()
                pos = low.find(needle)
                if pos >= 0:
                    out.append({**v, "ratio": 1.0, "char": pos, "frac": round(pos / max(1, len(text)), 4),
                                "excerpt": text[max(0, pos - 60): pos + 220]})
        out.sort(key=lambda h: -h["ratio"])
        return out
    hits = core.find_in_transcript(phrase)
    out = []
    for h in hits:
        v = h["video"]
        out.append({**v, "ratio": h["ratio"], "char": h["char"], "frac": h["frac"],
                    "excerpt": h["excerpt"]})
    return out


# ----------------------------------------------------------------------------- ASR / transcripts

def _write_transcript_from_words(v: dict, words: list[dict]) -> str:
    """Create a plain-text transcript next to the archive's transcripts when one is missing."""
    td = _transcript_dirs(ROOT)
    out_dir = td[0] if td else os.path.join(ROOT, "Transcripts")
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, os.path.splitext(os.path.basename(v["mp4"]))[0] + ".txt")
    text = "".join(w["w"] for w in words).strip()
    text = apply_corrections(re.sub(r"\s+", " ", text))
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text + "\n")
    v["txt"] = path
    v["has_transcript"] = True
    return path


def transcribe_video(v: dict, model: str = "medium", device: str = "cuda", log=None,
                     write_txt: bool = True, force: bool = False) -> list[dict]:
    """Full word-level transcription (cached); writes a .txt transcript if the video has none.

    write_txt=False stops before writing a plain transcript - used when speaker labelling will
    write the transcript directly, so no speaker-less copy is ever created (or backed up).
    force=True ignores the cached Whisper words and the existing transcript (which is backed up
    once as <name>.orig.txt) and redoes the ASR with the current settings.
    With keep_speakers on, a video that already has speaker labels keeps them: the saved speaker
    turns are re-aligned to the new words instead of writing a plain transcript.
    """
    log = log or (lambda s: None)
    if _CANCEL.is_set():
        raise Cancelled("stopped")
    device = resolve_device(device)
    st = settings()
    lang = st["whisper_lang"]
    prompt = _effective_prompt()                 # Prompt setting + correction targets as vocabulary
    vsig = vad_signature()
    tag = slug(v["title"], 48)
    stem = _full_cache_name(tag)
    cache = os.path.join(ASR_DIR, stem + ".json")
    if os.path.exists(cache) and not force:
        words = read_json(cache, []) or []
    else:
        log(f"Transcribing full audio: {v['title'][:60]} …" + ("  (ignoring cached words)" if force else "")
            + ("  [VAD on]" if vsig else ""))
        wav = os.path.join(WAV_DIR, stem + ".wav")
        core._extract(v["mp4"], wav)
        ensure_model_files(model, log=log)           # fetch the model once if it isn't on this PC yet
        words = core._transcribe_wav(wav, 0.0, model, device, language=lang, prompt=prompt or None,
                                     vad_filter=bool(vsig), vad_params=_vad_params(vsig))
        try:
            os.remove(wav)
        except OSError:
            pass
        write_json(cache, words)
    corr = [list(p) for p in corrections()]
    asr = {"model": model, "language": lang, "prompt": st["whisper_prompt"],
           "corrections": corr, "vad": vsig, "speakers": False}
    if write_txt and (force or not v.get("txt") or not os.path.exists(v["txt"])):
        sp = speaker_summary(v)
        if sp and sp.get("turns") and st["keep_speakers"]:
            # keep the existing speaker labels: re-align the saved turns to the (new) words
            dur = float((v.get("probe") or {}).get("dur") or 0.0) or (words[-1]["e"] if words else 0.0)
            meta, segs, nsegs = _label_with_turns(v, words, sp["turns"], dur, model,
                                                  num_speakers=sp.get("num_speakers"), log=log)
            log(f"Transcript written with speaker labels kept ({len(meta['speakers'])} speaker(s), "
                f"{nsegs} paragraphs).")
            return words
        if force and v.get("txt") and os.path.exists(v["txt"]):
            bak = os.path.splitext(v["txt"])[0] + ".orig.txt"
            if not os.path.exists(bak):
                shutil.copy2(v["txt"], bak)                    # keep the previous transcript once
        if force and sp:
            try:
                os.remove(_speakers_path(v))                   # labels dropped (keep_speakers is off)
                log("Existing speaker labels removed (keep speaker labels is off in Settings → Transcription).")
            except OSError:
                pass
        p = _write_transcript_from_words(v, words)
        save_segments(v, _paragraphs_from_words(words), asr=asr)   # timings + which settings made it
        log(f"Transcript written: {p}")
    elif write_txt and v.get("txt") and os.path.exists(v["txt"]) \
            and not os.path.exists(_segments_path(v)) and not os.path.exists(_speakers_path(v)):
        # transcript made before timings were stored: add them if it matches this ASR output
        segs = _paragraphs_from_words(words)
        asr_text = re.sub(r"\s+", " ", " ".join(s_["text"] for s_ in segs)).strip()
        try:
            existing = re.sub(r"\s+", " ", open(v["txt"], encoding="utf-8", errors="replace").read()).strip()
        except OSError:
            existing = ""
        if existing and asr_text and (existing == asr_text or existing[:400] == asr_text[:400]):
            save_segments(v, segs, asr=asr)
            log("Transcript timings saved (click a paragraph to jump the video).")
    return words


def locate_phrase(phrase: str, hint: str | None = None, model: str = "medium",
                  device: str = "cuda", log=None) -> list[dict]:
    """Transcript match -> word-accurate locate. Falls back to full ASR when no transcript exists."""
    log = log or (lambda s: None)
    device = resolve_device(device)
    hits = core.find_in_transcript(phrase) if video_list() else []
    if hint:
        h = hint.lower()
        hits = [x for x in hits if h in x["video"]["title"].lower()]
    if hits:
        return core.locate(phrase, hint or None, model, device)

    # ---- fallback: videos without a transcript (single-video mode always lands here)
    pool = [v for v in _VIDEOS if not v.get("has_transcript")]
    if hint:
        pool = [v for v in pool if hint.lower() in v["title"].lower()]
    if SINGLE:
        pool = [v for v in _VIDEOS if v["mp4"] == SINGLE] or pool[:1]
    pool = pool[:5]
    if not pool:
        return []
    out = []
    for v in pool:
        words = transcribe_video(v, model, device, log)
        a = core.align(phrase, words)
        if a is None:
            log(f"No alignment in {v['title'][:50]}")
            continue
        out.append(_result_from_align(v, words, a, phrase, 0.0))
    return out


def _result_from_align(v: dict, words: list[dict], a: dict, phrase: str, tr_ratio: float) -> dict:
    """Sentence-boundary expansion, mirroring core.locate."""
    i0, i1 = a["i0"], a["i1"]
    MAX_BACK, MAX_FWD = 3.5, 12.0
    while i0 > 0 and words[i0]["s"] - words[i0 - 1]["e"] < 0.9 \
            and words[i0 - 1]["w"].strip()[-1:] not in ".!?" \
            and words[i1]["e"] - words[i0 - 1]["s"] <= MAX_BACK + MAX_FWD:
        i0 -= 1
    while i1 < len(words) - 1 and words[i1 + 1]["s"] - words[i1]["e"] < 0.9 \
            and words[i1]["w"].strip()[-1:] not in ".!?" \
            and words[i1 + 1]["e"] - words[i0]["s"] <= MAX_BACK + MAX_FWD:
        i1 += 1
    return {"video_id": v["id"], "title": v["title"], "date": v["date"], "mp4": v["mp4"],
            "score": a["score"], "t0": max(0.0, words[i0]["s"] - 0.18), "t1": words[i1]["e"] + 0.45,
            "tr_ratio": tr_ratio, "text": "".join(w["w"] for w in words[i0:i1 + 1]).strip(),
            "words": words[i0:i1 + 1]}


# ----------------------------------------------------------------------------- cutting

def _video_chain(blur_fill: bool, target: str, flip: bool, fade: bool, dur: float) -> str:
    W, H = target.split("x")
    pre = "hflip,vflip," if flip else ""
    vf = ""
    if fade:
        vf = f",fade=t=in:st=0:d=0.06,fade=t=out:st={max(0.0, dur - 0.06):.2f}:d=0.06"
    if blur_fill:
        return (f"[0:v]{pre}scale={target}:force_original_aspect_ratio=increase,crop={W}:{H},"
                f"boxblur=40:2,eq=brightness=-0.25[bg];"
                f"[0:v]{pre}scale={target}:force_original_aspect_ratio=decrease[fg];"
                f"[bg][fg]overlay=(W-w)/2:(H-h)/2{vf}[v]")
    return (f"[0:v]{pre}scale={target}:force_original_aspect_ratio=decrease,"
            f"pad={W}:{H}:({W}-iw)/2:({H}-ih)/2:color=black,setsar=1{vf}[v]")


def cut_clip(mp4: str, t0: float, t1: float, out: str, blur_fill: bool = False,
             target: str = "1920x1080", flip: bool = False, loudnorm: bool = True,
             log=None) -> str:
    """Re-encode a range to 1080p/30 x264 crf18 + AAC 48k stereo (same recipe as core.cut)."""
    dur = max(0.05, t1 - t0)
    af = (f"afade=t=in:st=0:d=0.05,afade=t=out:st={max(0.0, dur - 0.05):.2f}:d=0.05,"
          "loudnorm=I=-16:TP=-1.5:LRA=11") if loudnorm else \
         f"afade=t=in:st=0:d=0.05,afade=t=out:st={max(0.0, dur - 0.05):.2f}:d=0.05"
    fc = _video_chain(blur_fill, target, flip, True, dur) + f";[0:a]{af}[a]"
    cmd = [FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-ss", f"{t0:.3f}", "-i", mp4,
           "-t", f"{dur:.3f}", "-filter_complex", fc, "-map", "[v]", "-map", "[a]",
           "-c:v", "libx264", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p", "-r", "30",
           "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2", "-movflags", "+faststart", out]
    run(cmd, log=log)
    return out


def make_cues(words: list[dict], t0: float) -> list[dict]:
    """Group word-level ASR (absolute times) into caption cues relative to the clip start."""
    cues, cur, start = [], [], None
    for w in words:
        txt = w["w"].strip()
        if not txt:
            continue
        if start is None:
            start = w["s"]
        if cur and (w["s"] - cur[-1]["e"] > 0.65 or (w["e"] - start) > 7.0):
            cues.append({"a": round(max(0.0, start - t0), 2), "b": round(cur[-1]["e"] - t0, 2),
                         "t": " ".join(x["w"].strip() for x in cur)})
            cur, start = [], w["s"]
        cur.append(w)
        if txt[-1:] in ".?!…" and (w["e"] - start) >= 1.2:
            cues.append({"a": round(max(0.0, start - t0), 2), "b": round(w["e"] - t0, 2),
                         "t": " ".join(x["w"].strip() for x in cur)})
            cur, start = [], None
    if cur:
        cues.append({"a": round(max(0.0, start - t0), 2), "b": round(cur[-1]["e"] - t0, 2),
                     "t": " ".join(x["w"].strip() for x in cur)})
    return [c for c in cues if c["t"]]


def clip_path(name: str) -> str:
    return os.path.join(CLIPS, os.path.splitext(os.path.basename(name))[0] + ".mp4")


def _sidecar(clip_mp4: str) -> str:
    return os.path.splitext(clip_mp4)[0] + ".json"


def _next_order(name: str) -> int:
    m = re.match(r"(\d+)", os.path.basename(name))
    return int(m.group(1)) if m else 0


def cut_phrase_clip(phrase: str, name: str, hint: str | None = None, treatment: str | None = "auto",
                    model: str = "medium", device: str = "cuda", flip: bool = False,
                    candidates: list[dict] | None = None, chosen: int = 0,
                    verify: bool = True, log=None) -> dict:
    """Locate -> cut -> verify -> sidecar. `candidates` lets the UI reuse prior locate results.

    treatment "auto"/None resolves from Settings (edit_treat), then the source orientation.
    verify=False skips the ASR round-trip (Settings -> Behaviour -> verify clips after cut).
    """
    log = log or (lambda s: None)
    if candidates is None:
        log(f"Searching for “{phrase}”…")
        candidates = locate_phrase(phrase, hint, model, device, log)
    if not candidates:
        raise RuntimeError(f"No match for “{phrase}”" + (f" in videos matching “{hint}”" if hint else ""))
    device = resolve_device(device)
    r = candidates[chosen]
    if treatment in (None, "auto"):
        treatment = resolve_treatment(None, probe(r["mp4"]))
    out = clip_path(name)
    dur = r["t1"] - r["t0"]
    log(f"Cutting {os.path.basename(out)}  [{fmt_tc(r['t0'])} – {fmt_tc(r['t1'])}]  {dur:.1f}s  "
        f"source: {r['title'][:60]}  (score {r['score']})")
    if treatment == "C":
        _cut_audio_over_card(r, out, phrase, log)
    else:
        cut_clip(r["mp4"], r["t0"], r["t1"], out, blur_fill=(treatment == "B"), flip=flip, log=log)
    meta = {"order": _next_order(name), "act": "", "key": phrase, "title": r["title"],
            "date": r["date"], "video_id": r["video_id"], "t0": round(r["t0"], 2),
            "t1": round(r["t1"], 2), "dur": round(dur, 2), "treatment": treatment, "flip": flip,
            "text": r.get("text", ""), "clip": out, "phrase": phrase,
            "clipped_at": time.strftime("%Y-%m-%dT%H:%M:%S")}
    if r.get("words"):
        meta["cues"] = make_cues(r["words"], r["t0"])
    if verify:
        log("Round-trip verifying (re-transcribing the clip)…")
        v = core.verify(out, phrase, device)
        meta["verify"] = {"ok": v["ok"], "ratio": v["ratio"], "heard": v["heard"]}
        log(f"Verify: ratio {v['ratio']}  ok={v['ok']}")
    else:
        meta["verify"] = {"ok": None, "ratio": None, "skipped": True}
        log("Round-trip verify skipped (verify clips after cut is off in Settings)")
    write_json(_sidecar(out), meta)
    return meta


def cut_range_clip(video: dict, t0: float, t1: float, name: str, treatment: str | None = "auto",
                   flip: bool = False, text: str = "", log=None) -> dict:
    if treatment in (None, "auto"):
        treatment = resolve_treatment(None, video.get("probe"))
    out = clip_path(name)
    if treatment == "C":
        _cut_audio_over_card({"mp4": video["mp4"], "t0": t0, "t1": t1, "title": video["title"],
                              "date": video["date"], "video_id": video["id"], "text": text},
                             out, text, log)
    else:
        cut_clip(video["mp4"], t0, t1, out, blur_fill=(treatment == "B"), flip=flip, log=log)
    pr = probe(out)
    meta = {"order": _next_order(name), "act": "", "key": "", "title": video["title"],
            "date": video["date"], "video_id": video["id"], "t0": round(t0, 2),
            "t1": round(t1, 2), "dur": pr["dur"], "treatment": treatment, "flip": flip,
            "text": text, "clip": out, "phrase": "", "clipped_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "verify": {"ok": False, "ratio": 0.0}}
    write_json(_sidecar(out), meta)
    return meta


def _cut_audio_over_card(r: dict, out: str, phrase: str, log=None) -> str:
    """Treatment C / burned beat: title card picture over the source audio for the range."""
    tmp = os.path.join(CARDS_DIR, "_beat_" + slug(os.path.basename(out), 40) + ".png")
    text = (phrase or "").strip() or (r.get("text", "") or "")[:120] or " "
    render_card_png(tmp, kicker="", title=text, sub="", style="quote", quote_sig="",
                    slug=default_slug())
    dur = max(0.05, r["t1"] - r["t0"])
    fc = (f"[0:v]fade=t=in:st=0:d=0.25,fade=t=out:st={max(0.0, dur - 0.25):.2f}:d=0.25[v];"
          f"[1:a]afade=t=in:st=0:d=0.05,afade=t=out:st={max(0.0, dur - 0.05):.2f}:d=0.05,"
          "loudnorm=I=-16:TP=-1.5:LRA=11[a]")
    cmd = [FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
           "-loop", "1", "-framerate", "30", "-t", f"{dur:.3f}", "-i", tmp,
           "-ss", f"{r['t0']:.3f}", "-t", f"{dur:.3f}", "-i", r["mp4"],
           "-filter_complex", fc, "-map", "[v]", "-map", "[a]", "-shortest",
           "-c:v", "libx264", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p", "-r", "30",
           "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2", "-movflags", "+faststart", out]
    run(cmd, log=log)
    try:
        os.remove(tmp)
    except OSError:
        pass
    return out


def verify_clip(name_or_path: str, phrase: str, device: str = "cuda") -> dict:
    device = resolve_device(device)
    path = name_or_path if os.path.isabs(name_or_path) else clip_path(name_or_path)
    res = core.verify(path, phrase, device)
    j = read_json(_sidecar(path))
    if j is not None:
        j["verify"] = {"ok": res["ok"], "ratio": res["ratio"], "heard": res["heard"]}
        write_json(_sidecar(path), j)
    return res


def recut(name: str, treatment: str | None = None, t0: float | None = None, t1: float | None = None,
          flip: bool | None = None, log=None) -> dict:
    """Re-cut an existing library clip from its source with new treatment / trim / flip."""
    path = clip_path(name)
    j = read_json(_sidecar(path))
    if not j:
        raise RuntimeError("No sidecar metadata for " + name)
    src = _find_source_mp4(j)
    if not src:
        raise RuntimeError("Source video not found for " + name)
    nt0 = j["t0"] if t0 is None else float(t0)
    nt1 = j["t1"] if t1 is None else float(t1)
    trt = treatment or j.get("treatment", "A")
    flp = j.get("flip", False) if flip is None else bool(flip)
    if trt == "C":
        _cut_audio_over_card({"mp4": src, "t0": nt0, "t1": nt1, "title": j.get("title", ""),
                              "date": j.get("date", ""), "video_id": j.get("video_id"),
                              "text": j.get("text", "")}, path, j.get("phrase") or j.get("key", ""), log)
    else:
        cut_clip(src, nt0, nt1, path, blur_fill=(trt == "B"), flip=flp, log=log)
    pr = probe(path)
    j.update({"treatment": trt, "flip": flp, "t0": round(nt0, 2), "t1": round(nt1, 2),
              "dur": pr["dur"], "recut_at": time.strftime("%Y-%m-%dT%H:%M:%S")})
    phrase = j.get("phrase") or j.get("key") or ""
    if phrase and trt != "C":
        try:
            v = core.verify(path, phrase, "cuda")
            j["verify"] = {"ok": v["ok"], "ratio": v["ratio"], "heard": v["heard"]}
        except Exception as e:  # noqa: BLE001
            if log:
                log(f"verify skipped: {e}")
    elif trt == "C":
        j["verify"] = {"ok": True, "ratio": 1.0, "heard": ""}
    write_json(_sidecar(path), j)
    return j


def _find_source_mp4(j: dict) -> str | None:
    title = j.get("title")
    if title:
        for v in _VIDEOS:
            if v["title"] == title:
                return v["mp4"]
    for v in _VIDEOS:
        if j.get("video_id") is not None and v["id"] == j["video_id"]:
            return v["mp4"]
    return None


def delete_clip(name: str):
    for p in (clip_path(name), os.path.splitext(clip_path(name))[0] + ".json"):
        if os.path.exists(p):
            os.remove(p)


def library() -> list[dict]:
    if not CLIPS:
        return []
    out = []
    for f in sorted(os.listdir(CLIPS)):
        if not f.lower().endswith(".mp4"):
            continue
        p = os.path.join(CLIPS, f)
        j = read_json(_sidecar(p)) or {}
        try:
            d = core.duration(p)
        except Exception:
            d = j.get("dur", 0.0)
        out.append({"name": f[:-4], "path": p, "dur": round(float(d), 2),
                    "title": j.get("title", ""), "date": j.get("date", ""),
                    "t0": j.get("t0"), "t1": j.get("t1"), "text": j.get("text", ""),
                    "phrase": j.get("phrase") or j.get("key", ""), "treatment": j.get("treatment", ""),
                    "flip": j.get("flip", False), "act": j.get("act", ""),
                    "verify": j.get("verify", {}), "is_card": bool(j.get("card", False)) or
                    f.startswith(("card_", "tl_", "burn_", "beat_")),
                    "cues": j.get("cues", []), "order": j.get("order", 0), "meta": j})
    out.sort(key=lambda c: (c["order"], c["name"]))
    return out


# ----------------------------------------------------------------------------- title cards

def _font_search_dirs() -> list[str]:
    if _IS_WIN:
        return [FONT_DIR]
    if _IS_MAC:
        return ["/System/Library/Fonts", "/System/Library/Fonts/Supplemental", "/Library/Fonts",
                os.path.expanduser("~/Library/Fonts")]
    return ["/usr/share/fonts", "/usr/local/share/fonts", os.path.expanduser("~/.fonts"),
            os.path.expanduser("~/.local/share/fonts")]


@functools.lru_cache(maxsize=1)
def _font_index() -> dict:
    """basename (lower) -> path for every installed font; built once per run."""
    idx: dict[str, str] = {}
    for d in _font_search_dirs():
        if not os.path.isdir(d):
            continue
        for root, _dirs, files in os.walk(d):
            for f in files:
                if f.lower().endswith((".ttf", ".otf", ".ttc")):
                    idx.setdefault(f.lower(), os.path.join(root, f))
    return idx


# Bahnschrift (display) and Segoe UI (body) on Windows; on Linux/macOS fall back to whatever the
# system has: DejaVu, Liberation, Noto, FreeSans, Ubuntu, Arial, Helvetica, SF.
_FONT_ALIASES = {
    "bahnschrift.ttf": ["bahnschrift.ttf", "DejaVuSans.ttf", "LiberationSans-Regular.ttf",
                        "NotoSans-Regular.ttf", "NotoSansDisplay-Regular.ttf", "FreeSans.ttf",
                        "Ubuntu-R.ttf", "Arial.ttf", "Helvetica.ttc", "SFNS.ttf", "SFNSDisplay.ttf"],
    "segoeui.ttf": ["segoeui.ttf", "DejaVuSans.ttf", "LiberationSans-Regular.ttf",
                    "NotoSans-Regular.ttf", "FreeSans.ttf", "Ubuntu-R.ttf", "Arial.ttf",
                    "Helvetica.ttc", "SFNS.ttf"],
}


def _font(name: str, size: int, weight: str | None = None):
    """Load a display/body font by preferred filename, falling back to any installed font."""
    idx = _font_index()
    path = None
    for cand in _FONT_ALIASES.get(name, [name]) + [name]:
        path = idx.get(cand.lower())
        if path:
            break
    if not path:
        try:
            return ImageFont.load_default(size=size)   # Pillow >= 10.1
        except TypeError:
            return ImageFont.load_default()
    f = ImageFont.truetype(path, size)
    if weight:
        try:
            f.set_variation_by_name(weight)
        except Exception:
            pass
    return f


def _tracked_w(text: str, f, tracking: float) -> float:
    return sum(f.getlength(ch) + tracking for ch in text) - tracking if text else 0.0


def _draw_tracked(draw, xy, text: str, f, fill, tracking: float):
    x, y = xy
    for ch in text:
        draw.text((x, y), ch, font=f, fill=fill)
        x += f.getlength(ch) + tracking


def _wrap(text: str, f, max_w: float) -> list[str]:
    words, lines, cur = text.split(), [], ""
    for w in words:
        test = (cur + " " + w).strip()
        if f.getlength(test) <= max_w or not cur:
            cur = test
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def _background(w: int = 1920, h: int = 1080) -> Image.Image:
    """Dark gradient + vignette + grain."""
    import numpy as np
    yy = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None]
    xx = np.linspace(0.0, 1.0, w, dtype=np.float32)[None, :]
    base = 0.055 + 0.035 * (1 - yy)
    glow = np.exp(-(((xx - 0.5) ** 2) / 0.18 + ((yy - 0.42) ** 2) / 0.10)) * 0.030
    vig = 1.0 - 0.55 * (((xx - 0.5) ** 2) * 1.1 + ((yy - 0.5) ** 2) * 1.3)
    rng = np.random.default_rng(7)
    grain = rng.normal(0.0, 0.012, (h, w)).astype(np.float32)
    lum = np.clip((base + glow) * vig + grain, 0, 1)
    arr = np.stack([lum * 255, lum * 250, lum * 236], axis=-1).astype(np.uint8)
    return Image.fromarray(arr, "RGB")


def render_card_png(path: str, kicker: str = "", title: str = "", sub: str = "",
                    style: str = "title", seconds: float = 4.0, quote_sig: str = "GUNNY",
                    rows: list[str] | None = None, slug: str | None = None) -> str:
    W, H = 1920, 1080
    img = _background(W, H)
    d = ImageDraw.Draw(img)
    max_w = 1560
    blocks: list[tuple] = []

    if style == "tile":
        rows = rows or []
        f_head = _font("bahnschrift.ttf", 28, "SemiBold")
        blocks.append(("tracked", ("WHAT FOLLOWS", f_head, (150, 150, 150), 10.0, 40), 28, 54))
        row_h = 58
        n = max(1, len(rows))
        f_lab = _font("bahnschrift.ttf", 30, "SemiBold")
        f_txt = _font("segoeui.ttf", 32)
        rail_x = 700
        blocks.append(("tile_rows", (rows, f_lab, f_txt, rail_x, row_h), n * row_h, 44))
    else:
        if kicker:
            f_k = _font("bahnschrift.ttf", 30, "SemiBold")
            blocks.append(("tracked", (kicker.upper(), f_k, AMBER, 8.0, 30), 30, 30))
        if style == "quote":
            blocks.append(("rule", None, 3, 34))
        if title:
            size = 148 if style != "quote" else 96
            weight = "Light" if style != "quote" else "Regular"
            f_t = _font("bahnschrift.ttf", size, weight)
            while True:
                lines = _wrap(title, f_t, max_w)
                if all(f_t.getlength(ln) <= max_w for ln in lines) and len(lines) <= (4 if style != "quote" else 5):
                    break
                size -= 4
                if size <= 44:
                    break
                f_t = _font("bahnschrift.ttf", size, weight)
            lh = int(size * 1.16)
            blocks.append(("lines", (lines, f_t, (245, 243, 238), lh), lh * len(lines), 34))
        if style != "quote":
            blocks.append(("rule", None, 3, 34))
        if sub:
            f_s = _font("segoeui.ttf", 34)
            lines = _wrap(sub, f_s, max_w)
            lh = 46
            blocks.append(("lines", (lines, f_s, (170, 170, 170), lh), lh * len(lines), 30))
        if style == "quote" and quote_sig:
            blocks.append(("tracked", (quote_sig.upper(), _font("bahnschrift.ttf", 28, "SemiBold"),
                                       (150, 150, 150), 9.0, 40), 28, 24))

    total_h = sum(b[2] + b[3] for b in blocks) - (blocks[-1][3] if blocks else 0)
    y = int(H * 0.48 - total_h / 2)

    for kind, payload, hgt, gap in blocks:
        if kind == "tracked":
            text, f, color, tracking, _ = payload
            tw = _tracked_w(text, f, tracking)
            _draw_tracked(d, ((W - tw) / 2, y), text, f, color, tracking)
        elif kind == "rule":
            d.rectangle([(W - 132) / 2, y, (W + 132) / 2, y + 3], fill=AMBER)
        elif kind == "lines":
            lines, f, color, lh = payload
            yy = y
            for ln in lines:
                lw = f.getlength(ln)
                d.text(((W - lw) / 2, yy), ln, font=f, fill=color)
                yy += lh
        elif kind == "tile_rows":
            rows, f_lab, f_txt, rail_x, row_h = payload
            yy = y
            d.line([(rail_x, yy - 18), (rail_x, yy + len(rows) * row_h - 26)], fill=(70, 70, 70), width=2)
            for r in rows:
                if "|" in r:
                    lab, txt = [x.strip() for x in r.split("|", 1)]
                else:
                    lab, txt = "", r.strip()
                d.ellipse([rail_x - 5, yy + 12, rail_x + 5, yy + 22], fill=AMBER)
                lw = f_lab.getlength(lab)
                d.text((rail_x - 34 - lw, yy + 2), lab, font=f_lab, fill=AMBER)
                d.text((rail_x + 30, yy), txt, font=f_txt, fill=(238, 236, 232))
                yy += row_h
        y += hgt + gap

    slug_text = default_slug() if slug is None else slug
    if slug_text:
        f_g = _font("bahnschrift.ttf", 20, "SemiBold")
        tw = _tracked_w(slug_text, f_g, 10.0)
        _draw_tracked(d, ((W - tw) / 2, H - 78), slug_text, f_g, (110, 110, 110), 10.0)

    img.save(path)
    return path


def make_card(text: str, name: str, sub: str = "", seconds: float = 4.0, kicker: str = "",
              style: str = "title", rows: list[str] | None = None, log=None) -> dict:
    png = os.path.join(CARDS_DIR, name + ".png")
    render_card_png(png, kicker=kicker, title=text, sub=sub, style=style, seconds=seconds, rows=rows)
    out = clip_path(name)
    sec = max(0.5, float(seconds))
    fc = (f"[0:v]fade=t=in:st=0:d=0.6,fade=t=out:st={max(0.0, sec - 0.6):.2f}:d=0.6,"
          "format=yuv420p,setsar=1[v]")
    run([FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
         "-loop", "1", "-framerate", "30", "-t", f"{sec:.2f}", "-i", png,
         "-f", "lavfi", "-t", f"{sec:.2f}", "-i", "anullsrc=r=48000:cl=stereo",
         "-filter_complex", fc, "-map", "[v]", "-map", "1:a", "-t", f"{sec:.2f}",
         "-c:v", "libx264", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p", "-r", "30",
         "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2", "-movflags", "+faststart", out],
        log=log)
    meta = {"order": _next_order(name), "clip": out, "dur": sec, "text": text, "sub": sub,
            "kicker": kicker, "style": style, "card": True, "title": "", "act": "",
            "verify": {"ok": True, "ratio": 1.0}, "png": png}
    write_json(_sidecar(out), meta)
    return meta


# ----------------------------------------------------------------------------- assembly / export

def assemble(names: list[str], out_name: str, reencode: bool = False, log=None) -> dict:
    seq = []
    for n in names:
        p = n if os.path.isabs(n) else clip_path(n)
        if not os.path.exists(p):
            raise RuntimeError(f"Missing clip: {p}")
        seq.append(p)
    if not seq:
        raise RuntimeError("Timeline is empty")
    out = os.path.join(BUILD, out_name + ".mp4")
    if reencode:
        cmd = [FFMPEG, "-y", "-hide_banner", "-loglevel", "error"]
        for p in seq:
            cmd += ["-i", p]
        fc = "".join(f"[{i}:v][{i}:a]" for i in range(len(seq)))
        fc += f"concat=n={len(seq)}:v=1:a=1[v][a]"
        cmd += ["-filter_complex", fc, "-map", "[v]", "-map", "[a]",
                "-c:v", "libx264", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p", "-r", "30",
                "-c:a", "aac", "-b:a", "256k", "-ar", "48000", "-ac", "2",
                "-movflags", "+faststart", out]
        run(cmd, log=log)
    else:
        lst = os.path.join(BUILD, f"_{slug(out_name, 40)}_concat.txt")
        with open(lst, "w", encoding="utf-8") as fh:
            for p in seq:
                fh.write("file '" + p.replace("\\", "/").replace("'", "'\\''") + "'\n")
        run([FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-f", "concat", "-safe", "0",
             "-i", lst, "-c", "copy", "-movflags", "+faststart", out], log=log)
    durs = []
    for p in seq:
        try:
            durs.append(core.duration(p))
        except Exception:
            durs.append(0.0)
    total = sum(durs)
    return {"out": out, "clips": len(seq), "dur": round(total, 1), "dur_str": fmt_time(total),
            "probe": probe(out)}


def master_export(src: str, out_name: str, lufs: float = -14.0, tp: float = -1.5, log=None) -> dict:
    """Loudness pass on an assembled cut (video stream copied)."""
    out = os.path.join(BUILD, out_name + ".mp4")
    run([FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-i", src,
         "-c:v", "copy", "-af", f"loudnorm=I={lufs}:TP={tp}:LRA=11",
         "-c:a", "aac", "-b:a", "256k", "-ar", "48000", "-ac", "2",
         "-movflags", "+faststart", out], log=log)
    return {"out": out, "probe": probe(out), "loudness": measure_loudness(out)}


def measure_loudness(path: str) -> dict:
    p = subprocess.run([FFMPEG, "-hide_banner", "-nostats", "-i", path, "-filter_complex",
                        "ebur128=peak=true", "-f", "null", "-"], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", **_hidden())
    txt = p.stderr
    i = re.findall(r"I:\s+(-?[\d.]+) LUFS", txt)
    tp = re.findall(r"Peak:\s+(-?[\d.]+) dBFS", txt)
    lra = re.findall(r"LRA:\s+(-?[\d.]+) LU", txt)
    return {"lufs": float(i[-1]) if i else None, "tp": float(tp[-1]) if tp else None,
            "lra": float(lra[-1]) if lra else None}


def write_srt(items: list[dict], path: str) -> int:
    """items: timeline entries {name, cues?, text?, dur}. Cue times are clip-relative."""
    def tc(t: float) -> str:
        ms = int(round(max(0.0, t) * 1000))
        h, ms = divmod(ms, 3600000)
        m, ms = divmod(ms, 60000)
        s, ms = divmod(ms, 1000)
        return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"

    lines, idx, off = [], 1, 0.0
    for it in items:
        dur = float(it.get("dur") or 0.0)
        cues = it.get("cues") or []
        if not cues and it.get("text") and not it.get("is_card"):
            cues = [{"a": 0.0, "b": dur, "t": it["text"][:200]}]
        for c in cues:
            a = off + max(0.0, float(c["a"]))
            b = off + min(dur if dur else float(c["b"]), max(float(c["b"]), float(c["a"]) + 0.3))
            lines += [str(idx), f"{tc(a)} --> {tc(b)}", c["t"].strip(), ""]
            idx += 1
        off += dur
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))
    return idx - 1


def find_duplicates(items: list[dict], word_thresh: float = 0.62) -> list[tuple[int, int, str]]:
    """Greedy duplicate pairs: same source with >1 s overlap, or >62% shared words."""
    def toks(s: str) -> set[str]:
        s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
        return {w for w in re.findall(r"[a-z0-9']+", s) if len(w) > 2}

    pairs = []
    for i in range(len(items)):
        a = items[i]
        if a.get("is_card") or not a.get("text"):
            continue
        for k in range(i + 1, len(items)):
            b = items[k]
            if b.get("is_card") or not b.get("text"):
                continue
            reason = ""
            if a.get("title") and a.get("title") == b.get("title") and a.get("t0") is not None \
                    and b.get("t0") is not None:
                ov = min(a["t1"], b["t1"]) - max(a["t0"], b["t0"])
                if ov > 1.0:
                    reason = f"same passage (overlap {ov:.1f}s)"
            if not reason:
                ta, tb = toks(a["text"]), toks(b["text"])
                if ta and tb and len(ta & tb) / min(len(ta), len(tb)) > word_thresh:
                    reason = f"shared words {len(ta & tb)}"
            if reason:
                pairs.append((i, k, reason))
    return pairs


def timeline_total(items: list[dict]) -> float:
    return sum(float(i.get("dur") or 0.0) for i in items)


# ----------------------------------------------------------------------------- new archive / download

def create_archive(parent: str, name: str, transcripts_folder: bool = True, overwrite: bool = False) -> str:
    """Create a new archive folder (with a Transcripts sub-folder) and return its path.

    If the folder already exists and isn't empty this raises, unless `overwrite=True` — then the
    existing folder is reused as the archive (its files stay; later imports/catalogue merges
    overwrite same-name files and add new items).
    """
    name = (name or "").strip().rstrip(". ")
    if not name or re.search(r'[<>:"/\\|?*]', name):
        raise RuntimeError("Enter a valid folder name (no  < > : \" / \\ | ? * ).")
    parent = os.path.abspath(parent)
    if not os.path.isdir(parent):
        raise RuntimeError(f"Parent folder not found: {parent}")
    path = os.path.join(parent, name)
    if os.path.isfile(path):
        raise RuntimeError(f"A file with that name already exists here:\n{path}")
    if os.path.isdir(path) and os.listdir(path) and not overwrite:
        raise RuntimeError(f"Folder already exists and is not empty:\n{path}")
    os.makedirs(path, exist_ok=True)
    if transcripts_folder:
        os.makedirs(os.path.join(path, "Transcripts"), exist_ok=True)
    return path


def ytdlp_version() -> str | None:
    try:
        p = subprocess.run([sys.executable, "-m", "yt_dlp", "--version"], capture_output=True,
                           text=True, timeout=20, encoding="utf-8", errors="replace", **_hidden())
        return p.stdout.strip() or None
    except Exception:
        return None


_VTT_TIME = re.compile(r"^\d{1,2}:\d{2}(:\d{2})?[.,]\d{3}\s+-->")


def _vtt_ts(s: str) -> float:
    s = s.replace(",", ".")
    parts = [float(x) for x in s.split(":")]
    if len(parts) == 3:
        return parts[0] * 3600 + parts[1] * 60 + parts[2]
    if len(parts) == 2:
        return parts[0] * 60 + parts[1]
    return parts[0]


def vtt_to_segments(path: str) -> list[dict]:
    """Convert a WebVTT caption file (manual or YouTube auto-generated) to timed text segments
    [{start, end, text}, ...]; rolling auto-captions are de-duplicated."""
    raw = open(path, encoding="utf-8", errors="replace").read().splitlines()
    out: list[dict] = []

    def add(start: float, end: float, text: str):
        """Append a caption line, folding in the repeats/partials of rolling auto-captions."""
        if out and (text == out[-1]["text"] or (len(out) >= 2 and
                   text == out[-2]["text"] + " " + out[-1]["text"])):
            out[-1]["end"] = max(out[-1]["end"], round(end, 2))
            return
        if out and out[-1]["text"].endswith(text) and len(text) > 3:
            out[-1]["end"] = max(out[-1]["end"], round(end, 2))
            return
        if out and text.startswith(out[-1]["text"]) and len(out[-1]["text"]) > 3:
            out[-1]["text"] = text                        # the same cue grown by a word
            out[-1]["end"] = max(out[-1]["end"], round(end, 2))
            return
        out.append({"start": round(start, 2), "end": round(end, 2), "text": text})

    t0, t1 = 0.0, 0.0
    for ln in raw:
        s = ln.strip()
        if not s or s.upper().startswith(("WEBVTT", "KIND:", "LANGUAGE:", "NOTE", "STYLE")):
            continue
        if _VTT_TIME.match(s):
            a, b = s.split("-->", 1)
            t0, t1 = _vtt_ts(a.strip()), _vtt_ts(b.strip().split()[0])
            continue
        if s.isdigit():
            continue                                        # cue number
        s = re.sub(r"<[^>]+>", "", s)                       # <c>, <00:00:01.000> tags
        s = s.replace("&amp;", "&").replace("&gt;", ">").replace("&lt;", "<").replace("&#39;", "'")
        s = " ".join(s.split())
        if s:
            add(t0, t1, s)
    return out


def vtt_to_text(path: str) -> str:
    """Convert a WebVTT caption file (manual or YouTube auto-generated) to clean plain text."""
    text = " ".join(s["text"] for s in vtt_to_segments(path))
    return re.sub(r"\s+", " ", text).strip()


def convert_vtts(root: str | None = None, log=None) -> int:
    """Turn every *.vtt in the archive root into Transcripts/<stem>.txt and remove the vtt."""
    root = root or ROOT
    log = log or (lambda s: None)
    if not root:
        return 0
    n = 0
    try:
        files = [f for f in os.listdir(root) if f.lower().endswith(".vtt")]
    except OSError:
        return 0
    for f in files:
        src = os.path.join(root, f)
        stem = f[:-4]
        for suf in (".en-orig", ".en-US", ".en-GB", ".en", ".eng"):
            if stem.lower().endswith(suf):
                stem = stem[: -len(suf)]
                break
        try:
            segs = vtt_to_segments(src)
            text = re.sub(r"\s+", " ", " ".join(s["text"] for s in segs)).strip()
            if not text:
                continue
            td = _transcript_dirs(root)
            out_dir = td[0] if td else os.path.join(root, "Transcripts")
            os.makedirs(out_dir, exist_ok=True)
            dst = os.path.join(out_dir, stem + ".txt")
            with open(dst, "w", encoding="utf-8") as fh:
                fh.write(text + "\n")
            # timings sidecar keyed by the transcript's title, so clicks in the UI can seek
            if STUDIO:
                save_segments({"title": stem, "mp4": ""}, segs, source="subtitles")
            if not settings()["keep_vtt"]:
                os.remove(src)                 # Settings -> Behaviour -> keep .vtt files
            n += 1
            log(f"Transcript from subtitles: {os.path.basename(dst)}  ({len(text):,} chars, {len(segs)} timed lines)")
        except Exception as e:  # noqa: BLE001
            log(f"Could not convert {f}: {e}")
    return n


_DL_PROC = None
_DL_CANCEL = False


def cancel_download():
    global _DL_CANCEL
    _DL_CANCEL = True
    p = _DL_PROC
    if p is not None and p.poll() is None:
        try:
            p.terminate()
        except Exception:
            pass


QUALITY_FORMATS = {
    "1080": "bv*[height<=1080]+ba/b[height<=1080]/bv*+ba/b",
    "720": "bv*[height<=720]+ba/b[height<=720]/bv*+ba/b",
    "480": "bv*[height<=480]+ba/b[height<=480]/bv*+ba/b",
    "best": "bv*+ba/b",
}


YT_CHANNEL_TABS = ["videos", "shorts", "streams", "playlists"]
YT_TAB_LABELS = {"videos": "Videos", "shorts": "Shorts", "streams": "Live streams", "playlists": "Playlists"}

_YT_CHANNEL_RE = re.compile(
    r"(?:https?://)?(?:www\.|m\.)?youtube\.com/"
    r"(@[A-Za-z0-9._-]+|channel/[A-Za-z0-9_-]+|c/[A-Za-z0-9._-]+|user/[A-Za-z0-9._-]+)"
    r"(?:/(videos|shorts|streams|live|playlists|featured|about))?(?![A-Za-z0-9._-])", re.I)
_YT_HANDLE_ONLY = re.compile(r"^@[A-Za-z0-9._-]{3,}$")


def youtube_channel_info(url: str) -> dict | None:
    """If `url` (or a line containing a channel link) points at a YouTube channel, return
    {'base', 'name', 'tab'}.

    Accepts youtube.com/@handle, /channel/UC…, /c/…, /user/… with an optional tab
    (/videos, /shorts, /streams or /live → 'streams', /playlists) — also when the link is
    surrounded by other text (e.g. "Some Channel - YouTube https://youtube.com/@handle") or when
    only an @handle is pasted. Video/playlist URLs and other sites return None.
    """
    u = (url or "").strip().strip('<>"\'')
    m = _YT_CHANNEL_RE.search(u)
    if not m:
        if _YT_HANDLE_ONLY.match(u):                      # just "@handle" pasted on its own
            seg = u.rstrip(".")
            return {"base": f"https://www.youtube.com/{seg}", "name": seg, "tab": None}
        return None
    seg, tab = m.group(1).rstrip("."), (m.group(2) or "").lower() or None
    if tab in ("featured", "about"):
        tab = None
    if tab == "live":
        tab = "streams"
    name = seg.split("/", 1)[1] if ("/" in seg and not seg.startswith("@")) else seg
    return {"base": f"https://www.youtube.com/{seg}", "name": name, "tab": tab}


def expand_channel_urls(urls: list[str], channel_tabs: list[str] | None) -> tuple[list[str], list[str]]:
    """Expand YouTube channel URLs into their chosen tab URLs (/videos, /shorts, /streams, /playlists)."""
    tabs = [t for t in YT_CHANNEL_TABS if t in (channel_tabs or [])]
    out, notes = [], []
    for u in urls:
        info = youtube_channel_info(u)
        if info and tabs:
            for t in tabs:
                out.append(f"{info['base']}/{t}")
            notes.append(f"YouTube channel {info['name']}: downloading  " + ", ".join(YT_TAB_LABELS[t] for t in tabs)
                         + ("  (" + f"{len(tabs)} tab URL(s))" if len(tabs) > 1 else ""))
        else:
            out.append(u)
    return out, notes


def download_urls(urls: list[str], root: str | None = None, quality: str = "1080",
                  subtitles: bool = True, playlist: bool = True, max_items: int = 0,
                  transcribe: bool = False, model: str = "medium", device: str = "cuda",
                  channel_tabs: list[str] | None = None, log=None, progress=None) -> dict:
    """Download videos from YouTube / Vimeo / X / TikTok / direct links into the archive root.

    Uses yt-dlp (handles YouTube, playlists, channels and 1000+ other sites + plain file URLs).
    With `subtitles`, caption files are fetched and converted to Transcripts/<title>.txt.
    YouTube channel URLs are expanded to the ticks in `channel_tabs` (videos / shorts / streams /
    playlists); when a channel is expanded the playlist flag is forced on so whole tabs download.
    """
    global _DL_PROC, _DL_CANCEL
    log = log or (lambda s: None)
    progress = progress or (lambda d: None)
    root = root or ROOT
    if not root or not os.path.isdir(root):
        raise RuntimeError("Open or create an archive first.")
    urls = [u.strip() for u in urls if u.strip() and not u.strip().startswith("#")]
    if not urls:
        raise RuntimeError("Paste at least one URL.")
    if ytdlp_version() is None:
        raise RuntimeError("yt-dlp is not installed in this environment (pip install yt-dlp).")
    raw_urls = list(urls)
    urls, chan_notes = expand_channel_urls(raw_urls, channel_tabs)
    if chan_notes:
        for n in chan_notes:
            log(n)
        log("Expanded URL(s): " + " | ".join(u[:100] for u in urls))
        playlist = True                          # channel tabs are listings - always take the whole tab

    before = set(os.listdir(root))
    cmd = [sys.executable, "-m", "yt_dlp", "--newline", "--no-color", "--no-overwrites",
           "--trim-filenames", "180",
           "-f", QUALITY_FORMATS.get(quality, QUALITY_FORMATS["1080"]),
           "--merge-output-format", "mp4", "--remux-video", "mp4",
           "--ffmpeg-location", os.path.dirname(FFMPEG),
           "--retries", "5", "--fragment-retries", "5", "--concurrent-fragments", "4",
           "--remote-components", "ejs:github",
           "-o", os.path.join(root, "%(title)s.%(ext)s")]
    if not playlist:
        cmd.append("--no-playlist")
    if _IS_WIN:
        cmd.append("--windows-filenames")
    if max_items and max_items > 0:
        cmd += ["--playlist-end", str(max_items)]
    if subtitles:
        cmd += ["--write-subs", "--write-auto-subs", "--sub-langs", "en,en-orig",
                "--sub-format", "vtt", "--convert-subs", "vtt"]
    cmd += urls

    log("Downloading " + (f"{len(urls)} URL(s)" if len(urls) > 1 else urls[0][:100]))
    log("$ yt-dlp " + " ".join(cmd[3:])[:300])

    _DL_CANCEL = False
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    _DL_PROC = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                encoding="utf-8", errors="replace", bufsize=1, env=env,
                                creationflags=_NO_WIN if os.name == "nt" else 0)
    p = _DL_PROC
    cur_file = ""
    errors: list[str] = []
    pct_re = re.compile(r"^\[download\]\s+([\d.]+)% of\s+~?\S+\s+at\s+(\S+)(?:\s+ETA\s+(\S+))?")
    try:
        for line in p.stdout:
            line = line.rstrip("\r\n")
            if not line.strip():
                continue
            m = pct_re.match(line)
            if m:
                progress({"pct": float(m.group(1)), "speed": m.group(2),
                          "eta": m.group(3) or "", "file": cur_file})
                continue
            if line.startswith("[download] Destination:"):
                cur_file = os.path.basename(line.split(":", 1)[1].strip())
                log("  ↓ " + cur_file)
                progress({"pct": 0.0, "speed": "", "eta": "", "file": cur_file})
            elif "has already been downloaded" in line:
                log("  = already in archive: " + line.split("]")[-1].strip()[:90])
            elif line.startswith(("[Merger]", "[ExtractAudio]", "[FixupM3u8]", "[FixupM4a]")):
                log("  " + line.strip())
            elif line.startswith("[download] Downloading item") or line.startswith("[download] Downloading playlist"):
                log("  " + line.strip())
            elif line.startswith("ERROR:"):
                errors.append(line)
                log("  " + line[:220])
            elif "Writing video subtitles" in line:
                log("  subtitles: " + os.path.basename(line.split(" to:")[-1].strip()))
    finally:
        rc = p.wait()
        _DL_PROC = None

    cancelled = _DL_CANCEL
    if cancelled:
        log("Download cancelled.")
    else:
        if p.returncode not in (0, 101) and not errors:
            errors.append(f"yt-dlp exited with code {p.returncode}")

    n_vtt = convert_vtts(root, log)
    new_videos = [f for f in sorted(os.listdir(root))
                  if f.lower().endswith((".mp4", ".mov", ".mkv", ".webm", ".m4v"))
                  and f not in before and not f.startswith("_")]
    rescan()
    log(f"Download finished: {len(new_videos)} new video(s), {n_vtt} transcript(s) from subtitles"
        + (f", {len(errors)} error(s)" if errors else "") + ("." if not cancelled else " (cancelled)."))

    if transcribe and new_videos:
        for v in _VIDEOS:
            if os.path.basename(v["mp4"]) in new_videos and not v.get("has_transcript"):
                log(f"Transcribing {v['title'][:60]} …")
                try:
                    transcribe_video(v, model, device, log)
                    progress({"event": "transcript_written", "video": os.path.basename(v["mp4"]),
                              "title": v["title"]})
                except Exception as e:  # noqa: BLE001
                    log(f"Transcription failed for {v['title'][:40]}: {e}")
        rescan()

    return {"downloaded": new_videos, "transcripts": n_vtt, "errors": errors, "cancelled": cancelled}


def import_local_files(paths: list[str], root: str | None = None, log=None) -> dict:
    """Copy local video files (plus same-name .txt/.srt transcripts) into the archive root."""
    root = root or ROOT
    log = log or (lambda s: None)
    if not root:
        raise RuntimeError("Open or create an archive first.")
    copied, skipped = [], []
    for src in paths:
        if not os.path.isfile(src):
            continue
        name = os.path.basename(src)
        dst = os.path.join(root, name)
        if os.path.exists(dst) and os.path.getsize(dst) == os.path.getsize(src):
            skipped.append(name)
            continue
        shutil.copy2(src, dst)
        copied.append(name)
        log(f"Imported {name}")
        stem = os.path.splitext(src)[0]
        for ext in (".txt", ".srt", ".vtt"):
            side = stem + ext
            if os.path.exists(side):
                if ext == ".vtt":
                    td = _transcript_dirs(root) or [os.path.join(root, "Transcripts")]
                    os.makedirs(td[0], exist_ok=True)
                    try:
                        text = vtt_to_text(side)
                        if text:
                            open(os.path.join(td[0], name + ".txt"), "w", encoding="utf-8").write(text + "\n")
                    except Exception:  # noqa: BLE001
                        pass
                else:
                    td = _transcript_dirs(root) or [os.path.join(root, "Transcripts")]
                    os.makedirs(td[0], exist_ok=True)
                    shutil.copy2(side, os.path.join(td[0], os.path.splitext(name)[0] + ".txt"))
                    log(f"  + transcript {os.path.basename(side)}")
    rescan()
    return {"copied": copied, "skipped": skipped}


# ----------------------------------------------------------------------------- speaker diarization (pyannote)

DIAR_MODEL = "pyannote/speaker-diarization-community-1"
_DIAR_PIPES: dict = {}


def diarization_status() -> tuple[bool, str]:
    try:
        import torch
        import pyannote.audio as pa
        gpu = torch.cuda.is_available()
        return True, f"torch {torch.__version__}, pyannote.audio {pa.__version__} ({'GPU' if gpu else 'CPU'})"
    except Exception as e:  # noqa: BLE001
        return False, f"not installed ({type(e).__name__})"


def _diar_pipeline(device: str | None = None):
    import torch
    from pyannote.audio import Pipeline
    dev = device or ("cuda" if torch.cuda.is_available() else "cpu")
    key = (DIAR_MODEL, dev)
    if key not in _DIAR_PIPES:
        pipe = Pipeline.from_pretrained(DIAR_MODEL)
        pipe.to(torch.device(dev))
        _DIAR_PIPES[key] = pipe
    return _DIAR_PIPES[key]


def _speakers_path(v: dict) -> str:
    return os.path.join(STUDIO, "speakers", slug(v["title"], 48) + ".json")


def speaker_summary(v: dict) -> dict | None:
    """Speaker sidecar written by diarize_video, or None."""
    j = read_json(_speakers_path(v))
    if isinstance(j, dict) and j.get("speakers"):
        return j
    return None


def speaker_segments(v: dict) -> list[dict] | None:
    """Timed transcript paragraphs [{speaker, start, end, text}, ...] from the speaker sidecar."""
    meta = speaker_summary(v)
    segs = (meta or {}).get("segments") or []
    return segs or None


def _segments_path(v: dict) -> str:
    """Timings sidecar for any transcript (speaker-labelled or plain): build/studio/segments/<tag>.json."""
    return os.path.join(STUDIO, "segments", slug(v["title"], 48) + ".json")


def save_segments(v: dict, segments: list[dict], source: str = "whisper", asr: dict | None = None):
    """Write the timings sidecar; `asr` records the transcription settings that produced it."""
    if not STUDIO or not segments:
        return
    j = {"title": v.get("title", ""), "mp4": v.get("mp4", ""), "source": source,
         "created": time.strftime("%Y-%m-%dT%H:%M:%S"), "segments": segments}
    if asr:
        j["asr"] = asr
    write_json(_segments_path(v), j)


def transcript_asr_meta(v: dict) -> dict | None:
    """Transcription settings used to make this transcript: {model, language, prompt, speakers}."""
    j = read_json(_segments_path(v))
    meta = j.get("asr") if isinstance(j, dict) else None
    return meta if isinstance(meta, dict) else None


def transcript_stale(v: dict) -> tuple[bool, str]:
    """(True, reason) when the transcript was made with different Settings than the current ones."""
    meta = transcript_asr_meta(v)
    if not meta:
        return False, ""
    s = settings()
    diffs = []
    if meta.get("model") and meta["model"] != s["whisper_model"]:
        diffs.append(f"model {meta['model']} → {s['whisper_model']}")
    if "language" in meta and (meta.get("language") or "") != (s["whisper_lang"] or ""):
        diffs.append(f"language {meta.get('language') or 'auto'} → {s['whisper_lang'] or 'auto'}")
    if (meta.get("prompt") or "").strip() != (s["whisper_prompt"] or "").strip():
        diffs.append("prompt changed")
    # Only flag when Settings ask for speaker labels the transcript does not have. Labels added
    # on demand ("Add speaker labels") while Settings say text-only are fine — they are a superset.
    if s["transcribe_mode"] == "speakers" and not bool(meta.get("speakers")):
        diffs.append("speaker labels missing")
    if "corrections" in meta and [[str(a), str(b)] for a, b in corrections()] != [
            [str(p[0]), str(p[1])] for p in (meta.get("corrections") or [])]:
        diffs.append("corrections changed")
    if "vad" in meta and meta.get("vad") != vad_signature():
        diffs.append("VAD settings changed")
    if not diffs:
        return False, ""
    return True, ", ".join(diffs)


def _full_cache_name(tag: str) -> str:
    """Cache stem for full-audio words: keyed by language, effective prompt and VAD settings."""
    s = settings()
    lang, prompt = s["whisper_lang"], _effective_prompt()
    parts: list[str] = []
    if lang not in ("", "en") or prompt:
        parts.append(slug(f"{lang or 'auto'}_{prompt[:24]}", 20))
    vsig = vad_signature()
    if vsig:
        import hashlib
        parts.append("vad" + hashlib.md5(json.dumps(vsig, sort_keys=True).encode()).hexdigest()[:6])
    return f"{tag}__full" + (("_" + "_".join(parts)) if parts else "")


def transcript_segments(v: dict) -> list[dict] | None:
    """Timed paragraphs for a transcript: speaker sidecar first, then the plain timings sidecar."""
    segs = speaker_segments(v)
    if segs:
        return segs
    j = read_json(_segments_path(v))
    segs = j.get("segments") if isinstance(j, dict) else None
    return segs or None


# ----------------------------------------------------------------------------- transcript editing + versions

def _transcript_dir_of(v: dict) -> str:
    t = v.get("txt")
    if t:
        return os.path.dirname(t)
    td = _transcript_dirs(ROOT)
    return td[0] if td else os.path.join(ROOT, "Transcripts")


def transcript_versions(v: dict) -> list[dict]:
    """Saved versions of this video's transcript, newest first (each save keeps the previous text)."""
    stem = os.path.splitext(os.path.basename(v["mp4"]))[0]
    d = os.path.join(_transcript_dir_of(v), ".versions", stem)
    out = []
    if os.path.isdir(d):
        files = [f for f in os.listdir(d) if f.endswith(".txt")]
        # newest first by modification time, then by name (handles same-second "-2" suffixes)
        files.sort(key=lambda f: (os.path.getmtime(os.path.join(d, f)), f), reverse=True)
        for f in files:
            p = os.path.join(d, f)
            out.append({"path": p, "stamp": f[:-4], "bytes": os.path.getsize(p)})
    return out


def _save_transcript_version(v: dict, text: str) -> str:
    """Keep `text` as a timestamped version under Transcripts/.versions/<stem>/."""
    stem = os.path.splitext(os.path.basename(v["mp4"]))[0]
    d = os.path.join(_transcript_dir_of(v), ".versions", stem)
    os.makedirs(d, exist_ok=True)
    base = time.strftime("%Y%m%d-%H%M%S")
    name, i = base, 1
    while os.path.exists(os.path.join(d, name + ".txt")):
        i += 1
        name = f"{base}-{i}"
    p = os.path.join(d, name + ".txt")
    with open(p, "w", encoding="utf-8") as fh:
        fh.write(text if text.endswith("\n") else text + "\n")
    return p


def _split_paragraphs(text: str) -> list[str]:
    return [p.strip() for p in re.split(r"\n\s*\n", text.replace("\r\n", "\n").strip()) if p.strip()]


_SPEAKER_PREFIX = re.compile(r"^([^:\n]{1,48}):\s+(.*)$", re.S)


def editable_transcript(v: dict) -> str:
    """Transcript formatted for hand-editing: one timed paragraph per segment (blank line between).

    Plain transcripts are stored as a single block of text, so the editor shows the timed
    paragraph view instead - editing then keeps the paragraph count (and the timings) intact.
    """
    segs = transcript_segments(v)
    if segs:
        return "\n\n".join((f"{s_['speaker']}: {s_['text']}" if s_.get("speaker") else s_["text"])
                           for s_ in segs)
    return (read_transcript(v) or "").strip()


def plan_transcript_edit(v: dict, new_text: str) -> dict:
    """What a hand edit would do: paragraph counts and whether timings still line up."""
    segs = transcript_segments(v) or []
    paras = _split_paragraphs(new_text)
    return {"paragraphs": len(paras), "segments": len(segs),
            "timing_ok": (not segs) or len(paras) == len(segs)}


def save_edited_transcript(v: dict, new_text: str, log=None) -> dict:
    """Save hand-edited transcript text; the previous text is kept as a version.

    When the paragraph count still matches the timed segments, each paragraph's text (and speaker
    prefix, if the line has one) is written back into the speaker / timings sidecars so
    click-to-seek keeps working. When the paragraph count changed, the segments are cleared
    (timings need a re-transcribe) while the speaker list is kept.
    """
    log = log or (lambda s: None)
    tpath = v.get("txt")
    if not tpath or not os.path.exists(tpath):
        raise RuntimeError("This video has no transcript to edit yet.")
    old = open(tpath, encoding="utf-8", errors="replace").read()
    clean = new_text.replace("\r\n", "\n").strip()
    if not clean:
        raise RuntimeError("The transcript cannot be empty.")
    ver = _save_transcript_version(v, old)            # keep the previous text
    with open(tpath, "w", encoding="utf-8") as fh:
        fh.write(clean + "\n")
    v["txt"] = tpath
    v["has_transcript"] = True
    ts = time.strftime("%Y-%m-%dT%H:%M:%S")
    paras = _split_paragraphs(clean)
    segs = transcript_segments(v) or []
    sp = speaker_summary(v)
    asr = transcript_asr_meta(v)
    timing_ok = (not segs) or len(paras) == len(segs)
    if segs and timing_ok:
        new_segs = []
        for seg, para in zip(segs, paras):
            m = _SPEAKER_PREFIX.match(para)
            s2 = dict(seg)
            if seg.get("speaker"):
                if m:
                    s2["speaker"] = m.group(1).strip()
                    s2["text"] = m.group(2).strip()
                else:
                    s2["text"] = para
            else:
                s2["text"] = para
            new_segs.append(s2)
        if sp:
            meta = dict(sp)
            meta["segments"] = new_segs
            meta["edited"] = ts
            meta["transcript"] = tpath
            labels: list[str] = []
            for s2 in new_segs:
                lab = s2.get("speaker")
                if lab and lab not in labels:
                    labels.append(lab)
            old_by = {x["label"]: x for x in meta.get("speakers", [])}
            meta["speakers"] = [old_by.get(l, {"label": l, "raw": l, "talk": 0.0, "share": 0.0, "words": 0})
                                for l in labels]
            meta["speaker_count"] = len(meta["speakers"])
            write_json(_speakers_path(v), meta)
        seg_doc = {"title": v["title"], "mp4": v["mp4"], "source": "edited", "edited": ts,
                   "segments": new_segs}
        if asr:
            seg_doc["asr"] = asr
        write_json(_segments_path(v), seg_doc)
    elif segs and not timing_ok:
        if sp:
            meta = dict(sp)
            meta["segments"] = []
            meta["edited"] = ts
            write_json(_speakers_path(v), meta)
        seg_doc = {"title": v["title"], "mp4": v["mp4"], "source": "edited", "edited": ts, "segments": []}
        if asr:
            seg_doc["asr"] = asr
        write_json(_segments_path(v), seg_doc)
    log(f"Transcript saved by hand (version {os.path.basename(ver)} kept; "
        + ("timings updated" if timing_ok else "paragraph count changed — timings cleared") + ")")
    return {"version": ver, "timing_ok": timing_ok, "paragraphs": len(paras), "segments": len(segs)}


def restore_transcript_version(v: dict, version_path: str, log=None) -> dict:
    """Make an earlier version current again (the current text is kept as a version first)."""
    text = open(version_path, encoding="utf-8", errors="replace").read()
    return save_edited_transcript(v, text, log)


def _paragraphs_from_words(words: list[dict], gap: float = 1.0, max_len: float = 18.0) -> list[dict]:
    """Group word timestamps into timed paragraphs (no speaker labels); pause > 1 s or 18 s max."""
    segs: list[dict] = []
    cur: list[dict] = []
    for w in words:
        if cur and (w["s"] - cur[-1]["e"] > gap or (w["e"] - cur[0]["s"]) > max_len):
            segs.append({"start": round(cur[0]["s"], 2), "end": round(cur[-1]["e"], 2),
                         "text": _word_text(cur)})
            cur = []
        cur.append(w)
    if cur:
        segs.append({"start": round(cur[0]["s"], 2), "end": round(cur[-1]["e"], 2),
                     "text": _word_text(cur)})
    return [s for s in segs if s["text"]]


def _word_text(ws: list[dict]) -> str:
    txt = "".join(w["w"] for w in ws)
    return apply_corrections(re.sub(r"\s+", " ", txt).strip())


def add_speaker_labels(v: dict, model: str = "medium", device: str = "cuda", num_speakers=None,
                       log=None, progress=None) -> dict:
    """Diarize an existing transcript using the cached Whisper words (Add speaker labels; no ASR run)."""
    return diarize_video(v, model, device, log=log, progress=progress, force=False, num_speakers=num_speakers)


def _write_labelled_transcript(v: dict, body: str) -> str:
    td = _transcript_dirs(ROOT)
    out_dir = td[0] if td else os.path.join(ROOT, "Transcripts")
    os.makedirs(out_dir, exist_ok=True)
    tpath = os.path.join(out_dir, os.path.splitext(os.path.basename(v["mp4"]))[0] + ".txt")
    if os.path.exists(tpath):
        bak = os.path.splitext(tpath)[0] + ".orig.txt"
        if not os.path.exists(bak):
            shutil.copy2(tpath, bak)
    with open(tpath, "w", encoding="utf-8") as fh:
        fh.write(body + "\n")
    v["txt"] = tpath
    v["has_transcript"] = True
    return tpath


def _label_with_turns(v: dict, words: list[dict], turns: list[dict], dur: float, model: str,
                      num_speakers=None, log=None) -> tuple[dict, list[dict], int]:
    """Align Whisper words to speaker turns and write the speaker sidecar + labelled transcript.

    Used by diarize_video (fresh pyannote turns) and by transcribe_video when keep_speakers is on
    (existing saved turns re-aligned to freshly transcribed words - no pyannote run). Turns that
    already carry a "speaker" label keep it; raw pyannote labels are numbered SPEAKER_1, 2, ...
    """
    log = log or (lambda s: None)
    turns = [dict(t) for t in turns]           # do not mutate the caller's list
    if all(t.get("speaker") for t in turns):
        labels: list[str] = []
        raw_of: dict[str, str] = {}
        for t in turns:
            lab = t["speaker"]
            if lab not in labels:
                labels.append(lab)
                raw_of[lab] = t.get("raw", lab)
    else:
        order: list[str] = []
        for t in turns:
            r = t.get("raw") or t.get("speaker")
            t["raw"] = r
            if r not in order:
                order.append(r)
        mapping = {r: f"SPEAKER_{i + 1}" for i, r in enumerate(order)}
        for t in turns:
            t["speaker"] = mapping[t["raw"]]
        labels = [mapping[r] for r in order]
        raw_of = {mapping[r]: r for r in order}
    turns.sort(key=lambda t: t["start"])

    # assign each Whisper word to the diarization turn it overlaps most
    def best_turn(s_: float, e_: float) -> int:
        best, bi = 0.0, -1
        for i, t in enumerate(turns):
            ov = min(e_, t["end"]) - max(s_, t["start"])
            if ov > best:
                best, bi = ov, i
        return bi

    tagged = []
    for w in words:
        bi = best_turn(w["s"], w["e"])
        spk = turns[bi]["speaker"] if bi >= 0 else (tagged[-1]["spk"] if tagged else turns[0]["speaker"])
        tagged.append({**w, "spk": spk})

    # paragraph segments: same speaker, gap < 1.5 s, hard cap 40 s
    segs: list[dict] = []
    cur: list[dict] = []
    for w in tagged:
        if cur and (w["spk"] != cur[-1]["spk"] or w["s"] - cur[-1]["e"] > 1.5
                    or w["e"] - cur[0]["s"] > 40.0):
            segs.append({"speaker": cur[0]["spk"], "start": round(cur[0]["s"], 2),
                         "end": round(cur[-1]["e"], 2), "text": _word_text(cur)})
            cur = []
        cur.append(w)
    if cur:
        segs.append({"speaker": cur[0]["spk"], "start": round(cur[0]["s"], 2),
                     "end": round(cur[-1]["e"], 2), "text": _word_text(cur)})
    segs = [s_ for s_ in segs if s_["text"]]

    talk = {lab: 0.0 for lab in labels}
    for t in turns:
        talk[t["speaker"]] = talk.get(t["speaker"], 0.0) + max(0.0, t["end"] - t["start"])
    total_talk = sum(talk.values()) or 1.0
    words_per = {lab: 0 for lab in labels}
    for w in tagged:
        words_per[w["spk"]] = words_per.get(w["spk"], 0) + 1
    speakers = [{"label": lab, "raw": raw_of.get(lab, lab), "talk": round(talk.get(lab, 0.0), 1),
                 "share": round(100.0 * talk.get(lab, 0.0) / total_talk, 1),
                 "words": words_per.get(lab, 0)} for lab in labels]

    body = "\n\n".join(f"{s_['speaker']}: {s_['text']}" for s_ in segs)
    tpath = _write_labelled_transcript(v, body)

    meta = {"title": v["title"], "mp4": v["mp4"], "model": DIAR_MODEL,
            "created": time.strftime("%Y-%m-%dT%H:%M:%S"), "dur": round(dur, 1),
            "speaker_count": len(speakers), "speakers": speakers,
            "turns": turns, "segments": segs, "transcript": tpath}
    if num_speakers not in (None, "auto"):
        meta["num_speakers"] = num_speakers
    write_json(_speakers_path(v), meta)
    _s = settings()
    save_segments(v, segs, asr={"model": model, "language": _s["whisper_lang"],
                                "prompt": _s["whisper_prompt"], "speakers": True,
                                "corrections": [list(p_) for p_ in corrections()],
                                "vad": vad_signature()})
    return meta, segs, len(segs)


def diarize_video(v: dict, model: str = "medium", device: str = "cuda", log=None, progress=None,
                  force: bool = False, num_speakers=None) -> dict:
    """Who spoke when: pyannote diarization aligned to Whisper word timestamps.

    Writes build/studio/speakers/<tag>.json (turns, per-speaker talk time, paragraph segments)
    and rewrites the transcript as speaker-labelled paragraphs ("SPEAKER_1: ...").
    force=True ignores the cached Whisper words (re-runs the ASR with the current settings).
    num_speakers: None/'auto' (pyannote decides), an int 1..3, or '4+' (min_speakers=4 hint).
    """
    log = log or (lambda s: None)
    progress = progress or (lambda d: None)
    if _CANCEL.is_set():
        raise Cancelled("stopped")
    ok, st = diarization_status()
    if not ok:
        raise RuntimeError("Speaker detection needs pyannote.audio + torch in this venv (" + st + ")")
    import numpy as np
    import torch
    import soundfile as sf

    device = resolve_device(device)
    # word-level text (cached full ASR; transcribe if this video has never been done)
    tag = slug(v["title"], 48)
    words = None
    if not force:
        cache = os.path.join(ASR_DIR, _full_cache_name(tag) + ".json")
        words = read_json(cache) if os.path.exists(cache) else None
    if not words:
        # no plain transcript: the speaker-labelled one is written below in a single pass
        words = transcribe_video(v, model, device, log, write_txt=False, force=force)
    dur = float((v.get("probe") or {}).get("dur") or 0.0) or float(words[-1]["e"])

    log(f"Detecting speakers in “{v['title'][:60]}” ({fmt_time(dur)}) …")
    progress({"pct": 5, "file": v["title"], "speed": "loading diarization model", "eta": ""})
    dd = settings()["diar_device"]
    pipe = _diar_pipeline(dd if dd in ("cuda", "cpu") else ("cuda" if torch.cuda.is_available() else "cpu"))

    progress({"pct": 15, "file": v["title"], "speed": "diarizing", "eta": ""})
    wav = os.path.join(WAV_DIR, f"_{tag}_diar.wav")
    core._extract(v["mp4"], wav)
    a, sr = sf.read(wav, dtype="float32", always_2d=True)
    try:
        os.remove(wav)
    except OSError:
        pass
    if _CANCEL.is_set():
        raise Cancelled("stopped")
    mono = np.ascontiguousarray(a.mean(axis=1), dtype=np.float32)
    kw, nsp_label = _diar_kwargs(num_speakers)
    if nsp_label != "auto":
        log(f"Speaker count hint: {nsp_label}" + ("  (4+: estimate only, check the labels)"
                                                 if nsp_label == "4+" else ""))
    t_start = time.time()
    with torch.inference_mode():
        out = pipe({"waveform": torch.from_numpy(mono).reshape(1, -1), "sample_rate": sr}, **kw)
    elapsed = time.time() - t_start
    ann = getattr(out, "exclusive_speaker_diarization", None)
    if ann is None:
        ann = getattr(out, "speaker_diarization", out)

    turns = []
    try:
        iterator = list(ann)
    except TypeError:
        iterator = [(seg, lab) for seg, _, lab in ann.itertracks(yield_label=True)]
    for item in iterator:
        seg, lab = item[0], item[-1]
        turns.append({"start": round(float(seg.start), 2), "end": round(float(seg.end), 2),
                      "raw": str(lab)})
    if not turns:
        raise RuntimeError("No speech turns found in this file.")
    turns.sort(key=lambda t: t["start"])

    meta, segs, nsegs = _label_with_turns(v, words, turns, dur, model, num_speakers=nsp_label, log=log)
    speakers = meta["speakers"]
    meta["elapsed"] = round(elapsed, 1)
    if nsp_label != "auto":
        meta["num_speakers"] = nsp_label
        write_json(_speakers_path(v), meta)
    progress({"pct": 100, "file": v["title"], "speed": "", "eta": ""})
    log(f"Speakers: {len(speakers)} — " + ", ".join(f"{s_['label']} {s_['share']}%" for s_ in speakers)
        + f"  ({nsegs} paragraphs, diarized in {elapsed:.0f}s)")
    return meta


# ----------------------------------------------------------------------------- speaker naming + batch transcription

def known_speaker_names() -> list[str]:
    """Names already given to speakers in this workspace or remembered from earlier sessions."""
    names = [n for n in load_config().get("speaker_names", []) if isinstance(n, str) and n.strip()]
    sdir = os.path.join(STUDIO, "speakers") if STUDIO else None
    if sdir and os.path.isdir(sdir):
        for f in sorted(os.listdir(sdir)):
            if not f.endswith(".json"):
                continue
            j = read_json(os.path.join(sdir, f)) or {}
            for sp in j.get("speakers", []):
                lab = (sp.get("label") or "").strip()
                if lab and not re.fullmatch(r"SPEAKER_\d+", lab) and lab not in names:
                    names.append(lab)
    return names


def rename_speakers(v: dict, mapping: dict, log=None) -> dict:
    """Rename SPEAKER_n labels to real names: updates the sidecar, the transcript and the suggestions."""
    log = log or (lambda s: None)
    j = read_json(_speakers_path(v))
    if not isinstance(j, dict) or not j.get("speakers"):
        raise RuntimeError("No speaker data for this video yet — transcribe it with 'text + speaker labels' first.")
    m = {k: str(x).strip() for k, x in (mapping or {}).items() if x is not None and str(x).strip()}
    if not m:
        return j

    def nm(lab: str) -> str:
        return m.get(lab, lab)

    for sp in j["speakers"]:
        sp["label"] = nm(sp["label"])
    for t in j.get("turns", []):
        t["speaker"] = nm(t.get("speaker", ""))
    for seg in j.get("segments", []):
        seg["speaker"] = nm(seg.get("speaker", ""))
    j["renamed_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    write_json(_speakers_path(v), j)

    body = "\n\n".join(f"{seg['speaker']}: {seg['text']}" for seg in j.get("segments", []))
    tpath = j.get("transcript")
    if not tpath:
        td = _transcript_dirs(ROOT)
        out_dir = td[0] if td else os.path.join(ROOT, "Transcripts")
        os.makedirs(out_dir, exist_ok=True)
        tpath = os.path.join(out_dir, os.path.splitext(os.path.basename(v["mp4"]))[0] + ".txt")
        j["transcript"] = tpath
        write_json(_speakers_path(v), j)
    with open(tpath, "w", encoding="utf-8") as fh:
        fh.write(body + "\n")
    v["txt"] = tpath
    v["has_transcript"] = True

    cfg = load_config()
    names = [n for n in cfg.get("speaker_names", []) if isinstance(n, str)]
    for new in m.values():
        if new not in names and not re.fullmatch(r"SPEAKER_\d+", new):
            names.append(new)
    cfg["speaker_names"] = names[-40:]
    save_config(cfg)
    log("Speaker names: " + ", ".join(f"{k} → {val}" for k, val in m.items()))
    return j


def transcribe_many(videos: list[dict], model: str = "medium", device: str = "cuda",
                    speakers: bool = True, log=None, progress=None, force: bool = False,
                    num_speakers=None) -> list[dict]:
    """Transcribe (and optionally diarize) a list of videos one after another.

    force=True (Re-transcribe): ignore cached ASR words and existing transcripts and redo the
    work with the current settings; existing transcripts are backed up once as <name>.orig.txt.
    num_speakers: per-run speaker-count hint for pyannote (None/'auto', 1..3, '4+').
    Cancel with cancel_transcription(): stops after the current video (a {"cancelled": True}
    sentinel is appended to the returned list).
    """
    log = log or (lambda s: None)
    progress = progress or (lambda d: None)
    clear_transcription_cancel()
    model_device = resolve_device(device)
    results: list[dict] = []
    n = len(videos)
    cancelled = False
    for i, v in enumerate(videos):
        if _CANCEL.is_set():
            cancelled = True
            log(f"Cancelled before video {i + 1} of {n}.")
            break
        progress({"index": i + 1, "total": n, "title": v["title"]})
        log(f"[{i + 1}/{n}] {v['title'][:70]}" + ("  (re-transcribe)" if force else ""))
        try:
            # with speakers on, never write a speaker-less transcript first: diarize_video writes
            # the labelled one directly (and only backs up a transcript that already existed)
            words = transcribe_video(v, model, model_device, log, write_txt=not speakers, force=force)
            res = {"title": v["title"], "mp4": v["mp4"], "words": len(words), "speakers": None}
            if speakers:
                # force=False here: transcribe_video above already refreshed the word cache
                res["speakers"] = diarize_video(v, model, model_device, log, force=False,
                                                num_speakers=num_speakers)["speakers"]
        except Cancelled:
            cancelled = True
            log(f"Cancelled during “{v['title'][:50]}”.")
            break
        results.append(res)
    done = len(results)
    if cancelled:
        results.append({"cancelled": True, "done": done, "total": n})
        log(f"Cancelled — {done} of {n} video(s) finished.")
    else:
        log(f"Batch finished: {n} video(s) — {sum(r['words'] for r in results)} words"
            + (f", speakers in {sum(1 for r in results if r.get('speakers'))}/{n}" if speakers else ""))
    clear_transcription_cancel()          # never leave the Stop flag set for the next job
    return results


def transcribe_with_options(videos: list[dict], overrides: dict, speakers: bool = True,
                            num_speakers=None, force: bool = True, log=None,
                            progress=None) -> list[dict]:
    """One-off transcription with option overrides (Transcribe with…); global Settings untouched."""
    ov = {k: overrides[k] for k in ("whisper_model", "whisper_device", "whisper_lang", "whisper_prompt")
          if k in overrides}
    with settings_override(ov):
        s = settings()
        return transcribe_many(videos, s["whisper_model"], s["whisper_device"], speakers, log, progress,
                               force, num_speakers)


# ----------------------------------------------------------------------------- channel catalogue
# A "catalogue" lists every video on a YouTube channel as placeholder records (no media), stored in
# build/studio/catalogue.json. Placeholders show up in the video list; any of them can be downloaded
# later, and the listing can be refreshed for new uploads without downloading anything.

def _catalogue_path() -> str | None:
    return os.path.join(STUDIO, "catalogue.json") if STUDIO else None


def read_catalogue(root: str | None = None) -> dict:
    """The archive's channel catalogue: {"channels": [...], "entries": [...]}."""
    p = _catalogue_path()
    doc = read_json(p, {}) if p else {}
    if not isinstance(doc, dict):
        doc = {}
    doc.setdefault("channels", [])
    doc.setdefault("entries", [])
    return doc


def save_catalogue(doc: dict, root: str | None = None) -> None:
    p = _catalogue_path()
    if p:
        write_json(p, doc)


def yt_list_channel_videos(channel_base: str, tabs: list[str] | None = None, log=None) -> list[dict]:
    """List a YouTube channel's tab(s) with yt-dlp --flat-playlist — titles/ids only, no media."""
    log = log or (lambda s: None)
    tabs = [t for t in YT_CHANNEL_TABS if t in (tabs or [])] or ["videos"]
    urls = [f"{channel_base}/{t}" for t in tabs]
    if ytdlp_version() is None:
        raise RuntimeError("yt-dlp is not installed in this environment (pip install yt-dlp).")
    out: list[dict] = []
    seen: set[str] = set()
    last_err = ""
    hard_error = False                   # a tab that yt-dlp could not list at all (e.g. channel 404)
    clean_empty = False                  # a tab that listed fine but simply has no videos
    for u in urls:                       # one flat JSON listing per tab (newest uploads first)
        cmd = [sys.executable, "-m", "yt_dlp", "--flat-playlist", "--ignore-errors", "--no-warnings",
               "--dump-single-json"]
        if _IS_WIN:
            cmd.append("--windows-filenames")
        cmd.append(u)
        log("Listing channel (no downloads): " + u)
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=1800,
                           encoding="utf-8", errors="replace", **_hidden())
        raw = (p.stdout or "").strip()
        doc = None
        parsed = False
        if raw:
            try:
                doc = json.loads(raw)
                parsed = True
            except (ValueError, TypeError):
                parsed = False
        if not parsed:
            err = [l for l in (p.stderr or "").strip().splitlines() if l.strip()]                 or [l for l in (p.stdout or "").strip().splitlines() if l.strip()]
            last_err = err[-1][:300] if err else f"yt-dlp exited with code {p.returncode}"
            hard_error = True
            log(f"  ✗ could not list {u}: {last_err}")
            continue
        if not isinstance(doc, dict):        # a literal "null" output
            err_tail = (p.stderr or "").strip()
            if p.returncode != 0 or "ERROR" in err_tail:
                # yt-dlp failed on this tab (bad handle, HTTP error...) — remember why
                lines = [l for l in err_tail.splitlines() if l.strip()]
                last_err = lines[-1][:300] if lines else f"yt-dlp exited with code {p.returncode}"
                hard_error = True
                log(f"  ✗ could not list {u}: {last_err}")
            else:
                clean_empty = True
                log(f"  (no videos on {u})")
            continue
        entries = doc.get("entries")
        if entries is None and doc.get("id"):
            entries = [doc]
        for e in (entries or []):
            if not isinstance(e, dict):
                continue
            vid = str(e.get("id") or "").strip()
            if not vid or len(vid) > 32 or not re.fullmatch(r"[A-Za-z0-9_-]+", vid) or vid in seen:
                continue
            seen.add(vid)
            dur = e.get("duration")
            try:
                dur = float(dur) if dur is not None else None
            except (TypeError, ValueError):
                dur = None
            out.append({"id": vid, "title": (e.get("title") or vid).strip(),
                        "url": f"https://www.youtube.com/watch?v={vid}", "duration": dur})
    if not out:
        if hard_error and not clean_empty:
            raise RuntimeError(f"Could not list the channel ({', '.join(tabs)}): {last_err}")
        log(f"No videos found on {channel_base} ({', '.join(YT_TAB_LABELS[t] for t in tabs)}).")
        return []                           # genuinely empty tab(s) — not an error
    log(f"Listed {len(out)} video(s) from {channel_base} ({', '.join(YT_TAB_LABELS[t] for t in tabs)}).")
    return out


def _catalogue_merge(doc: dict, vids: list[dict], ch_name: str, tabs: list[str], ts: str) -> tuple[int, int]:
    """Merge listed videos into the catalogue (new ones become pending). Returns (added, updated)."""
    existing = {e["id"]: e for e in doc["entries"]}
    added = updated = 0
    for v in vids:
        e = existing.get(v["id"])
        if e is None:
            e = {"id": v["id"], "title": v.get("title") or v["id"], "url": v.get("url"), "channel": ch_name,
                 "duration": v.get("duration"), "tabs": list(tabs), "status": "pending", "file": None,
                 "added": ts}
            doc["entries"].append(e)
            existing[v["id"]] = e
            added += 1
        else:
            if not e.get("file"):
                changed = False
                for k, val in (("title", v.get("title")), ("duration", v.get("duration")), ("channel", ch_name),
                               ("url", v.get("url"))):
                    if val and e.get(k) != val:
                        e[k] = val
                        changed = True
                if changed:
                    updated += 1
    return added, updated


def _catalogue_jobs(channel_urls: list[str], channel_tabs: list[str] | None) -> list[tuple[dict, list[str]]]:
    jobs = []
    for u in channel_urls:
        info = youtube_channel_info(u)
        if not info:
            continue
        tabs = [t for t in YT_CHANNEL_TABS if t in (channel_tabs or [])]
        if not tabs:
            tabs = [info["tab"]] if info["tab"] else ["videos"]
        jobs.append((info, tabs))
    return jobs


def catalogue_add_channels(root: str | None, channel_urls: list[str], channel_tabs: list[str] | None = None,
                           log=None) -> dict:
    """Catalogue YouTube channel(s): list every video and store placeholder records — nothing is downloaded."""
    log = log or (lambda s: None)
    root = root or ROOT
    jobs = _catalogue_jobs(channel_urls, channel_tabs)
    if not jobs:
        raise RuntimeError("No YouTube channel URL found to catalogue.")
    doc = read_catalogue(root)
    ts = time.strftime("%Y-%m-%dT%H:%M:%S")
    listed = added = updated = 0
    names: list[str] = []
    empty_tabs: list[str] = []
    for info, tabs in jobs:
        vids = yt_list_channel_videos(info["base"], tabs, log)
        if not vids:
            empty_tabs.extend(tabs)
            log(f"No videos on {info['name']} for the ticked tab(s) "
                f"({', '.join(YT_TAB_LABELS[t] for t in tabs)}) — the channel is saved anyway; "
                f"tick other tabs (e.g. Videos) when creating it, or press “Refresh channel” later.")
        listed += len(vids)
        a, u = _catalogue_merge(doc, vids, info["name"], tabs, ts)
        added += a
        updated += u
        names.append(info["name"])
        ch = next((c for c in doc["channels"] if c.get("url") == info["base"]), None)
        if ch is None:
            doc["channels"].append({"url": info["base"], "name": info["name"], "tabs": tabs, "refreshed": ts})
        else:
            ch.update({"name": info["name"], "tabs": tabs, "refreshed": ts})
        save_catalogue(doc, root)
    save_catalogue(doc, root)
    pending = len(catalogue_pending(root))
    if listed == 0:
        log(f"Catalogue: no videos found on the ticked tab(s) for {', '.join(names)} — nothing to add "
            f"(channel saved). Nothing was downloaded.")
    else:
        log(f"Catalogue: {len(doc['entries'])} video(s) listed across {len(doc['channels'])} channel(s) — "
            f"{added} new placeholder(s), {updated} refreshed, {pending} not downloaded yet. Nothing was downloaded.")
    return {"listed": listed, "added": added, "updated": updated, "pending": pending, "channels": names,
            "empty_tabs": empty_tabs, "empty": listed == 0}


def channel_default_tabs(chans: list[dict], remembered: list[str] | None) -> list[str]:
    """Which channel tabs to tick by default for the detected channel link(s).

    An explicit tab in the link (/shorts, /streams…) preselects just that tab. A plain channel link
    uses the last remembered choice if it includes Videos, otherwise Videos — so a remembered
    Shorts/Live-only choice (or a tab that turned out empty) never makes a fresh channel paste
    default to an empty tab.
    """
    explicit = [c["tab"] for c in chans if c.get("tab")]
    if explicit:
        return sorted(set(explicit))
    rem = [t for t in (remembered or []) if t in YT_CHANNEL_TABS]
    if "videos" not in rem:
        rem = ["videos"]
    return rem


def catalogue_refresh(root: str | None = None, log=None) -> dict:
    """Re-list the saved channel(s) and add newly uploaded videos as placeholders — no downloads."""
    log = log or (lambda s: None)
    root = root or ROOT
    doc = read_catalogue(root)
    if not doc["channels"]:
        raise RuntimeError("This archive has no channel catalogue yet — paste a YouTube channel link on "
                           "Import & Download and choose “Catalogue channel”.")
    ts = time.strftime("%Y-%m-%dT%H:%M:%S")
    listed = added = updated = 0
    new_titles: list[str] = []
    names: list[str] = []
    for ch in doc["channels"]:
        before = {e["id"] for e in doc["entries"]}
        vids = yt_list_channel_videos(ch["url"], ch.get("tabs") or ["videos"], log)
        if not vids:
            log(f"No videos on {ch.get('name') or ch['url']} for the saved tab(s) "
                f"({', '.join(YT_TAB_LABELS[t] for t in (ch.get('tabs') or ['videos']))}).")
        listed += len(vids)
        a, u = _catalogue_merge(doc, vids, ch.get("name") or ch["url"], ch.get("tabs") or ["videos"], ts)
        added += a
        updated += u
        for e in doc["entries"]:
            if e["id"] not in before:
                new_titles.append(e.get("title") or e["id"])
        ch["refreshed"] = ts
        names.append(ch.get("name") or ch["url"])
        save_catalogue(doc, root)
    pending = len(catalogue_pending(root))
    log(f"Channel refresh: {listed} video(s) listed, {added} new placeholder(s) added, {updated} refreshed — "
        f"{pending} not downloaded yet. Nothing was downloaded.")
    for t in new_titles[:25]:
        log("  + " + t[:100])
    if len(new_titles) > 25:
        log(f"  … and {len(new_titles) - 25} more")
    return {"listed": listed, "added": added, "updated": updated, "pending": pending,
            "new_titles": new_titles, "channels": names}


def _catalogue_is_pending(e: dict, root: str | None) -> bool:
    """True when the entry still needs downloading: no file in the archive and not hunted already."""
    if e.get("hunted") or e.get("status") == "hunted":
        return False
    f = e.get("file")
    if f and root and os.path.exists(os.path.join(root, f)):
        return False
    return True


def catalogue_pending(root: str | None = None) -> list[dict]:
    """Placeholder rows for catalogued videos that aren't in the archive yet (shown in the video list)."""
    root = root or ROOT
    doc = read_catalogue(root)
    out: list[dict] = []
    for e in doc["entries"]:
        if not _catalogue_is_pending(e, root):
            continue
        dur = e.get("duration")
        out.append({
            "id": e["id"], "title": e.get("title") or e["id"], "mp4": None, "pending": True,
            "url": e.get("url") or f"https://www.youtube.com/watch?v={e['id']}",
            "channel": e.get("channel", ""), "added": e.get("added", ""),
            "date": (e.get("added") or "")[:10], "probe": {"dur": dur} if dur else {},
            "has_transcript": False, "tr_chars": 0, "pending_dur": dur,
        })
    return out


def catalogue_download(root: str | None, ids: list[str] | None = None, log=None, progress=None) -> dict:
    """Download the catalogue placeholders with the given video ids (or every pending one)."""
    log = log or (lambda s: None)
    progress = progress or (lambda d: None)
    root = root or ROOT
    if not root or not os.path.isdir(root):
        raise RuntimeError("Open or create an archive first.")
    doc = read_catalogue(root)
    tok = set(ids or [])
    targets = []
    for e in doc["entries"]:
        if not _catalogue_is_pending(e, root):
            continue
        if tok and e["id"] not in tok:
            continue
        targets.append(e)
    if not targets:
        raise RuntimeError("Nothing to download — no matching placeholder records are pending.")
    st = settings()
    downloaded: list[str] = []
    errors: list[str] = []
    cancelled = False
    total = len(targets)
    log(f"Downloading {total} placeholder video(s) from the catalogue …")
    for i, e in enumerate(targets):
        progress({"index": i + 1, "total": total, "title": e.get("title") or e["id"]})
        log(f"({i + 1}/{total}) {e.get('title', e['id'])[:80]}")
        url = e.get("url") or f"https://www.youtube.com/watch?v={e['id']}"
        try:
            res = download_urls([url], root=root, quality=st["dl_quality"], subtitles=st["dl_subs"],
                                playlist=False, max_items=st["dl_max"], transcribe=st["auto_transcribe"],
                                model=st["whisper_model"], device=st["whisper_device"], log=log)
        except Exception as ex:  # noqa: BLE001
            errors.append(f"{e.get('title', e['id'])[:60]}: {ex}")
            log(f"  ✗ {ex}")
            continue
        if res.get("cancelled"):
            cancelled = True
            break
        files = res.get("downloaded") or []
        if files:
            e["file"] = files[0]
            e["status"] = "downloaded"
            e["downloaded_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
            save_catalogue(doc, root)
            downloaded.append(files[0])
            progress({"event": "video_added", "video": files[0], "title": e.get("title") or e["id"]})
        else:
            errs = res.get("errors") or ["no file was produced"]
            errors.extend(f"{e.get('title', e['id'])[:60]}: {x}" for x in errs[:2])
    save_catalogue(doc, root)
    rescan()
    log(f"Catalogue download finished: {len(downloaded)} of {total} video(s) downloaded"
        + (f", {len(errors)} error(s)" if errors else "") + (" (cancelled)." if cancelled else "."))
    return {"downloaded": downloaded, "errors": errors, "cancelled": cancelled, "total": total,
            "pending": len(catalogue_pending(root))}


# ----------------------------------------------------------------------------- phrase hunt over the cache

def _phrase_occurrences(phrase: str, words: list[dict], min_ratio: float = 0.62, max_hits: int = 12) -> list[dict]:
    """All places `phrase` (fuzzy) appears in a word list -> [{"i0", "i1", "score"}] sorted by time."""
    import difflib
    pq = core.norm_words(phrase)
    if not pq or not words:
        return []
    toks: list[tuple[str, int]] = []
    for i, w in enumerate(words):
        for t in core.norm_words(w.get("w", "")):
            toks.append((t, i))
    L = len(pq)
    if not toks:
        return []
    hits: list[dict] = []
    last_end = -1
    i = 0
    max_len = L + 2
    while i < len(toks):
        best = None
        for ln in range(max(1, L - 1), min(max_len, len(toks) - i) + 1):
            seg = [t for t, _ in toks[i:i + ln]]
            if seg[0] != pq[0] and ln > 1 and seg[0] not in pq[:2]:
                break                                  # cheap prune: starts unlike the phrase
            r = difflib.SequenceMatcher(None, seg, pq).ratio()
            if r >= min_ratio and (best is None or r > best[1]):
                best = (ln, r)
        if best:
            ln, r = best
            w0, w1 = toks[i][1], toks[i + ln - 1][1]
            i0 = w0
            if hits and i0 <= last_end + 1:            # overlapping / adjacent repeat: merge
                hits[-1]["i1"] = max(hits[-1]["i1"], w1)
                hits[-1]["score"] = max(hits[-1]["score"], round(r, 3))
                last_end = hits[-1]["i1"]
            else:
                hits.append({"i0": i0, "i1": w1, "score": round(r, 3)})
                last_end = w1
            if len(hits) >= max_hits:
                break
            i += ln
        else:
            i += 1
    return hits


def split_phrases(text_or_list) -> list[str]:
    """Parse a phrase list: comma / semicolon / newline separated (a list is also accepted).

    Quotes around a phrase are dropped, blanks ignored and case-insensitive duplicates removed
    (first spelling wins).
    """
    raw: list[str]
    if isinstance(text_or_list, (list, tuple)):
        parts: list[str] = []
        for item in text_or_list:
            parts.extend(split_phrases(item) if isinstance(item, str) else [str(item)])
        return parts
    raw = re.split(r"[,;\r\n]+", str(text_or_list or ""))
    out: list[str] = []
    seen: set[str] = set()
    for p_ in raw:
        q = re.sub(r"\s+", " ", p_).strip().strip("\"'“”‘’").strip()
        if not q:
            continue
        k = q.lower()
        if k in seen:
            continue
        seen.add(k)
        out.append(q)
    return out


def hunt_cached_phrase(root: str | None, ids: list[str] | None, phrases, before_s: float = 20.0,
                       after_s: float = 30.0, delete_video: bool = True, log=None, progress=None) -> dict:
    """Hunt one or more phrases through cached (not downloaded) channel videos, one video at a time.

    `phrases` may be a list or a comma / semicolon / newline separated string. For each pending
    placeholder: download the video -> transcribe (or use its subtitles) -> search for every phrase
    -> where any phrase is found, cut a wide clip (before_s / after_s around each occurrence,
    overlapping windows merge into one clip) into the Clip Library as a plain range cut. The
    transcript is kept; with delete_video the downloaded video file is removed afterwards so only
    the clips and the transcript stay. The catalogue entry is marked `hunted` so it stops showing
    as pending.
    """
    log = log or (lambda s: None)
    progress = progress or (lambda d: None)
    root = root or ROOT
    ph_list = split_phrases(phrases)
    if not ph_list:
        raise RuntimeError("Enter at least one phrase to look for (separate several with commas).")
    if not root or not os.path.isdir(root):
        raise RuntimeError("Open or create an archive first.")
    doc = read_catalogue(root)
    tok = set(ids or [])
    entries = [e for e in doc["entries"] if _catalogue_is_pending(e, root) and (not tok or e["id"] in tok)]
    if not entries:
        raise RuntimeError("No pending cached videos to hunt through — create a cache or pick pending rows first.")
    st = settings()
    model, device = st["whisper_model"], st["whisper_device"]
    before_s = min(600.0, max(0.0, float(before_s)))
    after_s = min(600.0, max(0.0, float(after_s)))
    res = {"total": len(entries), "scanned": 0, "found": 0, "clips": [], "deleted": 0,
           "no_hit": [], "errors": [], "cancelled": False,
           "phrases": ph_list, "found_phrases": []}
    shown = ", ".join("“" + p_ + "”" for p_ in ph_list[:8]) + (f" … (+{len(ph_list) - 8})" if len(ph_list) > 8 else "")
    log(f"Phrase hunt: {len(ph_list)} phrase(s) [{shown}] — {len(entries)} cached video(s), "
        f"window {before_s:g}s before / {after_s:g}s after")
    for i, e in enumerate(entries):
        title = e.get("title") or e["id"]
        if _CANCEL.is_set():
            res["cancelled"] = True
            log("Phrase hunt cancelled.")
            break
        progress({"index": i + 1, "total": len(entries), "title": title, "stage": "downloading"})
        log(f"({i + 1}/{len(entries)}) {title[:80]}")
        url = e.get("url") or f"https://www.youtube.com/watch?v={e['id']}"
        try:
            dl = download_urls([url], root=root, quality=st["dl_quality"], subtitles=st["dl_subs"],
                               playlist=False, max_items=0, transcribe=False, model=model, device=device,
                               log=log)
        except Exception as ex:  # noqa: BLE001
            res["errors"].append(f"{title[:60]}: {ex}")
            log(f"  ✗ download failed: {ex}")
            continue
        if dl.get("cancelled"):
            res["cancelled"] = True
            log("Phrase hunt cancelled during download.")
            break
        files = dl.get("downloaded") or []
        if not files:
            errs = dl.get("errors") or ["no file was produced"]
            res["errors"].extend(f"{title[:60]}: {x}" for x in errs[:2])
            log(f"  ✗ download failed: {errs[0][:160]}")
            continue
        rescan()
        v = next((x for x in _VIDEOS if os.path.basename(x["mp4"]) == files[0]), None)
        if v is None:
            res["errors"].append(f"{title[:60]}: downloaded file not found in the archive")
            continue
        clips_here: list[str] = []
        total_hits = 0
        try:
            progress({"index": i + 1, "total": len(entries), "title": title, "stage": "transcribing"})
            words = transcribe_video(v, model, device, log=log)
            if not v.get("has_transcript"):
                _write_transcript_from_words(v, words)
            res["scanned"] += 1
            progress({"event": "transcript_written", "video": os.path.basename(v["mp4"]), "title": title})
            progress({"index": i + 1, "total": len(entries), "title": title, "stage": "searching"})
            # every phrase gets its own fuzzy search over the same word list
            spans: list[dict] = []
            dur = 0.0
            for p_ in ph_list:
                occ = _phrase_occurrences(p_, words)
                if not occ:
                    continue
                total_hits += len(occ)
                if p_ not in res["found_phrases"]:
                    res["found_phrases"].append(p_)
                log(f"  ✓ “{p_}” — {len(occ)} hit(s)")
                if not dur:
                    dur = float((probe(v["mp4"]) or {}).get("dur") or 0.0) or (words[-1]["e"] if words else 0.0)
                for h in occ:
                    s0 = max(0.0, words[h["i0"]]["s"] - before_s)
                    s1 = min(dur, words[h["i1"]]["e"] + after_s) if dur else words[h["i1"]]["e"] + after_s
                    spans.append({"s0": s0, "s1": s1, "phrase": p_, "i0": h["i0"], "i1": h["i1"]})
            if spans:
                res["found"] += 1
                spans.sort(key=lambda x: x["s0"])
                merged: list[dict] = []
                for sp_ in spans:
                    if merged and sp_["s0"] <= merged[-1]["s1"] + 0.5:
                        m = merged[-1]
                        m["s1"] = max(m["s1"], sp_["s1"])
                        if sp_["phrase"] not in m["phrases"]:
                            m["phrases"].append(sp_["phrase"])
                    else:
                        merged.append({"s0": sp_["s0"], "s1": sp_["s1"], "phrase": sp_["phrase"],
                                       "phrases": [sp_["phrase"]], "i0": sp_["i0"], "i1": sp_["i1"]})
                log(f"  cutting {len(merged)} wide clip(s) from {total_hits} hit(s)")
                progress({"index": i + 1, "total": len(entries), "title": title, "stage": "cutting"})
                for n, m in enumerate(merged, 1):
                    label = m["phrases"][0] if len(m["phrases"]) == 1 else " + ".join(m["phrases"])
                    order = max([c.get("order", 0) for c in library()] or [0]) + 1
                    base = f"{order:03d}_HUNT_{slug(title, 26)}_{slug(label, 24)}"
                    name, k = base, 2
                    while os.path.exists(clip_path(name)):
                        name = f"{base}_{k}"
                        k += 1
                    text = "".join(w["w"] for w in words[m["i0"]:m["i1"] + 1]).strip()
                    meta = cut_range_clip(v, m["s0"], m["s1"], name, treatment="A", flip=False, text=text, log=log)
                    meta.update({"key": label, "phrase": label, "phrases": list(m["phrases"]), "act": "hunt",
                                 "hunt_window": {"before": before_s, "after": after_s}})
                    write_json(_sidecar(meta["clip"]), meta)
                    clips_here.append(os.path.basename(meta["clip"]))
                    res["clips"].append(os.path.basename(meta["clip"]))
                    progress({"event": "clip_added", "clip": os.path.basename(meta["clip"]), "title": title})
                    log(f"    clip {n}/{len(merged)}: {os.path.basename(meta['clip'])}  "
                        f"[{fmt_tc(m['s0'])} – {fmt_tc(m['s1'])}]  {m['s1'] - m['s0']:.1f}s")
            else:
                res["no_hit"].append(title)
                log("  ✗ none of the phrases found")
        except Cancelled:
            res["cancelled"] = True
            log("Phrase hunt cancelled.")
            break
        except Exception as ex:  # noqa: BLE001
            res["errors"].append(f"{title[:60]}: {ex}")
            log(f"  ✗ {ex}")
            log(f"  video kept on disk ({files[0]})")
            e["file"] = files[0]
            e["status"] = "downloaded"
            save_catalogue(doc, root)
            continue

        ts = time.strftime("%Y-%m-%dT%H:%M:%S")
        hunt_info = {"phrases": ph_list, "clips": clips_here, "found": total_hits,
                     "before": before_s, "after": after_s, "at": ts}
        if delete_video:
            removed = _remove_hunted_file(root, files[0])
            e.update({"file": None, "status": "hunted", "hunted": ts, "hunt": hunt_info})
            res["deleted"] += 1 if removed else 0
            log("  transcript kept · video file removed" if removed else "  transcript kept")
            rescan()
        else:
            e.update({"file": files[0], "status": "downloaded", "hunted": ts, "hunt": hunt_info})
        save_catalogue(doc, root)
        progress({"event": "video_removed" if delete_video else "video_added", "video": files[0]})
    save_catalogue(doc, root)
    rescan()
    hits_txt = (" (“" + "”, “".join(res["found_phrases"]) + "”)") if res["found_phrases"] else ""
    log(f"Phrase hunt finished: {res['scanned']} scanned, {res['found']} with hits{hits_txt}, "
        f"{len(res['clips'])} clip(s) cut" + (f", {res['deleted']} video(s) removed (transcripts kept)"
                                              if delete_video else "") + (f", {len(res['errors'])} error(s)"
                                                                         if res["errors"] else "") + ".")
    return res


def _remove_hunted_file(root: str, filename: str) -> bool:
    """Delete the downloaded video (and its subtitle leftovers) after a hunt; the transcript stays."""
    stem = os.path.splitext(filename)[0]
    removed = False
    try:
        for n in os.listdir(root):
            if n == filename or (os.path.splitext(n)[0] == stem and n.lower().endswith(
                    (".vtt", ".srt", ".info.json", ".description", ".webm", ".m4a", ".part", ".ytdl"))):
                try:
                    os.remove(os.path.join(root, n))
                    if n == filename:
                        removed = True
                except OSError:
                    pass
    except OSError:
        pass
    return removed
