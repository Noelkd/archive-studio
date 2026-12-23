"""targets.py — what a new archive can be built from ("target services").

The New archive dialog lists every service registered here under **Target**. A service says how
to recognise its source text, what the dialog should offer after it is recognised, and how to
suggest the archive folder name. To add a new service (e.g. a YouTube playlist or another site):

    from .targets import TargetService, register_target

    register_target(TargetService(
        id="youtube_playlist",
        label="YouTube playlist",
        field_label="Playlist link:",
        placeholder="paste a playlist link…",
        hint="YouTube playlist: every video is listed as a placeholder record — nothing is downloaded.",
        detect=my_detect,                 # text -> payload dict (or None)
        suggest_name=my_suggest,          # payload -> archive name (legalised automatically)
        options=None,                     # or "channel_tabs" for the Videos/Shorts/Live/Playlists ticks
    ))

and handle the payload's `kind` where a new archive is actually built (main_window.NewArchiveDialog /
MainWindow.new_archive_dialog). Everything else (combo entry, field, placeholder, auto folder name,
legal-name cleaning) is automatic.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Callable

VIDEO_EXTS = (".mp4", ".mov", ".mkv", ".webm", ".m4v")

# Windows forbids these characters in file/folder names (and the same set is avoided everywhere
# so an archive folder copied to Linux/macOS stays sane too).
_ILLEGAL = r'<>:"/\\|?*'
_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)),
             *(f"LPT{i}" for i in range(1, 10))}


def legal_folder_name(name: str, fallback: str = "New Archive", max_len: int = 100) -> str:
    """Return a legal folder name derived from `name` (no  < > : " / \\ | ? * , no trailing dots or
    spaces, not a reserved device name, not overly long). Empty result -> `fallback` ('' keeps it empty)."""
    s = "".join(" " if (ord(ch) < 32 or ch in _ILLEGAL) else ch for ch in (name or ""))
    s = re.sub(r"\s+", " ", s).strip(" .")
    if s:
        stem = s.split(".")[0].strip().upper()
        if stem in _RESERVED:
            s = "Archive " + s
        s = s[:max_len].rstrip(" .")
    return s or fallback


@dataclass
class TargetService:
    """One "where the archive comes from" option shown in the New archive dialog."""
    id: str
    label: str                      # shown in the Target combo
    field_label: str                # label next to the target input field
    placeholder: str
    hint: str
    detect: Callable[[str], dict | None]     # text -> payload (must include "kind") or None
    suggest_name: Callable[[dict], str]      # payload -> archive name suggestion
    options: str | None = None               # "channel_tabs" for the Videos/Shorts/Live/Playlists ticks
    browse: str | None = None                # "dir" -> Browse… button next to the field
    create_label: str = "Create archive"     # text of the primary button for this target


TARGETS: list[TargetService] = []


def register_target(svc: TargetService) -> TargetService:
    """Add (or replace, by id) a target service; it shows up in the Target combo automatically."""
    TARGETS[:] = [t for t in TARGETS if t.id != svc.id]
    TARGETS.append(svc)
    return svc


def target_types() -> list[TargetService]:
    return list(TARGETS)


def get_target(tid: str) -> TargetService | None:
    return next((t for t in TARGETS if t.id == tid), None)


# ----------------------------------------------------------------------------- built-in services

def _folder_detect(text: str) -> dict | None:
    p = (text or "").strip().strip('"').strip()
    if p and os.path.isdir(os.path.expanduser(p)):
        return {"kind": "folder", "path": os.path.abspath(os.path.expanduser(p))}
    return None


def _folder_suggest(payload: dict) -> str:
    return os.path.basename((payload.get("path") or "").rstrip("\\/")) or "New Archive"


def _channel_detect(text: str) -> dict | None:
    from . import bridge as br
    t = (text or "").strip()
    if not t:
        return None
    info = br.youtube_channel_info(t.splitlines()[0])
    if not info:
        return None
    return {"kind": "youtube_channel", **info}


def _channel_suggest(info: dict) -> str:
    return (info.get("name") or "YouTube Channel").lstrip("@")


register_target(TargetService(
    id="folder",
    label="Folder",
    field_label="Source folder (optional):",
    placeholder="leave empty for an empty archive — or choose / paste a folder of videos to copy in",
    hint="Folder: the new archive is a folder at the location below. If you pick a source folder, its "
         "videos and transcripts are copied into the new archive (the source folder is left untouched); "
         "leave it empty for an empty archive.",
    detect=_folder_detect,
    suggest_name=_folder_suggest,
    options=None,
    browse="dir",
))

register_target(TargetService(
    id="youtube_channel",
    label="YouTube channel",
    field_label="Channel link:",
    placeholder="paste a YouTube channel link (@handle, /channel/…) — options appear after pasting",
    hint="YouTube channel → Create cache: loads every video on the ticked tabs into the project as a "
         "placeholder record without downloading anything. Download only the ones you want later on "
         "Videos & Transcripts.",
    detect=_channel_detect,
    suggest_name=_channel_suggest,
    options="channel_tabs",
    browse=None,
    create_label="Create cache",
))
