"""main_window.py - Archive Studio shell: welcome/open, sidebar nav, log dock, task runner."""
from __future__ import annotations

import os
import time

from PySide6.QtCore import QPoint, Qt, QSize, QTimer, QUrl
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (QApplication, QDialog, QDockWidget, QFileDialog, QFormLayout,
                               QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QMainWindow, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton,
                               QStackedWidget, QStatusBar, QVBoxLayout, QWidget, QCheckBox, QComboBox, QGroupBox)

from . import bridge as br
from . import targets
from .eta import POLL_MS as ETA_POLL_MS, JobEta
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
    """Create a new archive: pick a Target (from targets.TARGETS — Folder or YouTube channel for now),
    name + location, optional Transcripts sub-folder. The Archive name is suggested from the target
    and is always turned into a legal folder name (no  < > : " / \\ | ? * , no trailing dots, not a
    reserved Windows device name)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("New archive")
        self.setMinimumWidth(640)
        self.path: str | None = None
        self.archive_name: str = ""
        self.target_id: str | None = None
        self.target_payload: dict | None = None
        self.channel_urls: list[str] = []        # filled for the YouTube channel target
        self.channel_tabs: list[str] = []
        self.folder_source: str | None = None    # filled for the Folder target when a source folder is given
        self._services = targets.target_types()
        self._name_touched = False
        self._loc_touched = False
        self._auto_name = ""
        self._payload: dict | None = None
        self._ch_shown = False
        self.chk_tabs: dict[str, QCheckBox] = {}

        # ---- Target selector + one input page per registered service ----------------------------
        self.cmb_target = QComboBox()
        for svc in self._services:
            self.cmb_target.addItem(svc.label, svc.id)
        self.lbl_target_hint = QLabel("")
        self.lbl_target_hint.setWordWrap(True)
        self.lbl_target_hint.setStyleSheet("color:#888; font-size:8.5pt;")
        self.lbl_field = QLabel("")
        self.stack = QStackedWidget()
        self._pages: dict[str, dict] = {}
        for svc in self._services:
            page = QWidget()
            pl = QVBoxLayout(page)
            pl.setContentsMargins(0, 0, 0, 0)
            pl.setSpacing(6)
            ed = QLineEdit()
            ed.setPlaceholderText(svc.placeholder)
            ed.setToolTip(svc.hint)
            row = QHBoxLayout()
            row.addWidget(ed, 1)
            if svc.browse == "dir":
                btn = QPushButton("Browse…")
                btn.clicked.connect(lambda _=False, e=ed: self._browse_into(e))
                row.addWidget(btn)
            pl.addLayout(row)
            box = None
            if svc.options == "channel_tabs":
                box = self._build_channel_box()
                pl.addWidget(box)
            self.stack.addWidget(page)
            self._pages[svc.id] = {"ed": ed, "box": box, "svc": svc}
            ed.textChanged.connect(self._queue_target_detect)
        self.cmb_target.currentIndexChanged.connect(self._target_changed)
        self._t_timer = QTimer(self)
        self._t_timer.setSingleShot(True)
        self._t_timer.setInterval(300)
        self._t_timer.timeout.connect(self._detect_target)

        # ---- archive name / location ------------------------------------------------------------
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("e.g.  My Channel Archive  (suggested automatically from the target)")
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
        self.name_edit.textChanged.connect(self._name_changed)
        self.name_edit.textChanged.connect(self._preview)
        self.loc_edit.textChanged.connect(self._loc_changed)
        self.loc_edit.textChanged.connect(self._preview)

        form = QFormLayout()
        form.addRow("Target:", self.cmb_target)
        form.addRow("", self.lbl_target_hint)
        form.addRow(self.lbl_field, self.stack)
        form.addRow("Archive name:", self.name_edit)
        form.addRow("Location:", loc_row)
        form.addRow("", self.chk_tr)
        form.addRow("", self.lbl_preview)

        btn_cancel = QPushButton("Cancel")
        btn_cancel.clicked.connect(self.reject)
        self.btn_create = QPushButton("Create archive")
        self.btn_create.setObjectName("primary")
        self.btn_create.setDefault(True)
        self.btn_create.clicked.connect(self._create)
        btns = QHBoxLayout()
        btns.addStretch()
        btns.addWidget(btn_cancel)
        btns.addWidget(self.btn_create)

        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("A new archive is just a folder for videos. Pick what to build it from — a "
                             "folder or a YouTube channel — then name it and choose where it goes."))
        lay.addSpacing(6)
        lay.addLayout(form)
        lay.addSpacing(8)
        lay.addLayout(btns)

        self._target_changed(self.cmb_target.currentIndex())

    # ---- per-target channel option widgets ---------------------------------------------------
    def _build_channel_box(self) -> QGroupBox:
        self.ch_box = QGroupBox("YouTube channel detected — what should be cached?")
        ch_lay = QVBoxLayout(self.ch_box)
        ch_lay.setContentsMargins(10, 8, 10, 8)
        self.lbl_channel = QLabel("")
        self.lbl_channel.setWordWrap(True)
        self.lbl_channel.setStyleSheet("color:#d8c08a;")
        ch_lay.addWidget(self.lbl_channel)
        ch_row = QHBoxLayout()
        for key, tip in (
                ("videos", "The channel's Videos tab — /videos (regular uploads)"),
                ("shorts", "The channel's Shorts tab — /shorts"),
                ("streams", "Past live streams — /streams (also what a /live link points at)"),
                ("playlists", "Every playlist on the channel — /playlists (a video can repeat across playlists)")):
            cb = QCheckBox(br.YT_TAB_LABELS[key])
            cb.setToolTip(tip)
            cb.toggled.connect(self._queue_target_detect)
            self.chk_tabs[key] = cb
            ch_row.addWidget(cb)
        ch_row.addStretch()
        ch_lay.addLayout(ch_row)
        ch_note = QLabel("Create cache loads every video on the ticked tabs into this project as a placeholder "
                         "record without downloading anything. Pick what to download later on Videos & "
                         "Transcripts; “Refresh channel” adds new uploads without downloading them.")
        ch_note.setWordWrap(True)
        ch_note.setStyleSheet("color:#888; font-size:8.5pt;")
        ch_lay.addWidget(ch_note)
        self.ch_box.setVisible(False)
        return self.ch_box

    # ---- target handling (generic over targets.TARGETS) --------------------------------------
    def _svc(self) -> targets.TargetService:
        return self._services[self.cmb_target.currentIndex()]

    def _field(self) -> dict:
        return self._pages[self._svc().id]

    def _queue_target_detect(self):
        if hasattr(self, "_t_timer"):
            self._t_timer.start()

    def _target_changed(self, idx: int):
        svc = self._svc()
        self.stack.setCurrentIndex(idx)
        self.lbl_field.setText(svc.field_label)
        self.lbl_field.setVisible(bool(svc.field_label))
        self.lbl_target_hint.setText(svc.hint)
        self.btn_create.setText(svc.create_label)
        self.btn_create.setToolTip(
            "Load every video on the channel into the project as placeholder records — nothing is downloaded"
            if svc.id == "youtube_channel" else "Create the archive folder")
        self._payload = None
        self._ch_shown = False
        self._name_touched = False
        self._set_name("")
        self._queue_target_detect()

    def _set_name(self, name: str):
        self._setting_name = True
        self.name_edit.setText(name)
        self._setting_name = False
        self._auto_name = name
        self._name_touched = False
        self._preview()

    def _name_changed(self, _text: str):
        if not getattr(self, "_setting_name", False):
            self._name_touched = True

    def _loc_changed(self, _text: str):
        if not getattr(self, "_setting_loc", False):
            self._loc_touched = True

    def _set_loc(self, loc: str):
        self._setting_loc = True
        self.loc_edit.setText(loc)
        self._setting_loc = False
        self._loc_touched = False

    def _detected_channels(self) -> list[dict]:
        """Channel infos in the channel field (kept for tests / callers that predate targets)."""
        if self._svc().id != "youtube_channel":
            return []
        lines = [l.strip() for l in self._field()["ed"].text().splitlines() if l.strip()]
        return [i for i in (br.youtube_channel_info(l) for l in lines) if i]

    def _selected_tabs(self) -> list[str]:
        return [t for t in br.YT_CHANNEL_TABS if self.chk_tabs[t].isChecked()]

    def _apply_tab_checks(self, tabs):
        for key, cb in self.chk_tabs.items():
            cb.blockSignals(True)
            cb.setChecked(key in tabs)
            cb.blockSignals(False)

    def _detect_target(self):
        svc = self._svc()
        f = self._field()
        text = f["ed"].text().strip()
        payload = svc.detect(text) if text else None
        self._payload = payload
        box = f["box"]
        if box is not None:
            if not payload:
                box.setVisible(False)
                self._ch_shown = False
            else:
                names = ", ".join(x["name"] for x in (self._detected_channels() or [payload])[:4])
                self.lbl_channel.setText(f"YouTube channel: {names} — tick what to cache:")
                if not self._ch_shown:        # first detection: preselect from the URL or last choice;
                    #                           afterwards the user's ticks are left alone
                    tabs = br.channel_default_tabs(self._detected_channels(), br.settings()["dl_tabs"])
                    self._apply_tab_checks(tabs)
                    self._ch_shown = True
                box.setVisible(True)
        if payload:
            try:
                sug = targets.legal_folder_name(svc.suggest_name(payload), svc.label + " Archive")
            except Exception:  # noqa: BLE001
                sug = ""
            # Folder target: never suggest creating the archive on top of the source folder itself
            if sug and payload.get("kind") == "folder" and payload.get("path"):
                try:
                    loc_for = (self.loc_edit.text().strip()
                               if (self._loc_touched and self.loc_edit.text().strip())
                               else os.path.dirname(payload["path"]))
                    cand = os.path.abspath(os.path.join(loc_for, targets.legal_folder_name(sug, "New Archive")))
                    if os.path.normcase(cand) == os.path.normcase(os.path.abspath(payload["path"])):
                        sug = targets.legal_folder_name(sug + " Archive", "New Archive")
                except Exception:  # noqa: BLE001
                    pass
            cur = self.name_edit.text().strip()
            if sug and (not self._name_touched or cur in ("", self._auto_name)):
                self._set_name(sug)
            if svc.browse == "dir" and not self._loc_touched and payload.get("path"):
                self._set_loc(os.path.dirname(payload["path"]))
        self._preview()
        if box is not None:
            self.adjustSize()

    def _browse_into(self, edit: QLineEdit):
        d = QFileDialog.getExistingDirectory(self, "Choose a source folder", edit.text().strip() or os.path.expanduser("~"))
        if d:
            edit.setText(d)

    def _browse(self):
        d = QFileDialog.getExistingDirectory(self, "Choose location", self.loc_edit.text().strip() or os.path.expanduser("~"))
        if d:
            self.loc_edit.setText(d)

    def _preview(self):
        name = targets.legal_folder_name(self.name_edit.text().strip(), "") if self.name_edit.text().strip() else ""
        loc = self.loc_edit.text().strip()
        svc = self._svc()
        exists_nonempty = False
        if name and loc:
            full = os.path.join(os.path.abspath(loc), name)
            exists_nonempty = os.path.isdir(full) and bool(os.listdir(full))
            fixed = "" if name == self.name_edit.text().strip() else "   (made legal as a folder name)"
            if exists_nonempty:
                self.lbl_preview.setText(f"Already exists:  {full}   —   Create will ask to overwrite / reuse it")
            else:
                self.lbl_preview.setText(f"Will create:  {full}{fixed}")
        else:
            self.lbl_preview.setText("")
        # the primary button announces the overwrite up front (instead of "Create archive" / "Create cache")
        if hasattr(self, "btn_create"):
            self.btn_create.setText("Overwrite archive" if exists_nonempty else svc.create_label)

    def _create(self):
        svc = self._svc()
        f = self._field()
        text = f["ed"].text().strip()
        payload = svc.detect(text) if text else None
        if text and not payload:
            QMessageBox.information(self, "Invalid target",
                                    f"That doesn't look like a valid {svc.label} target.\n\n{svc.hint}\n\n"
                                    "Clear the field or correct it.")
            return
        tabs: list[str] = []
        if svc.id == "youtube_channel" and payload:
            tabs = self._selected_tabs()
            if not tabs:
                QMessageBox.information(self, "No channel tabs",
                                        "Tick at least one of Videos, Shorts, Live streams or Playlists for the "
                                        "YouTube channel — or clear the channel link.")
                return
        raw = self.name_edit.text().strip()
        if not raw and payload:
            raw = svc.suggest_name(payload)
        legal = targets.legal_folder_name(raw, "")
        if not legal:
            QMessageBox.warning(self, "Name needed", "Enter an archive name.")
            return
        if legal != raw:
            self._set_name(legal)                       # make the corrected name visible
        loc = self.loc_edit.text().strip()
        full = os.path.join(os.path.abspath(loc), legal) if loc else ""
        overwrite = False
        if full and os.path.isdir(full) and os.listdir(full):
            box = QMessageBox(self)
            box.setWindowTitle("Archive already exists")
            box.setIcon(QMessageBox.Question)
            box.setText(f"“{legal}” already exists and isn’t empty.")
            box.setInformativeText(f"{full}\n\nOverwrite / use this existing archive? Its files stay where they "
                                   f"are; the new target is merged in — same-name files may be replaced, new "
                                   f"videos / placeholders / transcripts are added.")
            btn_ow = box.addButton("Overwrite archive", QMessageBox.AcceptRole)
            btn_cancel = box.addButton("Cancel", QMessageBox.RejectRole)
            box.setDefaultButton(btn_cancel)
            box.exec()
            if box.clickedButton() != btn_ow:
                return
            overwrite = True
        try:
            self.path = br.create_archive(loc, legal, self.chk_tr.isChecked(), overwrite=overwrite)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "Cannot create archive", str(e))
            return
        self.archive_name = legal
        self.target_id = svc.id
        self.target_payload = payload
        if svc.id == "youtube_channel" and payload:
            self.channel_urls = [payload["base"]]
            self.channel_tabs = tabs
            try:
                br.save_settings({"dl_tabs": tabs})    # remember the tick choice
            except Exception:  # noqa: BLE001
                pass
        elif svc.id == "folder" and payload:
            self.folder_source = payload["path"]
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
        self._pending_import: str | None = None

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
        self.progress.setFixedWidth(250)                 # room for "3/10 · ~4 min left"
        self.progress.setTextVisible(True)
        self.progress.setAlignment(Qt.AlignCenter)
        self.progress.setFormat("")
        self.progress.setStyleSheet("QProgressBar { font-size:8.5pt; }")
        self.progress.setVisible(False)
        sb.addWidget(self.status_label, 1)
        sb.addPermanentWidget(self.progress)
        self.setStatusBar(sb)
        # slowly-polled average ETA for whatever task is running (see eta.py)
        self._eta = JobEta()
        self._task_progress_cb = None
        self._eta_timer = QTimer(self)
        self._eta_timer.setInterval(ETA_POLL_MS)
        self._eta_timer.timeout.connect(self._eta_tick)
        # live refresh while long jobs run (transcripts written / clips cut) - coalesced on a slow timer
        self._live_videos = False
        self._live_library = False
        self._live_timer = QTimer(self)
        self._live_timer.setSingleShot(True)
        self._live_timer.setInterval(800)
        self._live_timer.timeout.connect(self._apply_live_refresh)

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
            self.append_log(f"New archive created: {dlg.path}"
                            + (f"  (target: {dlg.target_id})" if dlg.target_id else ""))
            self._pending_catalogue = ((list(dlg.channel_urls), list(dlg.channel_tabs))
                                       if dlg.channel_urls else None)
            self._pending_import = dlg.folder_source if hasattr(dlg, "folder_source") else None
            self.open_target(dlg.path, None)
            if not dlg.channel_urls and not self._pending_import:
                self.goto_downloads()        # empty archive: land on Import & Download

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
        cur = self.status_label.text()
        if (not cur or cur.endswith("…") or cur.startswith(("Ready", "Refreshing", "Scanning", "Workspace",
                                                            "Refresh", "Listing", "Creating cache", "Hunting",
                                                            "Importing"))):
            self.status_label.setText(f"Ready — {len(self._library)} clips, {len(videos)} source video(s), "
                                      f"{n_tr} transcript(s)")
        pend_cat = getattr(self, "_pending_catalogue", None)
        pend_imp = getattr(self, "_pending_import", None)
        self._pending_catalogue = None
        self._pending_import = None
        if pend_cat:
            urls, tabs = pend_cat
            self.goto_page(self.videos_page)
            self.run_task("Creating cache from YouTube channel (no downloads)", br.catalogue_add_channels,
                          self._catalogued_from_new, br.ROOT, urls, tabs)
        elif pend_imp:
            try:
                files = [os.path.join(pend_imp, n) for n in sorted(os.listdir(pend_imp))
                         if n.lower().endswith(targets.VIDEO_EXTS)]
            except OSError:
                files = []
            if files:
                self.goto_page(self.videos_page)
                self.run_task(f"Importing {len(files)} video(s) from folder", br.import_local_files,
                              self._imported_from_folder, files, br.ROOT)

    def _catalogued_from_new(self, res: dict):
        if res.get("listed", 0) == 0:
            msg = (f"No videos found on the ticked tab(s) for {', '.join(res.get('channels') or ['the channel'])} — "
                   f"the channel is saved in the cache. Create it again (Overwrite archive) with other tabs ticked, "
                   f"e.g. Videos.")
        else:
            msg = (f"Cache created: {res.get('listed', 0)} video(s) on the channel loaded into the project as "
                   f"placeholders ({res.get('added', 0)} new) — nothing downloaded. Pick what to download on "
                   f"Videos & Transcripts.")
        self.append_log(msg)
        self.status_label.setText(msg)
        self.goto_page(self.videos_page)
        self.reload_sources()

    def _imported_from_folder(self, res: dict):
        copied = res.get("copied") or []
        skipped = res.get("skipped") or []
        msg = (f"Imported {len(copied)} video(s) from the source folder"
               + (f" — {len(skipped)} already there" if skipped else "") + ".")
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
        # every progress event feeds the ETA tracker; the page's own callback still runs as before
        self._eta.reset()
        self._task_progress_cb = on_progress
        w.progress.connect(self._on_task_progress)
        w.done.connect(lambda res: self._task_done(label, res, on_done))
        w.failed.connect(lambda err: self._task_failed(label, err))
        self._worker = w
        self._eta_timer.start()
        w.start()
        return True

    def _on_task_progress(self, d):
        """Progress events from the worker: feed the ETA average, live-refresh, then the page handler."""
        if isinstance(d, dict):
            self._eta.feed(d)
            ev = d.get("event")
            if ev in ("transcript_written", "video_added", "video_removed"):
                self._live_videos = True
                self._live_timer.start()
            elif ev == "clip_added":
                self._live_library = True
                self._live_timer.start()
        cb = self._task_progress_cb
        if cb is not None:
            cb(d)

    def _apply_live_refresh(self):
        """While a job keeps running: show new clips in the Clip Library and new/updated transcripts
        in the Videos & Transcripts list (never while the user is editing a transcript)."""
        do_lib, do_vid = self._live_library, self._live_videos
        self._live_library = self._live_videos = False
        if do_lib:
            try:
                self.refresh_library()
            except Exception:  # noqa: BLE001
                pass
        if do_vid:
            pg = self.videos_page
            if getattr(pg, "_editing", False):
                return                      # don't clobber the transcript editor mid-edit
            try:
                br.rescan()
                pg.set_videos(br.all_videos())
            except Exception:  # noqa: BLE001
                pass

    def _eta_tick(self):
        """Slow poll (every ~2 s): show the averaged time left on the progress bar."""
        snap = self._eta.snapshot()
        if snap["kind"] and snap["fraction"] is not None:
            self.progress.setRange(0, 100)
            self.progress.setValue(int(round(max(0.0, min(1.0, snap["fraction"])) * 100)))
            self.progress.setFormat(snap["text"])
        else:
            self.progress.setRange(0, 0)             # no estimate yet: plain busy animation
            self.progress.setFormat("")

    def _stop_eta(self):
        self._eta_timer.stop()
        self._live_timer.stop()
        self._live_videos = self._live_library = False
        self._task_progress_cb = None
        self.progress.setRange(0, 0)
        self.progress.setFormat("")
        self._eta.reset()

    def _task_done(self, label, res, on_done):
        self._stop_eta()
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
        self._stop_eta()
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
