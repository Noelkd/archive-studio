# Archive Studio

A one-stop shop for working with video archives: bring in videos from YouTube or your own
files, transcribe them, find the moments that matter, cut clips, add title cards, arrange
them on a timeline and export the finished video. Free, local, Windows.

## Minimum system requirements

- **OS:** Windows 10 or 11, 64-bit
- **CPU:** any 64-bit x86 processor (dual-core or better)
- **RAM:** 8 GB minimum, 16 GB recommended
- **GPU (optional):** NVIDIA graphics card with 6 GB+ VRAM and current drivers for fast
  transcription and speaker labels. Without one the app still works on the CPU (pick the `cpu`
  device and a lighter model such as `small.en`), just slower.
- **Disk:** about 8 GB free for the full install (the speaker-label packages are most of it;
  `-CoreOnly` needs about 3 GB), plus room for your videos, clips and exports
- **Display:** 1366×768 or higher, 1920×1080 recommended
- **Audio:** speakers or headphones for preview
- **Python 3.11** (setup installs it for you if missing)
- **Internet:** needed for setup, video downloads and the first Whisper / speaker model download.
  After that, transcription, cutting and exporting all work offline.
- **Hugging Face account** (free, optional): only for speaker labels.

## Quick start

You need Windows, an internet connection and Python 3.11 (the setup script can install
Python for you via `winget` if it's missing).

```powershell
git clone https://github.com/Noelkd/archive-studio.git "D:\Archive Studio"
cd "D:\Archive Studio"
.\setup.bat
```

Or double-click **setup.bat**. It sets up everything the app needs, downloads ffmpeg,
creates an **Archive Studio** shortcut on the Desktop and checks the install. It's safe to
run again. Options: `-CoreOnly` skips speaker labels (saves a big download), `-NoFfmpeg`,
`-NoShortcut`.

Launch from the Desktop shortcut or `Archive Studio.bat`.

## What you can do

- **Import & Download** — create a new archive, download videos from YouTube (playlists and
  channels too) or other sites, or import files from your PC. Subtitles become transcripts.
- **Videos & Transcripts** — browse your videos, transcribe one or many, label speakers and
  give them names, read and search transcripts, preview a video and cut a range.
- **Title Cards** — make 1080p title cards, quote beats and "what follows" tiles, with a live
  preview.
- **Search & Cut** — type a phrase you remember; the app finds where it was said and cuts it
  into a clip, ready to use.
- **Clip Library** — review your clips: preview, trim, re-cut, rename, verify, delete.
- **Timeline & Export** — drag clips into order, watch the running time, save your project,
  and export the finished video (with optional loudness normalisation and an SRT subtitle file).

Clips, cards and exports are kept in a `build\` folder inside whichever archive you opened.
The app reopens your last archive when you start it, and shows recent archives on the
welcome screen.

## Archives

- **New archive** — creates a new folder (with a `Transcripts\` sub-folder) ready for
  downloads or imports.
- **Archive folder** — any folder of videos. Existing transcripts are picked up automatically.
- **Single video** — work on one file; it gets transcribed on demand.

## Speaker labels

Speaker detection is optional and uses pyannote. A one-time setup is needed: accept the terms
on [pyannote/speaker-diarization-community-1](https://huggingface.co/pyannote/speaker-diarization-community-1),
[pyannote/segmentation-3.0](https://huggingface.co/pyannote/segmentation-3.0) and
[pyannote/embedding](https://huggingface.co/pyannote/embedding), create a read token at
<https://huggingface.co/settings/tokens>, then run `venv\Scripts\hf.exe auth login`.
Everything else works without this; the speaker mode just stays off.

## Project layout

```
app\                      the application
  main.py                 entry point
  archive_studio\         engine, UI pages, workers
  assets\                 app icon
scripts\setup.ps1         setup (venv, packages, ffmpeg, shortcut, self-check)
setup.bat                 double-click wrapper for the setup script
requirements.txt          core packages
requirements-diarization.txt   optional speaker-label packages
Archive Studio.bat        launcher
```

Not in git: `venv\`, `ffmpeg\*.exe`, `build\`, caches, local settings — setup creates them.

## Notes for tinkerers

- Config, recent archives and speaker-name suggestions live in
  `%LOCALAPPDATA%\Archive Studio\config.json`.
- ffmpeg is looked up in `ffmpeg\` next to the app, then `<archive>\tools\ffmpeg\`, then `PATH`.
- Whisper model/device is selectable per page (`medium` on GPU by default).
- CI (`.github\workflows\ci.yml`) byte-compiles the app and imports the engine/bridge on every push.
