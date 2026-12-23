# Archive Studio

A one-stop shop for working with video archives: bring in videos from YouTube or your own
files, transcribe them, find the moments that matter, cut clips, add title cards, arrange
them on a timeline and export the finished video. Free, local, Windows and Linux.

## Minimum system requirements

- **OS:** Windows 10 or 11 (64-bit), or Linux (x86_64 or arm64). macOS is not officially
  supported yet.
- **CPU:** any 64-bit processor (dual-core or better)
- **RAM:** 8 GB minimum, 16 GB recommended
- **GPU (optional):** NVIDIA graphics card with 6 GB+ VRAM and current drivers for fast
  transcription and speaker labels. Without one the app still works on the CPU (pick the `cpu`
  device and a lighter model such as `small.en`), just slower.
- **Disk:** about 8 GB free for the full install (the speaker-label packages are most of it;
  core-only needs about 3 GB), plus room for your videos, clips and exports
- **Display:** 1366×768 or higher, 1920×1080 recommended
- **Audio:** speakers or headphones for preview
- **Python:** 3.11 on Windows (setup can install it via `winget`); 3.11–3.13 on Linux
- **Internet:** needed for setup, video downloads and the first Whisper / speaker model download.
  After that, transcription, cutting and exporting all work offline.
- **Hugging Face account** (free, optional): only for speaker labels.

## Quick start

**Windows** (PowerShell or double-click `setup.bat`):

```powershell
git clone https://github.com/Noelkd/archive-studio.git "D:\Archive Studio"
cd "D:\Archive Studio"
.\setup.bat
```

**Linux:**

```bash
sudo apt install python3 python3-venv ffmpeg     # optional: setup can fetch ffmpeg itself
git clone https://github.com/Noelkd/archive-studio.git ~/archive-studio
cd ~/archive-studio
./scripts/setup.sh
```

Setup sets up everything the app needs, downloads ffmpeg if it's missing, creates a launcher
(a Desktop shortcut on Windows, an application menu entry on Linux) and checks the install. It's
safe to run again. Options: `--core-only` / `-CoreOnly` skips speaker labels (saves a big
download), `--no-ffmpeg` / `-NoFfmpeg`, `--no-desktop-entry` / `-NoShortcut`.

Launch with the Desktop shortcut, `Archive Studio.bat` (Windows) or `./archive-studio.sh`
(Linux).

## What you can do

- **Import & Download** — create a new archive, download videos from YouTube (playlists and
  channels too) or other sites, or import files from your PC. Subtitles become transcripts.
  Paste a YouTube channel link (`@handle`, `/channel/…`, `/c/…`, `/user/…`) and the window
  offers channel options right under the URL box: **Videos**, **Shorts**, **Live streams**
  and **Playlists** — each ticked tab is downloaded as a whole listing (a pasted `/shorts`
  link preselects only Shorts; a plain channel link starts from your last choice if it
  includes Videos, otherwise Videos). A ticked tab with no videos is not an error — nothing
  is added, the channel is still saved, and the log tells you to tick other tabs. For a channel you
  then choose **Create cache** — loads every video on the channel into the project as a
  placeholder record, nothing downloaded — or **Download everything now**.
- **New archive…** has a **Target** list (services live in `app/archive_studio/targets.py` —
  add one with `register_target(...)` and it appears automatically). For now:
  **Folder** — optionally pick a source folder of videos (+ transcripts) to copy in, otherwise
  an empty archive; and **YouTube channel** — paste the link and the Videos / Shorts / Live
  streams / Playlists ticks appear; the primary button becomes **Create cache** and loads
  every video into the project as placeholders without downloading. The archive name is
  suggested from the target and always made a legal folder name (illegal characters removed,
  reserved Windows names avoided, no trailing dots; a source folder that would collide with its
  own name gets “… Archive”). **If the archive folder already exists** (and isn’t empty) the
  preview and button change to **Overwrite archive**; Create asks to overwrite / reuse it —
  existing files stay, the new target is merged in (same-name files replaced, new videos /
  placeholders / transcripts added).
- **Videos & Transcripts** — placeholders from a catalogued channel sit in the same list marked
  **not downloaded**; select one and press **Download**, or **Download all pending**.
  **Refresh channel** checks the saved channel(s) for new uploads and adds them as placeholders
  without downloading anything. (Selecting a placeholder locks cut / transcribe until it is
  downloaded.) **Hunt phrase…** searches the cached (not downloaded) videos one at a time: each
  placeholder is downloaded, transcribed (or its subtitles used), searched for your **list of
  phrases** (type or paste them separated by commas, semicolons or new lines — every phrase is
  tried, fuzzy, so a misheard word or two still counts) and where any of them is found a wide
  clip is cut around every hit (`before` / `after` seconds, overlapping windows merge into one
  clip, plain range cuts in the Clip Library). The transcript is kept and the downloaded video
  file is removed afterwards, so the archive holds transcripts and clips only (untick the
  delete option or change the window in Settings → Editing defaults; *Stop* cancels after the
  current step). Scanned entries are marked hunted and no longer show as pending.
  The list also lets you browse your videos, transcribe one or many, label speakers and
  give them names, read and search transcripts, preview a video and cut a range. Click any
  paragraph in a transcript and the preview jumps to that moment and plays — and as the video
  plays, the paragraph being spoken is highlighted and scrolled into view (timings are saved
  when the transcript is made, from Whisper or from downloaded subtitles; speaker-labelled
  paragraphs jump too). Changed the transcription settings later? **Re-transcribe selected**
  redoes the chosen videos from scratch with the current model, language, prompt and
  speaker-label mode (cached words are ignored, the previous transcript is kept once as
  `<name>.orig.txt`); the transcript header flags anything made with older settings. A plain
  transcript can get speakers without redoing the ASR: the button reads **Add speaker labels**
  (pyannote on the cached Whisper words — no re-transcription) and becomes **Name speakers…**
  once labelled. **Edit text** lets you fix the wording by hand (one timed paragraph per
  blank-line-separated block, so click-to-jump keeps working) — every save stores the previous
  text under `Transcripts/.versions/<video>/` and **Versions…** lists, previews and restores
  them; if a hand edit changes the paragraph count the timings are cleared (with a warning)
  until the video is re-transcribed.
- **Title Cards** — make 1080p title cards, quote beats and "what follows" tiles, with a live
  preview.
- **Search & Cut** — type a phrase you remember; the app finds where it was said and cuts it
  into a clip, ready to use.
- **Clip Library** — review your clips: preview, trim, re-cut, rename, verify, delete.
- **Timeline & Export** — drag clips into order, watch the running time, save your project,
  and export the finished video (with optional loudness normalisation and an SRT subtitle file).

Clips, cards and exports are kept in a `build/` folder inside whichever archive you opened.
The app reopens your last archive when you start it, and shows recent archives on the
welcome screen.

## Archives

- **New archive** — creates a new folder (with a `Transcripts/` sub-folder) ready for
  downloads or imports.
- **Archive folder** — any folder of videos. Existing transcripts are picked up automatically.
- **Single video** — work on one file; it gets transcribed on demand.

## Speaker labels

Speaker detection is optional and uses pyannote. A one-time setup is needed: accept the terms
on [pyannote/speaker-diarization-community-1](https://huggingface.co/pyannote/speaker-diarization-community-1),
[pyannote/segmentation-3.0](https://huggingface.co/pyannote/segmentation-3.0) and
[pyannote/embedding](https://huggingface.co/pyannote/embedding), create a read token at
<https://huggingface.co/settings/tokens>, then run `venv\Scripts\hf.exe auth login` on Windows
or `venv/bin/hf auth login` on Linux. Everything else works without this; the speaker mode just
stays off.

## Project layout

```
app/                      the application
  main.py                 entry point
  archive_studio/         engine, UI pages, workers
  assets/                 app icon
scripts/setup.ps1         Windows setup (venv, packages, ffmpeg, shortcut, self-check)
scripts/setup.sh          Linux setup (same, plus a desktop entry)
scripts/smoke_test.py     end-to-end smoke test (used by CI)
setup.bat                 double-click wrapper for the Windows setup
archive-studio.sh         Linux launcher
requirements.txt          core packages
requirements-diarization.txt   optional speaker-label packages
Archive Studio.bat        Windows launcher
```

Not in git: `venv/`, `ffmpeg/ffmpeg*`, `build/`, caches, local settings — setup creates them.

## Notes for tinkerers

- Config, recent archives and speaker-name suggestions live in
  `%LOCALAPPDATA%\Archive Studio\config.json` (Windows) or
  `~/.config/Archive Studio/config.json` (Linux).
- ffmpeg is looked up in `ffmpeg/` next to the app, then `<archive>/tools/ffmpeg/`, then `PATH`.
- Every preference lives in **Settings → Settings…** (Ctrl+,), stored in the config file; the
  pages keep only their fields and action buttons. Tabs:
  **Transcription** (Whisper model, device `auto`/`cuda`/`cpu` with a live CUDA status line,
  language, prompt, speaker-label mode + device, keep-speaker-labels on re-transcribe,
  **VAD / voice activity detection**: filter on/off + speech threshold, min silence to cut,
  speech padding, min speech burst, max speech segment — on by default, changing any of them
  invalidates the word cache and flags old transcripts, Corrections & vocabulary find→replace
  list, Whisper models on this PC with cache status / size / download / free-space line,
  Hugging Face sign-in check) · **Import & Download**
  (quality, limit, playlist, subtitles, auto-transcribe) · **Editing defaults** (treatment
  auto/A/B/C, rotate 180°, add to timeline, verify clips) · **Title Cards** (default style,
  duration) · **Timeline & Export** (loudness pass + target LUFS, SRT, re-encode, target
  runtime, default output name) · **Behaviour & Paths** (reopen last archive,
  overwrite/re-transcribe prompts, task log, keep `.vtt` files, new-archive location, ffmpeg
  executable). Defaults: `medium` on `auto`, speaker labels on, 1080p downloads, −14 LUFS,
  20-minute target.
- Transcription extras on Videos & Transcripts: **Transcribe with…** (one-off model / device /
  language / prompt / speaker labels + count for the selected rows, Settings untouched),
  per-video **speaker count** (Auto / 1 / 2 / 3 / 4+ — 4+ is only a hint and less accurate),
  **Stop** to cancel a running transcription / labelling after the current step, and
  **Add speaker labels** on any plain transcript (cached words, no re-transcription).
  Whisper models load from the local cache first; a model that isn’t on this PC yet is
  downloaded once on first use (unless Hugging Face offline mode is on — then the error tells
  you to fetch it in Settings), and the model picker shows whether the selected model is
  already on this PC.
- CI runs the smoke test on Linux (offscreen GUI, card rendering with fallback fonts, cuts,
  assembly) as well as compile/import checks.
