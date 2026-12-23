"""main_window.py - Archive Studio shell: welcome/open, sidebar nav, log dock, task runner."""
from __future__ import annotations

import os
import time

from PySide6.QtCore import QPoint, Qt, QSize, QTimer, QUrl
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (QApplication, QDialog, QDockWidget, QFileDialog, QFormLayout,
                               QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QMainWindow, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton,
                               QStackedWidget, QStatusBar, QVBoxLayout, QWidget, QCheckBox, QGroupBox)

from . import bridge as br
from .page_cards import CardsPage
from .page_download import DownloadPage
from .page_library import LibraryPage
from .page_search import SearchPage
from .page_timeline import TimelinePage
from .page_videos import VideosPage
from .workers import Worker

APP_NAME = br.APP_NAME


def make_icon() -> QIcon:
    ico = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets", "archive_studio.ico")
    if os.path.exists(ico):
        return QIcon(ico)
    pm = QPixmap(64, 64)
    pm.fill(QColor(12, 12, 12))
    p = QPainter(pm)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(224, 160, 48))
    p.drawRoundedRect(8, 12, 48, 40, 6, 6)
    p.setBrush(QColor(12, 12, 12))
    p.drawPolygon([QPoint(25, 21), QPoint(25, 43), QPoint(45, 32)])
    p.end()
    return QIcon(pm)


def _sources_job(log=None):
    """Scan the workspace: index videos, probe each (cached by mtime), attach transcripts."""
    videos = br.rescan()
    out = []
    for v in videos:
        tr = br.read_transcript(v)
        sp = br.speaker_summary(v)
        spk = f" · {sp['speaker_count']} spk" if sp else ""
        out.append({**v, "tr_chars": (f"{len(tr):,} chars" if tr else "") + spk,
                    "speaker_count": sp["speaker_count"] if sp else 0})
        if log:
            log(f"  {v['date']}  {v['title'][:70]}  {v.get('probe', {}).get('w')}×{v.get('probe', {}).get('h')}"
                + ("" if v.get("has_transcript") else "   (no transcript)")
                + (f"   [{sp['speaker_count']} speakers]" if sp else ""))
    return out


class NewArchiveDialog(QDialog):
    """Create a new archive folder: name + location, optional Transcripts sub-folder."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("New archive")
        self.setMinimumWidth(600)
        self.path: str | None = None
        self.channel_urls: list[str] = []        # channel links pasted into the dialog (optional)
        self.channel_tabs: list[str] = []        # ticked channel tabs (videos / shorts / streams / playlists)
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("e.g.  My Channel Archive")
        pref_parent = br.settings()["new_archive_parent"]          # Settings → Behaviour & Paths
        if pref_parent and os.path.isdir(pref_parent):
            default_loc = pref_parent
        elif br.ROOT:
            default_loc = os.path.dirname(br.ROOT.rstrip("\\/"))
        else:
            default_loc = os.path.join(os.path.expanduser("~"), "Videos")
            if not os.path.isdir(default_loc):
                default_loc = os.path.expanduser("~")
        self.loc_edit = QLineEdit(default_loc)
        btn_browse = QPushButton("Browse…")
        btn_browse.clicked.connect(self._browse)
        loc_row = QHBoxLayout()
        loc_row.addWidget(self.loc_edit, 1)
        loc_row.addWidget(btn_browse)
        self.chk_tr = QCheckBox("Create a Transcripts\\ sub-folder (downloads and Whisper write here)")
        self.chk_tr.setChecked(True)
        self.lbl_preview = QLabel("")
        self.lbl_preview.setStyleSheet("color:#9a9a9a;")
        self.lbl_preview.setWordWrap(True)
        self.name_edit.textChanged.connect(self._preview)
        self.loc_edit.textChanged.connect(self._preview)
        self._preview()

        # optional: start the archive from a YouTube channel. The tab options stay hidden until a
        # channel link is pasted into the field.
        self.ch_edit = QLineEdit()
        self.ch_edit.setPlaceholderText("optional — paste a YouTube channel link (@handle, /channel/…); "
                                        "options appear after pasting")
        self.ch_edit.setToolTip("Paste a YouTube channel URL. Its videos are listed as placeholder records "
                                "(nothing is downloaded); you pick what to download later on Videos & Transcripts.")
        self.ch_edit.textChanged.connect(self._queue_channel_detect)
        self.ch_box = QGroupBox("YouTube channel detected — what should be listed?")
        ch_lay = QVBoxLayout(self.ch_box)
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
                ("playlists", "Every playlist on the channel — /playlists (a video can repeat across playlists)")):
            cb = QCheckBox(br.YT_TAB_LABELS[key])
            cb.setToolTip(tip)
            cb.toggled.connect(self._queue_channel_detect)
            self.chk_tabs[key] = cb
            ch_row.addWidget(cb)
        ch_row.addStretch()
        ch_lay.addLayout(ch_row)
        ch_note = QLabel("Every video on the ticked tabs becomes a placeholder record in the new archive — "
                         "nothing is downloaded now. On Videos & Transcripts you can download only the ones "
                         "you want, and “Refresh channel” lists new uploads later.")
        ch_note.setWordWrap(True)
        ch_note.setStyleSheet("color:#888; font-size:8.5pt;")
        ch_lay.addWidget(ch_note)
        self.ch_box.setVisible(False)
        self._ch_shown = False
        self._ch_timer = QTimer(self)
        self._ch_timer.setSingleShot(True)
        self._ch_timer.setInterval(300)
        self._ch_timer.timeout.connect(self._detect_channel)

        form = QFormLayout()
        form.addRow("Archive name:", self.name_edit)
        form.addRow("Location:", loc_row)
        form.addRow("", self.chk_tr)
        form.addRow("", self.lbl_preview)
        form.addRow("YouTube channel:", self.ch_edit)

        btn_cancel = QPushButton("Cancel")
        btn_cancel.clicked.connect(self.reject)
        btn_create = QPushButton("Create archive")
        btn_create.setObjectName("primary")
        btn_create.setDefault(True)
        btn_create.clicked.connect(self._create)
        btns = QHBoxLayout()
        btns.addStretch()
        btns.addWidget(btn_cancel)
        btns.addWidget(btn_create)

        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("A new archive is just a folder for videos. You can download into it from "
                             "YouTube and other sites, import local files, or drop videos in yourself."))
        lay.addSpacing(6)
        lay.addLayout(form)
        lay.addWidget(self.ch_box)
        lay.addSpacing(8)
        lay.addLayout(btns)

    # ---- optional YouTube channel (options appear only after a channel link is pasted) ----
    def _queue_channel_detect(self):
        if hasattr(self, "_ch_timer"):
            self._ch_timer.start()

    def _detected_channels(self) -> list[dict]:
        lines = [l.strip() for l in self.ch_edit.text().splitlines() if l.strip()]
        out = []
        for l in lines:
            info = br.youtube_channel_info(l)
            if info:
                out.append(info)
            elif l.startswith("@"):                    # typing "@na" — half a handle, ignore quietly
                continue
            else:
                out.append(None)
        return [i for i in out if i] if out else []

    def _selected_tabs(self) -> list[str]:
        return [t for t in br.YT_CHANNEL_TABS if self.chk_tabs[t].isChecked()]

    def _apply_tab_checks(self, tabs):
        for key, cb in self.chk_tabs.items():
            cb.blockSignals(True)
            cb.setChecked(key in tabs)
            cb.blockSignals(False)

    def _detect_channel(self):
        chans = self._detected_channels()
        if not chans:
            self.ch_box.setVisible(False)
            self._ch_shown = False
            return
        names = ", ".join(c["name"] for c in chans[:4]) + (f" (+{len(chans) - 4} more)" if len(chans) > 4 else "")
        self.lbl_channel.setText(("YouTube channels: " if len(chans) > 1 else "YouTube channel: ") + names
                                 + " — tick what to list:")
        if not self._ch_shown:            # first detection: preselect from the URL or the last choice;
            #                               afterwards the user's ticks are left alone
            explicit = [c["tab"] for c in chans if c.get("tab")]
            tabs = sorted(set(explicit)) if explicit else br.settings()["dl_tabs"]
            self._apply_tab_checks(tabs or ["videos"])
            self._ch_shown = True
        self.ch_box.setVisible(True)
        self.adjustSize()

    def _browse(self):
        d = QFileDialog.getExistingDirectory(self, "Choose location", self.loc_edit.text().strip() or os.path.expanduser("~"))
        if d:
            self.loc_edit.setText(d)

    def _preview(self):
        name = self.name_edit.text().strip()
        loc = self.loc_edit.text().strip()
        self.lbl_preview.setText(f"Will create:  {os.path.join(loc, name)}" if name and loc else "")

    def _create(self):
        channel_text = self.ch_edit.text().strip()
        chans = self._detected_channels() if channel_text else []
        if channel_text and not chans:
            QMessageBox.information(self, "Not a channel link",
                                    "The YouTube channel field doesn't contain a recognised channel link "
                                    "(use youtube.com/@handle, /channel/…, /c/… or /user/…).\n\n"
                                    "Clear the field to create a normal archive, or paste a channel link.")
            return
        tabs: list[str] = []
        if chans:
            tabs = self._selected_tabs()
            if not tabs:
                QMessageBox.information(self, "No channel tabs",
                                        "Tick at least one of Videos, Shorts, Live streams or Playlists for the "
                                        "YouTube channel — or clear the channel field.")
                return
        try:
            self.path = br.create_archive(self.loc_edit.text().strip(), self.name_edit.text().strip(),
                                          self.chk_tr.isChecked())
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "Cannot create archive", str(e))
            return
        if chans:
            self.channel_urls = [c["base"] for c in chans]
            self.channel_tabs = tabs
            try:
                br.save_settings({"dl_tabs": tabs})    # remember the tick choice
            except Exception:  # noqa: BLE001
                pass
        self.accept()


class WelcomePage(QWidget):
    def __init__(self, win):
        super().__init__(win)
        self.win = win
        title = QLabel(APP_NAME)
        title.setStyleSheet("font-family:'Bahnschrift'; font-size:34pt; font-weight:300; color:#f0ede8;")
        sub = QLabel("Search an archive of videos by what is said, cut sentence-accurate clips,\n"
                     "make title cards, arrange them on a timeline and export a finished master.")
        sub.setStyleSheet("color:#9a9a9a; font-size:11pt;")
        sub.setAlignment(Qt.AlignCenter)
        btn_new = QPushButton("Create new archive…")
        btn_new.setObjectName("primary")
        btn_new.setMinimumHeight(40)
        btn_new.setMinimumWidth(210)
        btn_new.clicked.connect(win.new_archive_dialog)
        btn_folder = QPushButton("Open archive folder…")
        btn_folder.setMinimumHeight(40)
        btn_folder.setMinimumWidth(210)
        btn_folder.clicked.connect(win.open_folder_dialog)
        btn_single = QPushButton("Open a single video…")
        btn_single.setMinimumHeight(40)
        btn_single.setMinimumWidth(210)
        btn_single.clicked.connect(win.open_single_dialog)
        hint = QLabel("An archive folder is any folder of videos (optionally with a Transcripts\\ sub-folder).\n"
                      "Create one and download from YouTube or other sites, import local files, or drop videos in.\n"
                      "A single video works without transcripts — Whisper transcribes it on demand.")
        hint.setStyleSheet("color:#777; font-size:9.5pt;")
        hint.setAlignment(Qt.AlignCenter)

        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(btn_new)
        row.addSpacing(12)
        row.addWidget(btn_folder)
        row.addSpacing(12)
        row.addWidget(btn_single)
        row.addStretch()

        last = br.last_target()
        extra = QVBoxLayout()
        extra.setAlignment(Qt.AlignCenter)
        recents = br.recent_folders()
        if recents:
            cap = QLabel("Recent archives")
            cap.setStyleSheet("color:#777;")
            extra.addWidget(cap, 0, Qt.AlignCenter)
            for r in recents[:5]:
                label = (os.path.basename(r.rstrip("\\/")) or r) + f"   —   {r}"
                btn = QPushButton(label)
                btn.setToolTip(r)
                btn.setMaximumWidth(620)
                btn.clicked.connect(lambda _=False, path=r: win.open_target(path, None))
                extra.addWidget(btn, 0, Qt.AlignCenter)
        elif last:
            p = last.get("single") or last.get("root")
            btn_last = QPushButton(f"Reopen last:  {p}")
            btn_last.setToolTip(p)
            btn_last.clicked.connect(lambda: win.open_target(last["root"], last.get("single")))
            extra.addWidget(btn_last, 0, Qt.AlignCenter)

        lay = QVBoxLayout(self)
        lay.addStretch(2)
        lay.addWidget(title, 0, Qt.AlignCenter)
        lay.addSpacing(10)
        lay.addWidget(sub, 0, Qt.AlignCenter)
        lay.addSpacing(34)
        lay.addLayout(row)
        lay.addSpacing(16)
        lay.addLayout(extra)
        lay.addSpacing(30)
        lay.addWidget(hint, 0, Qt.AlignCenter)
        lay.addStretch(3)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowIcon(make_icon())
        self.resize(1520, 940)
        self._worker: Worker | None = None
        self._busy = False
        self._library: list[dict] = []
        self._sources_loaded = False
        self._pending_catalogue: tuple[list[str], list[str]] | None = None

        # ---- pages
        self.search_page = SearchPage(self)
        self.library_page = LibraryPage(self)
        self.timeline = TimelinePage(self)
        self.cards_page = CardsPage(self)
        self.videos_page = VideosPage(self)
        self.download_page = DownloadPage(self)
        # nav order: Import -> Videos -> Title Cards -> Search & Cut -> Clip Library -> Timeline
        self.pages = [self.download_page, self.videos_page, self.cards_page, self.search_page,
                      self.library_page, self.timeline]
        self.stack = QStackedWidget()
        for p in self.pages:
            self.stack.addWidget(p)

        self.nav = QListWidget()
        self.nav.setFixedWidth(172)
        self.nav.setObjectName("nav")
        self.nav.setIconSize(QSize(0, 0))
        for label in ("Import & Download", "Videos & Transcripts", "Title Cards", "Search & Cut",
                      "Clip Library", "Timeline & Export"):
            self.nav.addItem(QListWidgetItem("  " + label))
        self.nav.currentRowChanged.connect(self.stack.setCurrentIndex)
        self.nav.setCurrentRow(0)

        self.workspace = QWidget()
        h = QHBoxLayout(self.workspace)
        h.setContentsMargins(8, 8, 8, 6)
        h.setSpacing(10)
        h.addWidget(self.nav)
        h.addWidget(self.stack, 1)

        self.welcome = WelcomePage(self)
        self.root_stack = QStackedWidget()
        self.root_stack.addWidget(self.welcome)
        self.root_stack.addWidget(self.workspace)
        self.setCentralWidget(self.root_stack)

        # ---- log dock
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(4000)
        self.log_view.setStyleSheet("font-family:Consolas,monospace; font-size:9.5pt; background:#141414;")
        dock = QDockWidget("Task log", self)
        dock.setObjectName("logdock")
        dock.setWidget(self.log_view)
        dock.setFeatures(QDockWidget.DockWidgetMovable | QDockWidget.DockWidgetFloatable)
        self.addDockWidget(Qt.BottomDockWidgetArea, dock)
        self.log_dock = dock
        self.resizeDocks([dock], [120], Qt.Vertical)
        dock.setVisible(bool(br.settings()["show_task_log"]))     # Settings → Behaviour & Paths

        # ---- status bar
        sb = QStatusBar()
        self.status_label = QLabel("Ready")
        self.status_label.setStyleSheet("color:#bbb;")
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setFixedWidth(140)
        self.progress.setVisible(False)
        sb.addWidget(self.status_label, 1)
        sb.addPermanentWidget(self.progress)
        self.setStatusBar(sb)

        # ---- menu
        m_file = self.menuBar().addMenu("&File")
        act_new = QAction("New archive…", self)
        act_new.setShortcut("Ctrl+N")
        act_new.triggered.connect(self.new_archive_dialog)
        act_folder = QAction("Open archive folder…", self)
        act_folder.setShortcut("Ctrl+O")
        act_folder.triggered.connect(self.open_folder_dialog)
        act_single = QAction("Open single video…", self)
        act_single.setShortcut("Ctrl+Shift+O")
        act_single.triggered.connect(self.open_single_dialog)
        act_dl = QAction("Import & Download…", self)
        act_dl.triggered.connect(self.goto_downloads)
        act_build = QAction("Open build folder", self)
        act_build.triggered.connect(self._open_build_folder)
        act_quit = QAction("Exit", self)
        act_quit.triggered.connect(self.close)
        m_file.addAction(act_new)
        m_file.addAction(act_folder)
        m_file.addAction(act_single)
        m_file.addSeparator()
        m_file.addAction(act_dl)
        m_file.addAction(act_build)
        m_file.addSeparator()
        m_file.addAction(act_quit)
        m_view = self.menuBar().addMenu("&View")
        act_log = self.log_dock.toggleViewAction()
        act_log.setText("Task log")
        m_view.addAction(act_log)
        m_settings = self.menuBar().addMenu("&Settings")
        act_tr = QAction("Settings…", self)
        act_tr.setShortcut("Ctrl+,")
        act_tr.triggered.connect(self.open_settings)
        m_settings.addAction(act_tr)
        m_help = self.menuBar().addMenu("&Help")
        act_about = QAction("About", self)
        act_about.triggered.connect(self._about)
        m_help.addAction(act_about)

        self.append_log(f"{APP_NAME} ready.")
        self.download_page.set_workspace(None)
        self._show_workspace(False)

    def open_settings(self):
        """Settings menu → tabbed dialog (transcription, downloads, editing defaults, cards, export, behaviour)."""
        from .settings_dialog import SettingsDialog
        old_out = br.settings()["tl_out_name"]
        dlg = SettingsDialog(self)
        if dlg.exec():
            s = br.settings()
            self.log_dock.setVisible(bool(s["show_task_log"]))
            if self.timeline.ed_out.text().strip() in ("", old_out):
                self.timeline.ed_out.setText(s["tl_out_name"])      # adopt the new default
            if self.timeline.items:
                self.timeline._update_totals()                      # target runtime may have changed
            msg = ("Settings saved — Whisper " + s["whisper_model"] + " · " + s["whisper_device"] + " · " +
                   ("speaker labels" if s["transcribe_mode"] == "speakers" else "text only"))
            self.status_msg(msg)
            self.append_log(msg)

    # ------------------------------------------------------------------ workspace
    def _show_workspace(self, on: bool):
        self.root_stack.setCurrentIndex(1 if on else 0)
        self.nav.setEnabled(on)

    def open_folder_dialog(self):
        start = br.ROOT or os.path.expanduser("~")
        d = QFileDialog.getExistingDirectory(self, "Open archive folder", start)
        if d:
            self.open_target(d, None)

    def open_single_dialog(self):
        start = br.ROOT or os.path.expanduser("~")
        p, _ = QFileDialog.getOpenFileName(self, "Open a single video", start,
                                           "Video (*.mp4 *.mov *.mkv *.webm *.m4v)")
        if p:
            self.open_target(os.path.dirname(p), p)

    def new_archive_dialog(self):
        """File → New archive…: create a folder, open it, and land on Import & Download."""
        if self._busy:
            QMessageBox.information(self, "Busy", "Wait for the running task to finish first.")
            return
        dlg = NewArchiveDialog(self)
        if dlg.exec() == QDialog.Accepted and dlg.path:
            self.append_log(f"New archive created: {dlg.path}")
            if dlg.channel_urls:
                self._pending_catalogue = (list(dlg.channel_urls), list(dlg.channel_tabs))
            self.open_target(dlg.path, None)
            if not dlg.channel_urls:
                self.goto_downloads()        # with a channel: stay on Videos & Transcripts (placeholders arrive next)

    def open_target(self, root: str, single: str | None = None):
        if self._busy:
            QMessageBox.information(self, "Busy", "Wait for the running task to finish before switching workspace.")
            return
        try:
            br.set_root(root, single, log=self.append_log)
        except Exception as e:  # noqa: BLE001
            QMessageBox.critical(self, "Cannot open", str(e))
            return
        # reset per-workspace state
        for pg in (self.search_page, self.library_page, self.videos_page):
            if pg.player.player.playbackState() != 0:
                pg.player.player.stop()
        for pg in (self.library_page, self.videos_page):
            pg.player.player.setSource(QUrl())
        self.timeline.items = []
        self.timeline._uid = 0
        self.timeline._rebuild()
        self.timeline.last_out = None
        self.search_page.hits = []
        self.search_page.cands = []
        self.search_page.tbl_hits.setRowCount(0)
        self.search_page.tbl_cands.setRowCount(0)
        self.search_page.lbl_status.setText("Type a phrase and press Enter. Transcript search is instant; Locate runs Whisper to get word-accurate timecodes.")
        self.library_page.ed_filter.clear()
        self.setWindowTitle(f"{APP_NAME} — {br.workspace_label()}")
        self.download_page.set_workspace(br.ROOT)
        self._show_workspace(True)
        self.nav.setCurrentRow(self.pages.index(self.videos_page))
        self.refresh_library()
        self._sources_loaded = False
        self.run_task("Scanning workspace", _sources_job, self._sources_done, quiet=True)

    def _open_build_folder(self):
        br.open_folder(br.BUILD)

    def _sources_done(self, videos):
        self._sources_loaded = True
        self.videos_page.set_videos(videos)
        n_tr = sum(1 for v in videos if v.get("has_transcript"))
        self.append_log(f"Workspace loaded: {len(videos)} video(s), {n_tr} with transcripts.")
        self.status_label.setText(f"Ready — {len(self._library)} clips, {len(videos)} source video(s), "
                                  f"{n_tr} transcript(s)")
        pending = getattr(self, "_pending_catalogue", None)
        if pending:
            self._pending_catalogue = None
            urls, tabs = pending
            self.goto_page(self.videos_page)
            self.run_task("Listing YouTube channel videos (no downloads)", br.catalogue_add_channels,
                          self._catalogued_from_new, br.ROOT, urls, tabs)

    def _catalogued_from_new(self, res: dict):
        msg = (f"Listed {res.get('listed', 0)} video(s) on the channel — {res.get('added', 0)} placeholder(s) "
               f"added · nothing downloaded. Pick what to download on Videos & Transcripts.")
        self.append_log(msg)
        self.status_label.setText(msg)
        self.goto_page(self.videos_page)
        self.reload_sources()

    def reload_sources(self):
        """Re-run the scan (e.g. after transcribing a video) without touching clips."""
        return self.run_task("Refreshing sources", _sources_job, self._sources_done, quiet=True)

    def refresh_library(self):
        self._library = br.library()
        self.library_page.set_clips(self._library)
        return self._library

    def next_clip_order(self) -> int:
        orders = [c.get("order", 0) for c in self._library] or [0]
        return int(max(orders)) + 1

    def status_msg(self, msg: str):
        self.status_label.setText(msg)

    def log(self, msg: str):
        self.append_log(msg)

    def append_log(self, msg: str):
        ts = time.strftime("%H:%M:%S")
        self.log_view.appendPlainText(f"[{ts}] {msg}")
        sb = self.log_view.verticalScrollBar()
        sb.setValue(sb.maximum())

    def run_task(self, label: str, fn, on_done=None, *args, quiet: bool = False,
                 on_progress=None, **kwargs) -> bool:
        if self._busy:
            if not quiet:
                QMessageBox.information(self, "Busy", "A task is already running. Wait for it to finish "
                                                       "(progress is shown in the status bar and Task log).")
            return False
        self._busy = True
        self.status_label.setText(label + " …")
        self.progress.setVisible(True)
        self.append_log(label + " …")
        w = Worker(fn, *args, **kwargs)
        w.log.connect(self.append_log)
        if on_progress is not None:
            w.progress.connect(on_progress)
        w.done.connect(lambda res: self._task_done(label, res, on_done))
        w.failed.connect(lambda err: self._task_failed(label, err))
        self._worker = w
        w.start()
        return True

    def _task_done(self, label, res, on_done):
        self.progress.setVisible(False)
        self._busy = False
        self._worker = None
        try:
            if on_done:
                on_done(res)
        except Exception as e:  # noqa: BLE001
            self.append_log(f"ERROR while handling result of {label}: {e}")
            QMessageBox.warning(self, "Error", f"{label}: {e}")
        if self.status_label.text().endswith("…"):
            self.status_label.setText(label + " — done")

    def _task_failed(self, label, err):
        self.progress.setVisible(False)
        self._busy = False
        self._worker = None
        self.download_page.btn_stop.setEnabled(False)
        self.append_log(f"✗ {label} FAILED:\n{err}")
        self.status_label.setText(label + " — failed (see Task log)")
        short = err.splitlines()[0] if err else "unknown error"
        QMessageBox.critical(self, f"{label} failed", short + "\n\nFull details are in the Task log.")

    # ------------------------------------------------------------------ navigation
    def goto_page(self, page):
        self.nav.setCurrentRow(self.pages.index(page))

    def goto_search(self, phrase: str):
        self.goto_page(self.search_page)
        self.search_page.set_phrase(phrase)

    def goto_search_ready(self):
        self.goto_page(self.search_page)
        if not br.video_list():
            self.search_page.lbl_status.setText("No transcripts yet — press “Locate (ASR)” and Whisper will "
                                                "transcribe on demand.")
        else:
            self.search_page.lbl_status.setText(f"{len(br.video_list())} video(s) ready to search. "
                                                "Type a phrase and press Enter.")

    def goto_downloads(self):
        self.goto_page(self.download_page)

    def goto_transcript(self, video: dict):
        self.goto_page(self.videos_page)
        self.videos_page.goto(video)

    def _about(self):
        QMessageBox.about(self, APP_NAME,
                          f"<b>{APP_NAME}</b><br>Desktop front-end for a local video-archive pipeline."
                          "<br><br>Create an archive or open a folder / single video. Download videos from YouTube "
                          "and other sites (yt-dlp) with subtitles turned into transcripts, import local files, "
                          "then search transcripts → locate phrases with word-level Whisper timestamps → cut "
                          "1080p clips (full frame / blur-fill / audio-over-card) → title cards → timeline "
                          "assembly → loudness-normalised master + SRT."
                          f"<br><br>Workspace: {br.ROOT or '—'}")

    def closeEvent(self, event):
        if self._worker is not None and self._worker.isRunning():
            r = QMessageBox.question(self, "Task running",
                                     "A task is still running. Quit anyway?\n(The ffmpeg/Whisper/download job will be abandoned.)")
            if r != QMessageBox.Yes:
                event.ignore()
                return
            br.cancel_download()
        event.accept()
