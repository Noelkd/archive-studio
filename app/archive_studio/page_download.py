"""page_download.py - Import & Download: new archive, YouTube/site downloads (yt-dlp), local file import."""
from __future__ import annotations

import os

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QGroupBox,
                               QHBoxLayout, QLabel, QMessageBox, QPlainTextEdit, QProgressBar,
                               QPushButton, QSpinBox, QVBoxLayout, QWidget)

from . import bridge as br

QUALITIES = [
    ("Best up to 1080p (mp4)", "1080"),
    ("Best up to 720p (mp4)", "720"),
    ("Best up to 480p (mp4)", "480"),
    ("Best available (any size)", "best"),
]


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
        self.ed_urls.setFixedHeight(130)

        self.cmb_quality = QComboBox()
        for label, _ in QUALITIES:
            self.cmb_quality.addItem(label)
        self.sp_max = QSpinBox()
        self.sp_max.setRange(0, 100000)
        self.sp_max.setValue(0)
        self.sp_max.setSpecialValueText("all")
        self.sp_max.setSuffix(" items")
        self.sp_max.setToolTip("0 = download the whole playlist/channel")
        self.chk_playlist = QCheckBox("Whole playlist / channel")
        self.chk_playlist.setChecked(True)
        self.chk_subs = QCheckBox("Download subtitles (incl. auto-generated) → Transcripts\\<title>.txt")
        self.chk_subs.setChecked(True)
        self.chk_transcribe = QCheckBox("Transcribe videos without subtitles (Whisper)")
        self.cmb_model = QComboBox()
        self.cmb_model.addItems(["medium", "small.en", "large-v3", "large-v2", "base.en"])
        self.cmb_device = QComboBox()
        self.cmb_device.addItems(["cuda", "cpu"])

        row_a = QHBoxLayout()
        row_a.addWidget(QLabel("Quality:"))
        row_a.addWidget(self.cmb_quality)
        row_a.addSpacing(10)
        row_a.addWidget(QLabel("Limit:"))
        row_a.addWidget(self.sp_max)
        row_a.addSpacing(10)
        row_a.addWidget(self.chk_playlist)
        row_a.addStretch()
        row_b = QHBoxLayout()
        row_b.addWidget(self.chk_subs)
        row_b.addStretch()
        row_c = QHBoxLayout()
        row_c.addWidget(self.chk_transcribe)
        row_c.addWidget(self.cmb_model)
        row_c.addWidget(self.cmb_device)
        row_c.addStretch()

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
        bl.addLayout(row_a)
        bl.addLayout(row_b)
        bl.addLayout(row_c)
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
            f"yt-dlp {ver} · ffmpeg ready · YouTube downloads use the EJS JS solver (needs Deno/Node on PATH, "
            f"which is present on this machine). Files are saved to the archive root; subtitles become transcripts."
            if ver else "yt-dlp is not installed — run: tools\\venv\\Scripts\\python.exe -m pip install yt-dlp")

    def _on_progress(self, d: dict):
        pct = float(d.get("pct") or 0.0)
        self.progress.setValue(int(max(0, min(100, pct))))
        parts = [d.get("file") or "", f"{pct:.1f}%"]
        if d.get("speed"):
            parts.append(str(d["speed"]))
        if d.get("eta"):
            parts.append("ETA " + str(d["eta"]))
        self.lbl_cur.setText("   ·   ".join(p for p in parts if p))

    # ---------------------------------------------------------------- actions
    def _download(self):
        if not br.ROOT:
            QMessageBox.information(self, "No archive", "Create a new archive or open an archive folder first.")
            return
        urls = [u.strip() for u in self.ed_urls.toPlainText().splitlines() if u.strip()]
        if not urls:
            QMessageBox.information(self, "No URL", "Paste at least one URL.")
            return
        if not self.chk_playlist.isChecked() and any("list=" in u or "/@" in u or "/playlist" in u for u in urls):
            pass
        if self.chk_transcribe.isChecked():
            self.win.append_log("Note: transcription of downloaded videos runs after each download finishes.")
        self.progress.setValue(0)
        self.lbl_cur.setText("Starting download…")
        ok = self.win.run_task(
            "Downloading", br.download_urls, self._done, urls, br.ROOT,
            QUALITIES[self.cmb_quality.currentIndex()][1], self.chk_subs.isChecked(),
            self.chk_playlist.isChecked(), self.sp_max.value(), self.chk_transcribe.isChecked(),
            self.cmb_model.currentText(), self.cmb_device.currentText(), on_progress=self._on_progress)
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
