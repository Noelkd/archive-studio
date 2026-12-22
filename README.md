# Archive Studio

Standalone native Windows desktop app (PySide6) for working with a video archive: search videos
by what is said, cut sentence-accurate clips, make title cards, arrange a timeline, export a
master — and download videos from YouTube and other sites. Everything it needs lives in this
folder; no other project or Python install is required.

## Repository layout

```
app\                      the application code
  main.py                 entry point
  archive_studio\         bridge.py, engine_core.py, main_window.py, player.py, workers.py,
                          page_search.py, page_library.py, page_timeline.py, page_cards.py,
                          page_videos.py, page_download.py
  assets\archive_studio.ico
scripts\setup.ps1         one-shot setup: venv (Python 3.11) + requirements + ffmpeg + shortcut
setup.bat                 double-click wrapper that runs scripts\setup.ps1
requirements.txt          core runtime (PySide6, faster-whisper, yt-dlp, Pillow, CUDA libs, …)
requirements-diarization.txt   optional speaker labels (PyTorch CUDA + pyannote.audio)
Archive Studio.bat        launcher (runs app\main.py with venv\Scripts\pythonw.exe — no console)
.github\workflows\ci.yml  compile + import checks
```

Not in git (`.gitignore`): `venv\` (recreated by setup), `ffmpeg\*.exe` (fetched by setup — see
`ffmpeg\README.md`), `build\`, caches and local config.

## Install from a fresh clone

Needs **Python 3.11** (python.org installer, "Add to PATH") and an internet connection. If Python
3.11 is missing the setup script tries to install it with `winget` first.

```powershell
git clone https://github.com/Noelkd/archive-studio.git "D:\Archive Studio"
cd "D:\Archive Studio"
.\setup.bat                                                            # or double-click setup.bat
# or, from PowerShell:
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
```

What the script does, in order:

1. finds Python 3.11 (or installs it via `winget`)
2. creates `venv\` and installs `requirements.txt` (PySide6, faster-whisper, yt-dlp, Pillow, CUDA libs)
3. installs the speaker-diarization stack (`requirements-diarization.txt`: PyTorch CUDA + pyannote)
4. downloads static `ffmpeg.exe` / `ffprobe.exe` / `ffplay.exe` into `ffmpeg\`
5. creates an **Archive Studio** Desktop shortcut
6. runs a self-check (imports, app engine + bridge, ffmpeg) and, for diarization, checks whether a
   Hugging Face token is stored — if not it prints the three model pages to accept and the
   `venv\Scripts\hf.exe auth login` step

Options: `-CoreOnly` skips PyTorch/pyannote (≈4 GB; speaker labels stay disabled), `-NoFfmpeg`
skips the ffmpeg download, `-NoShortcut` skips the Desktop shortcut. The script is re-runnable and
reuses an existing `venv\`. Everything runs locally; nothing is sent anywhere except the package
and ffmpeg downloads.

After setup: launch with `Archive Studio.bat` or the Desktop shortcut.

## Launch

- Double-click `Archive Studio.bat` in this folder, or make a Desktop shortcut to
  `venv\Scripts\pythonw.exe` with argument `"<folder>\app\main.py"` (working dir `<folder>\app`).
- Or: `venv\Scripts\pythonw.exe app\main.py`

On first launch: **Create new archive…**, **Open archive folder…** or **Open a single video…**
(also File menu: `Ctrl+N` / `Ctrl+O` / `Ctrl+Shift+O`). The app **reopens the last project folder
automatically on every launch** and keeps a recent-archives list (welcome screen and config) in
`%LOCALAPPDATA%\Archive Studio\config.json`.

## Workspaces

| Mode | What it is | Transcripts |
|---|---|---|
| New archive | Creates a folder (plus a `Transcripts\` sub-folder) and opens it — ready for downloads / local imports. | Written by downloads / Whisper |
| Archive folder | Any folder of top-level `*.mp4` (`.mov/.mkv/.webm/.m4v` too). Optional `Transcripts\` sub-folder, side-by-side `.txt`, and an `order.json` (mp4→txt map) are picked up automatically. | Used when present |
| Single video | One file; the rest of its folder is ignored. | Created on demand by Whisper |

Work files go to `<workspace>\build\`: `clips\` (cuts + `.json` sidecars), `studio\cards\`,
`studio\projects\` (timeline projects), `studio\index\` (ASR + duration caches), and exports
(`<name>.mp4`, `<name>.srt`).

ffmpeg/ffprobe come from: config `"ffmpeg"` → `D:\Archive Studio\ffmpeg\` → `<workspace>\tools\ffmpeg\`
→ `PATH`.

## Pages

The sidebar runs in workflow order: **Import & Download → Videos & Transcripts → Title Cards →
Search & Cut → Clip Library → Timeline & Export**.

1. **Import & Download** — **New archive…**; paste URLs (one per line): YouTube videos, playlists,
   channels (`@handle`), Vimeo, X/Twitter, TikTok, Twitch, podcasts, direct `.mp4` links. Options:
   quality cap (1080p/720p/480p/best), whole playlist vs single item, item limit, **subtitles →
   transcripts** (manual + auto captions converted to `Transcripts\<title>.txt`), optional Whisper
   transcription for videos without captions. Progress bar (file / % / speed / ETA) and **Stop**.
   **Import local videos…** copies files (with same-name `.txt`/`.srt`/`.vtt`) into the archive.
   YouTube needs yt-dlp's EJS solver (`--remote-components ejs:github`) plus Deno or Node on PATH.
2. **Videos & Transcripts** — one screen for everything about the workspace's videos.
   *Left:* every video (date, title, duration, transcript state + speaker count; **Ctrl/Shift-click
   selects several**, **Transcribe all missing** handles the rest). *Top right:* preview player and
   range-cut controls for the current video — In/Out at the playhead, clip name, treatment
   (A full frame / B blur-fill / C audio-over-card), rotate 180°, **Cut range → clip**. *Bottom
   right:* the transcript — find, send selection to Search & Cut, **Mode** *Text only* / *Text +
   speaker labels*, **Transcribe selected**, **Transcribe all missing**, **Name speakers…**.
   Speaker labels are pyannote diarization on top of the Whisper words; the transcript is written
   directly as `SPEAKER_1: …` paragraphs (no speaker-less copy is made; an existing transcript is
   kept once as `<name>.orig.txt`), the header lists each speaker's share of talk time, and
   `build\studio\speakers\<tag>.json` stores turns + paragraph segments. **Name speakers…** renames
   `SPEAKER_n` to real names in transcript, sidecar and header; names you've used before are
   offered as suggestions. When pyannote is not installed the mode stays on *Text only*.
3. **Title Cards** — PIL-rendered 1920×1080 cards (gradient + vignette + grain, Bahnschrift, amber
   rule): title card, quote beat, or "what follows" tile (rows `Label | sentence`). Live preview,
   render to `build\clips`.
4. **Search & Cut** — fuzzy transcript search (instant) → **Locate (ASR)** (word-accurate timecodes
   via Whisper; transcribes on demand when no transcript exists) → **Cut this clip** (locate → cut
   → round-trip verify). Treatments: **A** full frame, **B** blur-fill (portrait footage), **C**
   audio over a title card; optional 180° flip for upside-down phone footage.
5. **Clip Library** — every clip in `build\clips` with duration, treatment, verify score, source and
   matched text. Preview the source range, set new In/Out, re-cut from source, re-verify, rename,
   delete, add to timeline.
6. **Timeline & Export** — edit decision list with drag reordering, per-act totals and runtime vs
   the 20:00 target, duplicate-passage check, save/load project, import an existing `edsl*.json`,
   assemble (stream-copy concat), optional master pass to −14 LUFS / −1.5 dBTP, SRT from clip cues.

Whisper model/device is selectable per page (`medium`/`cuda` default; `small.en`, `large-v3`, …,
`cpu`).

## No console windows

The app runs under `pythonw.exe` (no console). Every child process it starts — Whisper model loads
are in-process, but ffmpeg/ffprobe for audio extraction, probing and cutting, plus yt-dlp — is
spawned with `CREATE_NO_WINDOW`, so nothing flashes on screen when a transcription, locate, cut,
export or download starts.

## Environment (venv)

`venv\` is a Python 3.11 environment containing: PySide6-Essentials + PySide6-Addons (Qt Widgets +
Qt Multimedia), Pillow, faster-whisper, ctranslate2, numpy, soundfile, PyYAML, yt-dlp, and the CUDA
libraries `nvidia-cublas-cu12`, `nvidia-cudnn-cu12`, `nvidia-cuda-nvrtc-cu12` (their DLL folders are
added to PATH by `bridge.py` at startup for GPU transcription).

Speaker detection adds **torch 2.11 (cu128) + torchaudio + pyannote.audio 4.2** and uses the
`pyannote/speaker-diarization-community-1` pipeline. That pipeline is gated on Hugging Face: a free
account must accept the terms on `pyannote/speaker-diarization-community-1`,
`pyannote/segmentation-3.0` and `pyannote/embedding`, and a read token must be stored for this
machine with `venv\Scripts\hf.exe auth login`. After the first model download everything runs
offline. Without these, the speaker controls simply stay disabled.

Rebuild from scratch if ever needed:

```
"C:\Program Files\Python311\python.exe" -m venv "D:\Archive Studio\venv"
"D:\Archive Studio\venv\Scripts\python.exe" -m pip install PySide6-Essentials PySide6-Addons Pillow ^
    faster-whisper soundfile numpy PyYAML yt-dlp nvidia-cublas-cu12 nvidia-cudnn-cu12 nvidia-cuda-nvrtc-cu12
```
