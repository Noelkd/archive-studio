"""page_download.py - Import & Download: new archive, YouTube/site downloads (yt-dlp), local file import.

Kept deliberately simple: destination, URL box, Download / Stop / Import buttons. Quality, limits,
subtitles and auto-transcribe live in Settings → Import & Download.
"""
from __future__ import annotations

import sys

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QCheckBox, QFileDialog, QGroupBox, QHBoxLayout, QLabel, QMessageBox,
                               QPlainTextEdit, QProgressBar, QPushButton, QVBoxLayout, QWidget)

from . import bridge as br


class DownloadPage(QWidget):
    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self._busy = False

        self.lbl_dest = QLabel("No archive open.")
        self.lbl_dest.setWordWrap(True)
        self.lbl_dest.setStyleSheet("color:#d8c08a; font-weight:600;")
        btn_new = QPushButton("New archive…")
        btn_new.clicked.connect(self.win.new_archive_dialog)
        btn_open = QPushButton("Open archive folder…")
        btn_open.clicked.connect(self.win.open_folder_dialog)
        dest_row = QHBoxLayout()
        dest_row.addWidget(QLabel("Destination:"))
        dest_row.addWidget(self.lbl_dest, 1)
        dest_row.addWidget(btn_new)
        dest_row.addWidget(btn_open)

        self.ed_urls = QPlainTextEdit()
        self.ed_urls.setPlaceholderText(
            "Paste one URL per line — a YouTube video, playlist or channel (@handle), or a link from "
            "Vimeo, X/Twitter, TikTok, Twitch, Facebook, Instagram, SoundCloud, a podcast feed, "
            "or a direct .mp4 / .mp3 link.\n\n"
            "https://www.youtube.com/watch?v=…\n"
            "https://www.youtube.com/@channelname/videos\n"
            "https://vimeo.com/…")
        self.ed_urls.setFixedHeight(170)
        self.ed_urls.textChanged.connect(self._queue_channel_detect)

        # ---- YouTube channel options: shown only while the box contains a channel URL ----
        self.channel_box = QGroupBox("YouTube channel detected — what should be cached?")
        ch_lay = QVBoxLayout(self.channel_box)
        ch_lay.setContentsMargins(10, 8, 10, 8)
        self.lbl_channel = QLabel("")
        self.lbl_channel.setWordWrap(True)
        self.lbl_channel.setStyleSheet("color:#d8c08a;")
        ch_lay.addWidget(self.lbl_channel)
        ch_row = QHBoxLayout()
        self.chk_tabs: dict[str, QCheckBox] = {}
        for key, tip in (
                ("videos", "The channel's Videos tab — /videos (regular uploads)"),
                ("shorts", "The channel's Shorts tab — /shorts"),
                ("streams", "Past live streams — /streams (also what a /live link points at)"),
                ("playlists", "Every playlist on the channel — /playlists (downloads all videos in each "
                              "playlist; videos can repeat across playlists)")):
            cb = QCheckBox(br.YT_TAB_LABELS[key])
            cb.setToolTip(tip)
            cb.toggled.connect(self._queue_channel_detect)
            self.chk_tabs[key] = cb
            ch_row.addWidget(cb)
        ch_row.addStretch()
        ch_lay.addLayout(ch_row)
        ch_note = QLabel("Create cache loads every video on the ticked tabs into this project as placeholder "
                         "records — nothing is downloaded; download the ones you want on Videos & Transcripts. "
                         "A pasted tab link (…/shorts) preselects that tab; otherwise your last choice is "
                         "remembered.")
        ch_note.setWordWrap(True)
        ch_note.setStyleSheet("color:#888; font-size:8.5pt;")
        ch_lay.addWidget(ch_note)
        self.channel_box.setVisible(False)
        self._chan_shown = False
        self._chan_timer = QTimer(self)
        self._chan_timer.setSingleShot(True)
        self._chan_timer.setInterval(350)
        self._chan_timer.timeout.connect(self._detect_channels)

        self.btn_download = QPushButton("Download")
        self.btn_download.setObjectName("primary")
        self.btn_download.setMinimumHeight(34)
        self.btn_download.setMinimumWidth(130)
        self.btn_download.clicked.connect(self._download)
        self.btn_stop = QPushButton("Stop")
        self.btn_stop.setEnabled(False)
        self.btn_stop.clicked.connect(self._stop)
        btn_import = QPushButton("Import local videos…")
        btn_import.setToolTip("Copy video files from this PC into the archive folder")
        btn_import.clicked.connect(self._import)
        self.btn_import = btn_import
        brow = QHBoxLayout()
        brow.addWidget(self.btn_download)
        brow.addWidget(self.btn_stop)
        brow.addSpacing(18)
        brow.addWidget(btn_import)
        brow.addStretch()
        self.lbl_opts = QLabel("Quality / limit / subtitles: Settings → Import & Download")
        self.lbl_opts.setStyleSheet("color:#777; font-size:8.5pt;")
        brow.addWidget(self.lbl_opts)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setFixedHeight(16)
        self.lbl_cur = QLabel("")
        self.lbl_cur.setStyleSheet("color:#9a9a9a;")
        self.lbl_cur.setWordWrap(True)
        self.lbl_info = QLabel("")
        self.lbl_info.setStyleSheet("color:#777;")
        self.lbl_info.setWordWrap(True)
        self.lbl_info.setTextInteractionFlags(Qt.TextSelectableByMouse)

        box = QGroupBox("Download from the web  (YouTube, playlists, channels, Vimeo, X, TikTok, direct links …)")
        bl = QVBoxLayout(box)
        bl.setContentsMargins(10, 8, 10, 10)
        bl.addWidget(self.ed_urls)
        bl.addWidget(self.channel_box)
        bl.addLayout(brow)
        bl.addWidget(self.progress)
        bl.addWidget(self.lbl_cur)

        lay = QVBoxLayout(self)
        lay.addLayout(dest_row)
        lay.addWidget(box)
        lay.addWidget(self.lbl_info)
        lay.addStretch()

    # ---------------------------------------------------------------- state
    def set_workspace(self, root: str | None):
        self.lbl_dest.setText(root or "No archive open — create one or open an archive folder first.")
        ok = bool(root)
        for w in (self.btn_download, self.btn_import):
            w.setEnabled(ok)
        ver = br.ytdlp_version()
        self.lbl_info.setText(
            f"yt-dlp {ver} · ffmpeg ready · YouTube downloads use the EJS JS solver (needs Deno/Node on PATH). "
            f"Files are saved to the archive root; subtitles become transcripts."
            if ver else f'yt-dlp is not installed — run: "{sys.executable}" -m pip install yt-dlp')

    def _catalogue_channels(self, ch_urls, tabs):
        """Create the cache: load the channel's videos into the project as placeholders — no media is downloaded."""
        self.progress.setValue(0)
        self.lbl_cur.setText("Creating cache from channel (no downloads)…")
        ok = self.win.run_task("Creating cache from YouTube channel (no downloads)", br.catalogue_add_channels,
                               self._catalogued, br.ROOT, ch_urls, tabs)

    def _catalogued(self, res: dict):
        if res.get("listed", 0) == 0:
            msg = (f"No videos found on the ticked tab(s) for {', '.join(res.get('channels') or ['the channel'])} — "
                   f"the channel is saved; tick other tabs (e.g. Videos) and try again.")
        else:
            msg = (f"Cache created: {res.get('listed', 0)} video(s) on the channel loaded into the project as "
                   f"placeholders ({res.get('added', 0)} new, {res.get('updated', 0)} refreshed) · nothing "
                   f"downloaded. Pick what to download on Videos & Transcripts.")
        self.win.log(msg)
        self.win.status_msg(msg)
        self.lbl_cur.setText(msg)
        self.progress.setValue(0)
        self.win.goto_page(self.win.videos_page)
        self.win.reload_sources()

    def _on_progress(self, d: dict):
        if d.get("event"):           # live-refresh signal (transcript / clip written), not download %
            return
        pct = float(d.get("pct") or 0.0)
        self.progress.setValue(int(max(0, min(100, pct))))
        parts = [d.get("file") or "", f"{pct:.1f}%"]
        if d.get("speed"):
            parts.append(str(d["speed"]))
        if d.get("eta"):
            parts.append("ETA " + str(d["eta"]))
        self.lbl_cur.setText("   ·   ".join(p for p in parts if p))

    # ---------------------------------------------------------------- YouTube channel detection
    def _queue_channel_detect(self):
        if hasattr(self, "_chan_timer"):
            self._chan_timer.start()

    def _detected_channels(self) -> list[dict]:
        urls = [u.strip() for u in self.ed_urls.toPlainText().splitlines()
                if u.strip() and not u.strip().startswith("#")]
        return [info for info in (br.youtube_channel_info(u) for u in urls) if info]

    def _apply_tab_checks(self, tabs):
        with_block = True
        for key, cb in self.chk_tabs.items():
            try:
                cb.blockSignals(with_block)
            except TypeError:
                pass
            cb.setChecked(key in tabs)
            cb.blockSignals(False)

    def _selected_tabs(self) -> list[str]:
        return [t for t in br.YT_CHANNEL_TABS if self.chk_tabs[t].isChecked()]

    def _detect_channels(self):
        """Show / hide the channel-tab options; preselect tabs from the URL or the last choice."""
        chans = self._detected_channels()
        if not chans:
            self.channel_box.setVisible(False)
            self._chan_shown = False
            return
        names = ", ".join(c["name"] for c in chans[:4]) + (f" (+{len(chans) - 4} more)" if len(chans) > 4 else "")
        self.lbl_channel.setText(("YouTube channels: " if len(chans) > 1 else "YouTube channel: ")
                                 + names + " — tick what to cache:")
        if not self._chan_shown:                  # first detection: preselect from the URL or the last choice;
            #                                       afterwards the user's ticks are left alone
            tabs = br.channel_default_tabs(chans, br.settings()["dl_tabs"])
            self._apply_tab_checks(tabs)
            self._chan_shown = True
        self.channel_box.setVisible(True)

    # ---------------------------------------------------------------- actions
    def _download(self):
        if not br.ROOT:
            QMessageBox.information(self, "No archive", "Create a new archive or open an archive folder first.")
            return
        urls = [u.strip() for u in self.ed_urls.toPlainText().splitlines() if u.strip()]
        if not urls:
            QMessageBox.information(self, "No URL", "Paste at least one URL.")
            return
        st = br.settings()
        channel_tabs = None
        if self._detected_channels():
            channel_tabs = self._selected_tabs()
            if not channel_tabs:
                QMessageBox.information(self, "No channel tabs",
                                        "Tick at least one of Videos, Shorts, Live streams or Playlists for "
                                        "the YouTube channel link.")
                return
            br.save_settings({"dl_tabs": channel_tabs})     # remember the choice for next time
            # A channel: catalogue it (placeholder records, no downloads) unless the user says otherwise.
            ch_urls = [u for u in urls if br.youtube_channel_info(u)]
            try:
                has_media = bool(br.all_videos()) or bool(br.read_catalogue()["entries"])
            except Exception:  # noqa: BLE001
                has_media = False
            box = QMessageBox(self)
            box.setWindowTitle("YouTube channel")
            box.setIcon(QMessageBox.Question)
            box.setText("Create cache instead of downloading everything?")
            box.setInformativeText(
                "Create cache loads every video on the channel into the project as a placeholder record "
                "(takes a few seconds, downloads nothing). The placeholders appear under Videos & Transcripts, "
                "where you pick the ones to download — and “Refresh channel” adds new uploads later without "
                "downloading them.\n\nOr download the whole channel now as before.")
            btn_cat = box.addButton("Create cache", QMessageBox.AcceptRole)
            btn_all = box.addButton("Download everything now", QMessageBox.ActionRole)
            box.addButton(QMessageBox.Cancel)
            box.setDefaultButton(btn_cat if not has_media else btn_all)
            box.exec()
            clicked = box.clickedButton()
            if clicked == btn_cat:
                self._catalogue_channels(ch_urls, channel_tabs)
                return
            if clicked != btn_all:
                return
        if st["auto_transcribe"]:
            self.win.append_log("Note: transcription of downloaded videos runs after each download finishes.")
        self.progress.setValue(0)
        self.lbl_cur.setText("Starting download…")
        ok = self.win.run_task(
            "Downloading", br.download_urls, self._done, urls, br.ROOT,
            st["dl_quality"], st["dl_subs"], st["dl_playlist"], st["dl_max"],
            st["auto_transcribe"], st["whisper_model"], st["whisper_device"], channel_tabs,
            on_progress=self._on_progress)
        if ok:
            self.btn_stop.setEnabled(True)

    def _stop(self):
        br.cancel_download()
        self.lbl_cur.setText("Stopping…")
        self.btn_stop.setEnabled(False)

    def _done(self, res):
        self.btn_stop.setEnabled(False)
        dl = res.get("downloaded", [])
        self.win.reload_sources()
        self.progress.setValue(100 if not res.get("cancelled") else self.progress.value())
        summary = (f"{'Cancelled' if res.get('cancelled') else 'Finished'}: {len(dl)} new video(s), "
                   f"{res.get('transcripts', 0)} transcript(s) from subtitles"
                   + (f", {len(res.get('errors', []))} error(s)" if res.get("errors") else ""))
        self.lbl_cur.setText(summary + (("  ·  " + ", ".join(dl[:4]) + ("…" if len(dl) > 4 else "")) if dl else ""))
        self.win.status_msg(summary)
        if res.get("errors"):
            QMessageBox.warning(self, "Some downloads failed",
                                summary + "\n\n" + "\n".join(e[:200] for e in res["errors"][:5]))
        elif not res.get("cancelled") and dl:
            self.win.goto_search_ready()
            self.win.status_msg(summary + " — go to Search & Cut to find phrases.")

    def _import(self):
        if not br.ROOT:
            QMessageBox.information(self, "No archive", "Create a new archive or open an archive folder first.")
            return
        paths, _ = QFileDialog.getOpenFileNames(self, "Import local videos", br.ROOT,
                                                "Video (*.mp4 *.mov *.mkv *.webm *.m4v)")
        if not paths:
            return
        self.win.run_task("Importing local videos", br.import_local_files, self._imported, paths, br.ROOT)

    def _imported(self, res):
        self.win.reload_sources()
        msg = f"Imported {len(res.get('copied', []))} file(s)" + (
            f", {len(res.get('skipped', []))} already present" if res.get("skipped") else "")
        self.lbl_cur.setText(msg)
        self.win.status_msg(msg)
