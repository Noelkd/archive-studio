"""page_videos.py - merged Sources + Transcripts screen.

Left: every video in the workspace (multi-select table with date, duration, resolution,
transcript state, speaker count).
Right: live preview + range-cut controls for the current video on top, its transcript (search,
transcribe with/without speaker labels, speaker naming, send selection to Search & Cut) below.
"""
from __future__ import annotations

import os

from PySide6.QtCore import QEvent, Qt, QUrl
from PySide6.QtGui import QColor, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QDoubleSpinBox, QFormLayout, QHBoxLayout, QHeaderView, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit, QPushButton, QSplitter,
                               QTableWidget, QTableWidgetItem, QTableWidgetSelectionRange,
                               QTextEdit, QVBoxLayout, QWidget)

from . import bridge as br
from .player import VideoPlayer


class SpeakerCountDialog(QDialog):
    """Per-video speaker count choice, shown before diarization (auto / 1 / 2 / 3 / 4+)."""

    def __init__(self, parent, title: str, detail: str, default="auto"):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(560)
        self.choice = default
        lay = QVBoxLayout(self)
        lbl = QLabel(detail)
        lbl.setWordWrap(True)
        lay.addWidget(lbl)
        form = QFormLayout()
        self.cmb = QComboBox()
        for key, label in br.SPEAKER_COUNTS:
            self.cmb.addItem(label, key)
        idx = [k for k, _ in br.SPEAKER_COUNTS].index(default) if default in [k for k, _ in br.SPEAKER_COUNTS] else 0
        self.cmb.setCurrentIndex(idx)
        form.addRow("Number of speakers:", self.cmb)
        lay.addLayout(form)
        self.lbl_note = QLabel("")
        self.lbl_note.setWordWrap(True)
        self.lbl_note.setStyleSheet("color:#c90;")
        lay.addWidget(self.lbl_note)
        self.cmb.currentIndexChanged.connect(self._note)
        self._note()
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _note(self):
        if self.cmb.currentData() == "4+":
            self.lbl_note.setText(
                "4+ speakers is only a hint (minimum of 4): the more voices there are, the harder it is "
                "to tell them apart, so the labels are less reliable than for 1–3. Check the result and "
                "re-run with a fixed count if it looks wrong.")
        else:
            self.lbl_note.setText("")

    def _ok(self):
        self.choice = self.cmb.currentData()
        self.accept()


class TranscribeWithDialog(QDialog):
    """One-off transcription options for the selected rows (Settings are not changed)."""

    def __init__(self, parent, n_videos: int):
        super().__init__(parent)
        self.setWindowTitle("Transcribe with…")
        self.setMinimumWidth(580)
        st = br.tr_settings()
        s = br.settings()
        diar_ok, diar_msg = br.diarization_status()
        lay = QVBoxLayout(self)
        lbl = QLabel(f"One-off options for {n_videos} selected video(s). They apply to this run only — "
                     "your Settings stay as they are.")
        lbl.setWordWrap(True)
        lay.addWidget(lbl)
        form = QFormLayout()
        self.cmb_model = QComboBox()
        for m_ in br.TR_MODELS:
            self.cmb_model.addItem(m_, m_)
        self.cmb_model.setCurrentText(st["model"])
        form.addRow("Whisper model:", self.cmb_model)
        self.cmb_device = QComboBox()
        self.cmb_device.addItems(br.TR_DEVICES)
        self.cmb_device.setCurrentText(s["whisper_device"])
        form.addRow("Device:", self.cmb_device)
        self.cmb_lang = QComboBox()
        for code in br.WHISPER_LANGS:
            self.cmb_lang.addItem({"": "Auto-detect", "en": "English"}.get(code, code), code)
        self.cmb_lang.setCurrentIndex(max(0, br.WHISPER_LANGS.index(s["whisper_lang"])))
        form.addRow("Language:", self.cmb_lang)
        self.ed_prompt = QLineEdit(s["whisper_prompt"])
        self.ed_prompt.setPlaceholderText("optional: names / jargon to help Whisper")
        form.addRow("Prompt:", self.ed_prompt)
        self.chk_speakers = QCheckBox("Add speaker labels")
        self.chk_speakers.setChecked(st["mode"] == "speakers" and diar_ok)
        self.chk_speakers.setEnabled(diar_ok)
        form.addRow("", self.chk_speakers)
        self.cmb_count = QComboBox()
        for key, label in br.SPEAKER_COUNTS:
            self.cmb_count.addItem(label, key)
        self.cmb_count.setEnabled(self.chk_speakers.isChecked())
        self.chk_speakers.toggled.connect(self.cmb_count.setEnabled)
        form.addRow("Speakers:", self.cmb_count)
        self.chk_force = QCheckBox("Redo from scratch: ignore cached Whisper words and existing transcripts "
                                   "(recommended when changing model / language / prompt)")
        self.chk_force.setChecked(True)
        form.addRow("", self.chk_force)
        lay.addLayout(form)
        if not diar_ok:
            w = QLabel("Speaker labels unavailable here: " + diar_msg)
            w.setWordWrap(True)
            w.setStyleSheet("color:#c90;")
            lay.addWidget(w)
        note = QLabel("Transcripts made this way are flagged “made with other settings” until your Settings "
                      "match or you re-transcribe them normally.")
        note.setWordWrap(True)
        note.setStyleSheet("color:#888; font-size:8.5pt;")
        lay.addWidget(note)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def options(self) -> dict:
        speakers = self.chk_speakers.isChecked()
        return {"overrides": {"whisper_model": self.cmb_model.currentText(),
                              "whisper_device": self.cmb_device.currentText(),
                              "whisper_lang": self.cmb_lang.currentData() or "",
                              "whisper_prompt": self.ed_prompt.text().strip()},
                "speakers": speakers,
                "num_speakers": self.cmb_count.currentData() if speakers else None,
                "force": self.chk_force.isChecked()}


class PhraseHuntDialog(QDialog):
    """Phrase + wide window (seconds before/after) for hunting the cached channel videos."""

    def __init__(self, parent, n_all: int, n_sel: int, st: dict | None = None):
        super().__init__(parent)
        self.setWindowTitle("Hunt phrase in cached videos")
        self.setMinimumWidth(600)
        st = st or br.settings()
        lay = QVBoxLayout(self)
        intro = QLabel("Each pending cached video is downloaded one at a time, transcribed (or its subtitles are "
                       "used), then searched for the phrase. Where the phrase is found, a wide clip is cut around "
                       "it into the Clip Library. The transcript is kept; the downloaded video file is removed "
                       "afterwards (so the archive holds transcripts and clips, not the full video).")
        intro.setWordWrap(True)
        intro.setStyleSheet("color:#aaa;")
        lay.addWidget(intro)
        form = QFormLayout()
        self.ed_phrase = QPlainTextEdit()
        self.ed_phrase.setFixedHeight(66)
        self.ed_phrase.setPlaceholderText("one or more phrases — separate with commas, semicolons or new lines\n"
                                          "e.g. special kind of depressing, gunge, self improvement")
        self.ed_phrase.setToolTip("Type or paste a list of phrases (commas, semicolons or one per line). Every phrase "
                                  "is searched in each video; a wide clip is cut around every place any of them is found.")
        form.addRow("Phrases:", self.ed_phrase)
        self.sp_before = QDoubleSpinBox()
        self.sp_after = QDoubleSpinBox()
        for sp, key, tip in ((self.sp_before, "hunt_before_s", "Seconds kept before the phrase"),
                             (self.sp_after, "hunt_after_s", "Seconds kept after the phrase")):
            sp.setDecimals(0)
            sp.setRange(0, 600)
            sp.setSingleStep(5)
            sp.setSuffix(" s")
            sp.setValue(float(st[key]))
            sp.setToolTip(tip + " — defaults live in Settings → Editing defaults")
        wrow = QHBoxLayout()
        wrow.setContentsMargins(0, 0, 0, 0)
        wrow.addWidget(QLabel("before"))
        wrow.addWidget(self.sp_before)
        wrow.addSpacing(12)
        wrow.addWidget(QLabel("after"))
        wrow.addWidget(self.sp_after)
        wrow.addStretch()
        ww = QWidget()
        ww.setLayout(wrow)
        form.addRow("Window around the phrase:", ww)
        self.cmb_scope = QComboBox()
        self.cmb_scope.addItem(f"All pending cached videos ({n_all})", "all")
        if n_sel:
            self.cmb_scope.addItem(f"Selected placeholder(s) ({n_sel})", "selected")
        self.cmb_scope.setToolTip("Which placeholders marked “not downloaded” to scan")
        form.addRow("Videos to scan:", self.cmb_scope)
        self.chk_del = QCheckBox("Delete the downloaded video after cutting — keep only the clips and the transcript")
        self.chk_del.setChecked(bool(st["hunt_delete_video"]))
        form.addRow("", self.chk_del)
        lay.addLayout(form)
        note = QLabel("Matching is fuzzy (a misheard word or two still counts). Overlapping windows around "
                      "several hits in one video merge into a single clip. Default window: Settings → Editing "
                      "defaults. Stop (Videos row) cancels after the current step.")
        note.setWordWrap(True)
        note.setStyleSheet("color:#888; font-size:8.5pt;")
        lay.addWidget(note)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Start hunt")
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _ok(self):
        if not br.split_phrases(self.ed_phrase.toPlainText()):
            QMessageBox.information(self, "Phrase needed", "Type at least one phrase to look for.")
            return
        self.accept()

    def options(self) -> dict:
        return {"phrase_text": self.ed_phrase.toPlainText().strip(),
                "phrases": br.split_phrases(self.ed_phrase.toPlainText()),
                "before": float(self.sp_before.value()), "after": float(self.sp_after.value()),
                "delete_video": self.chk_del.isChecked(),
                "scope": self.cmb_scope.currentData() or "all"}


class TranscriptVersionsDialog(QDialog):
    """List / preview the saved versions of a transcript and restore one."""

    def __init__(self, parent, v: dict):
        super().__init__(parent)
        self.setWindowTitle("Transcript versions — " + v["title"][:45])
        self.setMinimumSize(780, 500)
        self.chosen = None
        versions = br.transcript_versions(v)
        lay = QVBoxLayout(self)
        hint = QLabel("Every hand-edit stores the previous text here. Restoring a version keeps the current "
                      "text as a new version too.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#999;")
        lay.addWidget(hint)
        row = QHBoxLayout()
        self.lst = QListWidget()
        self.lst.setMaximumWidth(260)
        for ver in versions:
            it = QListWidgetItem(f"{ver['stamp']}    {ver['bytes']:,} B")
            it.setData(Qt.UserRole, ver["path"])
            self.lst.addItem(it)
        self.lst.currentRowChanged.connect(self._show)
        self.txt = QPlainTextEdit()
        self.txt.setReadOnly(True)
        self.txt.setStyleSheet("font-family:Consolas,monospace; font-size:10pt;")
        row.addWidget(self.lst, 1)
        row.addWidget(self.txt, 3)
        lay.addLayout(row, 1)
        self.btn_restore = QPushButton("Restore this version")
        self.btn_restore.setEnabled(False)
        self.btn_restore.clicked.connect(self._restore)
        btn_folder = QPushButton("Open versions folder")
        btn_folder.clicked.connect(lambda: br.open_folder(os.path.dirname(versions[0]["path"])
                                                          if versions else None))
        btn_close = QPushButton("Close")
        btn_close.clicked.connect(self.reject)
        brow = QHBoxLayout()
        brow.addWidget(self.btn_restore)
        brow.addWidget(btn_folder)
        brow.addStretch()
        brow.addWidget(btn_close)
        lay.addLayout(brow)
        self._versions = versions
        if versions:
            self.lst.setCurrentRow(0)
        else:
            self.txt.setPlainText("No saved versions yet — they are created when you edit and save the transcript.")

    def _show(self, row: int):
        ok = 0 <= row < len(self._versions)
        self.btn_restore.setEnabled(ok)
        if ok:
            p = self._versions[row]["path"]
            try:
                txt = open(p, encoding="utf-8", errors="replace").read()
            except OSError as e:
                txt = f"(could not read: {e})"
            self.txt.setPlainText(txt)

    def _restore(self):
        row = self.lst.currentRow()
        if not (0 <= row < len(self._versions)):
            return
        ver = self._versions[row]
        if QMessageBox.question(self, "Restore version",
                                f"Restore the transcript from {ver['stamp']}?\n\n"
                                "The current text is kept as a new version first.") != QMessageBox.Yes:
            return
        self.chosen = ver["path"]
        self.accept()


class NameSpeakersDialog(QDialog):
    """Assign a real name to each detected speaker of one video."""

    def __init__(self, meta: dict, known: list[str], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Name speakers")
        self.setMinimumWidth(720)
        self.mapping: dict[str, str] = {}
        self.combos: list[tuple[str, QComboBox]] = []
        segs = meta.get("segments", [])

        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(f"{meta.get('title', '')[:80]}\n"
                             "Pick an existing name or type a new one. Blank keeps the SPEAKER_n label."))
        form = QFormLayout()
        for sp in meta.get("speakers", []):
            lab = sp["label"]
            sample = next((s["text"] for s in segs if s.get("speaker") == lab), "")
            head = QLabel(f"<b>{lab}</b> — {sp.get('share', 0)}% of talk, {sp.get('words', 0)} words"
                          f"<br><span style='color:#999'>{sample[:110]}{'…' if len(sample) > 110 else ''}</span>")
            head.setWordWrap(True)
            cb = QComboBox()
            cb.setEditable(True)
            cb.addItems([""] + known)
            cb.setCurrentText(lab)
            self.combos.append((lab, cb))
            form.addRow(head, cb)
        lay.addLayout(form)
        btns = QHBoxLayout()
        btns.addStretch()
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        ok = QPushButton("Apply names")
        ok.setObjectName("primary")
        ok.setDefault(True)
        ok.clicked.connect(self._accept)
        btns.addWidget(cancel)
        btns.addWidget(ok)
        lay.addLayout(btns)

    def _accept(self):
        self.mapping = {}
        for lab, cb in self.combos:
            new = cb.currentText().strip()
            if new and new != lab:
                self.mapping[lab] = new
        self.accept()


class VideosPage(QWidget):
    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.videos: list[dict] = []
        self.filtered: list[dict] = []
        self._current: dict | None = None
        self._loading_row = False

        # ------------------------------------------------------------ header row
        self.ed_filter = QLineEdit()
        self.ed_filter.setPlaceholderText("filter by title or date…")
        self.ed_filter.textChanged.connect(self._apply_filter)
        self.lbl = QLabel("")
        self.lbl.setStyleSheet("color:#999;")
        top = QHBoxLayout()
        top.addWidget(QLabel("Videos:"))
        top.addWidget(self.ed_filter, 1)
        top.addWidget(self.lbl)

        # ------------------------------------------------------------ left: video table
        self.tbl = QTableWidget(0, 4)
        self.tbl.setHorizontalHeaderLabels(["Date", "Title", "Dur", "Transcript"])
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tbl.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        for c, w in ((0, 84), (2, 62), (3, 142)):
            self.tbl.setColumnWidth(c, w)
        self.tbl.itemSelectionChanged.connect(self._selected)
        self.tbl.setToolTip("Title cell shows date, duration and resolution on hover")
        self.lbl_multi = QLabel("Ctrl/Shift-click rows to select several videos for transcription.")
        self.lbl_multi.setStyleSheet("color:#777; font-size:8.5pt;")
        # channel-catalogue actions: download placeholders, refresh the listing (no downloads)
        self.btn_dl = QPushButton("Download")
        self.btn_dl.setToolTip("Download the selected placeholder video(s) into the archive")
        self.btn_dl.setEnabled(False)
        self.btn_dl.clicked.connect(self._download_selected_placeholders)
        self.btn_dl_all = QPushButton("Download all pending")
        self.btn_dl_all.setToolTip("Download every placeholder video listed from the channel")
        self.btn_dl_all.setEnabled(False)
        self.btn_dl_all.clicked.connect(self._download_all_placeholders)
        self.btn_refresh_ch = QPushButton("Refresh channel")
        self.btn_refresh_ch.setToolTip("Check the catalogue channel(s) for new uploads and add placeholder "
                                       "records — nothing is downloaded")
        self.btn_refresh_ch.setEnabled(False)
        self.btn_refresh_ch.clicked.connect(self._refresh_channel)
        self.btn_hunt = QPushButton("Hunt phrase…")
        self.btn_hunt.setToolTip("Look for a phrase in the cached (not downloaded) videos: each is downloaded one "
                                 "at a time, transcribed and searched; wide clips are cut around every hit — the "
                                 "transcript is kept and the full video is removed afterwards")
        self.btn_hunt.setEnabled(False)
        self.btn_hunt.clicked.connect(self._hunt_phrase)
        dl_row = QHBoxLayout()
        dl_row.addWidget(self.btn_dl)
        dl_row.addWidget(self.btn_dl_all)
        dl_row.addWidget(self.btn_refresh_ch)
        dl_row.addWidget(self.btn_hunt)
        dl_row.addStretch()
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        lv.addWidget(self.tbl, 1)
        lv.addLayout(dl_row)
        lv.addWidget(self.lbl_multi)

        # ------------------------------------------------------------ right-top: preview + cut
        self.lbl_title = QLabel("—")
        self.lbl_title.setWordWrap(True)
        self.lbl_title.setStyleSheet("font-weight:600;")
        self.player = VideoPlayer()
        self._hl_idx: int | None = None            # transcript paragraph currently highlighted
        self.player.positionChanged.connect(self._follow_playhead)
        self.player.setMinimumHeight(180)

        self.sp_t0 = QDoubleSpinBox()
        self.sp_t1 = QDoubleSpinBox()
        for sp in (self.sp_t0, self.sp_t1):
            sp.setDecimals(2)
            sp.setRange(0, 100000)
            sp.setSuffix(" s")
        b_in = self.b_in = QPushButton("In = playhead")
        b_out = self.b_out = QPushButton("Out = playhead")
        b_in.clicked.connect(lambda: self.sp_t0.setValue(self.player.position()))
        b_out.clicked.connect(lambda: self.sp_t1.setValue(self.player.position()))
        cut_row1 = QHBoxLayout()
        cut_row1.addWidget(QLabel("In:"))
        cut_row1.addWidget(self.sp_t0)
        cut_row1.addWidget(QLabel("Out:"))
        cut_row1.addWidget(self.sp_t1)
        cut_row1.addWidget(b_in)
        cut_row1.addWidget(b_out)
        cut_row1.addStretch()

        self.ed_name = QLineEdit()
        self.ed_name.setPlaceholderText("clip name")
        self.btn_cut = QPushButton("Cut range → clip")
        self.btn_cut.setObjectName("primary")
        self.btn_cut.clicked.connect(self._cut)
        cut_row2 = QHBoxLayout()
        cut_row2.addWidget(QLabel("Clip name:"))
        cut_row2.addWidget(self.ed_name, 1)
        cut_row2.addWidget(self.btn_cut)
        lbl_cut_opts = QLabel("Treatment / rotate: Settings")
        lbl_cut_opts.setStyleSheet("color:#777; font-size:8.5pt;")
        cut_row2.addWidget(lbl_cut_opts)

        top_right = QWidget()
        trv = QVBoxLayout(top_right)
        trv.setContentsMargins(0, 0, 0, 0)
        trv.addWidget(self.lbl_title)
        trv.addWidget(self.player, 1)
        trv.addLayout(cut_row1)
        trv.addLayout(cut_row2)

        # ------------------------------------------------------------ right-bottom: transcript
        self.lbl_tr = QLabel("Select a video")
        self.lbl_tr.setWordWrap(True)
        self.lbl_tr.setStyleSheet("color:#bbb;")
        self.ed_find = QLineEdit()
        self.ed_find.setPlaceholderText("find in transcript…")
        self.ed_find.returnPressed.connect(self._find)
        btn_find = QPushButton("Find")
        btn_find.clicked.connect(self._find)
        btn_send = QPushButton("Send selection → Search & Cut")
        btn_send.clicked.connect(self._send)

        self.btn_transcribe = QPushButton("Transcribe selected")
        self.btn_transcribe.setToolTip("Transcribe the selected video(s) — Ctrl/Shift-click rows to pick several. "
                                       "Channel placeholders (“not downloaded”) in the selection are skipped.")
        self.btn_transcribe.clicked.connect(self._transcribe)
        self.btn_missing = QPushButton("Transcribe all missing")
        self.btn_missing.setToolTip("Transcribe every video in this archive that has no transcript yet")
        self.btn_missing.clicked.connect(self._transcribe_missing)
        self.btn_retr = QPushButton("Re-transcribe selected")
        self.btn_retr.setToolTip("Ignore existing transcripts and cached Whisper words; redo the selected "
                                 "video(s) with the current Settings (model, device, language, prompt, "
                                 "speaker labels). The previous transcript is kept once as <name>.orig.txt.")
        self.btn_retr.clicked.connect(self._retranscribe)
        self.btn_with = QPushButton("Transcribe with…")
        self.btn_with.setToolTip("One-off options for the selected video(s): model, device, language, prompt, "
                                 "speaker labels & speaker count. Settings are not changed.")
        self.btn_with.clicked.connect(self._transcribe_with)
        self.btn_stop_tr = QPushButton("Stop")
        self.btn_stop_tr.setToolTip("Stop the running transcription / speaker labelling after the current step")
        self.btn_stop_tr.setEnabled(False)
        self.btn_stop_tr.clicked.connect(self._stop_transcription)
        # one context button: "Add speaker labels" for a plain transcript, "Name speakers…" once labelled
        self.btn_names = QPushButton("Add speaker labels")
        self.btn_names.setToolTip("Detect who spoke when and label the transcript paragraphs")
        self.btn_names.setEnabled(False)
        self.btn_names.clicked.connect(self._speakers_btn)

        self.txt = QPlainTextEdit()
        self.txt.setReadOnly(True)
        self.txt.setLineWrapMode(QPlainTextEdit.WidgetWidth)
        self.txt.setStyleSheet("font-family:Consolas,monospace; font-size:10pt;")
        self.txt.setToolTip("Click a paragraph to jump the preview video to that moment")
        self.txt.viewport().installEventFilter(self)
        self._tr_segments: list[dict] = []
        self._tr_ranges: list[tuple[int, int, dict]] = []
        self._editing = False
        self.btn_edit = QPushButton("Edit text")
        self.btn_edit.setToolTip("Edit the transcript text by hand; saving keeps a version of the old text and "
                                 "updates the paragraph timings")
        self.btn_edit.setEnabled(False)
        self.btn_edit.clicked.connect(self._toggle_edit)
        self.btn_edit_cancel = QPushButton("Cancel edit")
        self.btn_edit_cancel.setEnabled(False)
        self.btn_edit_cancel.setVisible(False)
        self.btn_edit_cancel.clicked.connect(self._cancel_edit)
        self.btn_versions = QPushButton("Versions…")
        self.btn_versions.setToolTip("View / restore earlier saved versions of this transcript")
        self.btn_versions.setEnabled(False)
        self.btn_versions.clicked.connect(self._show_versions)

        find_row = QHBoxLayout()
        find_row.addWidget(self.ed_find, 1)
        find_row.addWidget(btn_find)
        find_row.addSpacing(10)
        find_row.addWidget(self.btn_edit)
        find_row.addWidget(self.btn_edit_cancel)
        find_row.addWidget(self.btn_versions)
        find_row.addSpacing(10)
        find_row.addWidget(btn_send)
        tr_row = QHBoxLayout()
        tr_row.addWidget(self.btn_transcribe)
        tr_row.addWidget(self.btn_missing)
        tr_row.addWidget(self.btn_retr)
        tr_row.addWidget(self.btn_with)
        tr_row.addWidget(self.btn_names)
        tr_row.addWidget(self.btn_stop_tr)
        tr_row.addStretch()

        bottom_right = QWidget()
        brv = QVBoxLayout(bottom_right)
        brv.setContentsMargins(0, 0, 0, 0)
        brv.addWidget(self.lbl_tr)
        brv.addLayout(find_row)
        brv.addLayout(tr_row)
        brv.addWidget(self.txt, 1)

        vr = QSplitter(Qt.Vertical)
        vr.addWidget(top_right)
        vr.addWidget(bottom_right)
        vr.setStretchFactor(0, 1)
        vr.setStretchFactor(1, 1)
        vr.setSizes([400, 340])

        split = QSplitter(Qt.Horizontal)
        split.addWidget(left)
        split.addWidget(vr)
        split.setStretchFactor(0, 2)
        split.setStretchFactor(1, 5)
        split.setSizes([500, 940])

        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(split, 1)

    # ---------------------------------------------------------------- list data
    @staticmethod
    def _vkey(v: dict):
        """Identity of a row: the file path, or 'cat:<id>' for a not-downloaded placeholder."""
        return v.get("mp4") or ("cat:" + str(v.get("id", "")))

    def set_videos(self, videos: list[dict]):
        try:
            pend = br.catalogue_pending()
        except Exception:  # noqa: BLE001
            pend = []
        videos = list(videos) + pend
        cur_key = self._vkey(self._current) if self._current else None
        sel_keys = {self._vkey(v) for v in self.selected_videos()}
        self.videos = videos
        n_tr = sum(1 for v in videos if v.get("has_transcript"))
        extra = f", {len(pend)} not downloaded" if pend else ""
        self.lbl.setText(f"{len(videos)} video(s), {n_tr} with transcript{extra}")
        self._apply_filter(reselect=(cur_key, sel_keys))

    def _apply_filter(self, reselect=None):
        f = self.ed_filter.text().strip().lower()
        self.filtered = [v for v in self.videos if not f or f in v["title"].lower() or f in v["date"]]
        cur_key, sel_keys = reselect if reselect else (
            (self._vkey(self._current) if self._current else None),
            {self._vkey(v) for v in self.selected_videos()})
        self._loading_row = True
        self.tbl.setRowCount(len(self.filtered))
        for r, v in enumerate(self.filtered):
            pend = bool(v.get("pending"))
            pr = v.get("probe", {})
            res = f"{pr.get('w')}×{pr.get('h')} @{pr.get('fps')} fps" if pr.get("w") else "…"
            dur = br.fmt_time(pr.get("dur")) if pr else "…"
            if pend:
                tr = "not downloaded"
                tt = (f"[{v['id']}] {v['title']}\nYouTube channel {(v.get('channel') or '?')} — listed "
                      f"{(v.get('added') or v.get('date') or '')[:10]}\nNot downloaded yet — select it and "
                      f"press Download (or Download all pending).")
            else:
                tr = v.get("tr_chars") or ("transcript" if v.get("has_transcript") else "none")
                tt = f"[{v['id']}] {v['date']} — {v['title']}\n{res} · {dur}"
            vals = [v["date"], v["title"], dur, tr]
            for k, val in enumerate(vals):
                it = QTableWidgetItem(str(val))
                if k == 1:
                    it.setToolTip(tt)
                if pend and k in (0, 2):
                    it.setForeground(QColor(130, 150, 170))
                if k == 3:
                    if pend:
                        it.setForeground(QColor(90, 170, 220))
                    elif not v.get("has_transcript"):
                        it.setForeground(Qt.darkYellow)
                self.tbl.setItem(r, k, it)
        self._loading_row = False
        # restore selection (multi-select aware) and current row
        scroll = self.tbl.verticalScrollBar().value()
        target = next((r for r, v in enumerate(self.filtered) if self._vkey(v) == cur_key), None)
        self._loading_row = True
        if target is not None:
            self.tbl.setCurrentCell(target, 0)
        for r, v in enumerate(self.filtered):
            if self._vkey(v) in sel_keys:
                self.tbl.setRangeSelected(QTableWidgetSelectionRange(r, 0, r, 3), True)
        self._loading_row = False
        self.tbl.verticalScrollBar().setValue(scroll)
        self._update_catalogue_buttons()
        self._selected(force=True)

    def current_video(self) -> dict | None:
        r = self.tbl.currentRow()
        return self.filtered[r] if 0 <= r < len(self.filtered) else None

    def selected_videos(self) -> list[dict]:
        rows = sorted({i.row() for i in self.tbl.selectedIndexes()})
        out = [self.filtered[r] for r in rows if 0 <= r < len(self.filtered)]
        if not out:
            v = self.current_video()
            if v:
                out = [v]
        return out

    def goto(self, video: dict):
        for r, v in enumerate(self.filtered):
            if v["id"] == video["id"] and self._vkey(v) == self._vkey(video):
                self.tbl.setCurrentCell(r, 0)
                self.tbl.selectRow(r)
                return

    # ---------------------------------------------------------------- selection
    def _selected(self, force: bool = False):
        if self._loading_row:
            return
        v = self.current_video()
        if not v:
            return
        changed = self._current is None or self._vkey(self._current) != self._vkey(v)
        if changed and self._editing:
            self._confirm_leave_edit()          # save or discard pending edits to the previous video
        self._current = v
        if changed or force:
            pr = v.get("probe", {})
            if v.get("pending"):
                self.lbl_title.setText(
                    f"[{v['id']}] {v['title']}\nNot downloaded yet"
                    + (f" — YouTube channel: {v.get('channel')}" if v.get("channel") else "")
                    + (f" · listed {(v.get('added') or v.get('date') or '')[:10]}" if (v.get("added") or v.get("date")) else "")
                    + "\nPress “Download” (under the video list) to fetch this video into the archive.")
                self.player.player.stop()
                self.player.player.setSource(QUrl())
                self.player._path = ""
                self.sp_t0.setValue(0.0)
                self.sp_t1.setValue(min(10.0, float(pr.get("dur") or 10.0)))
            else:
                self.lbl_title.setText(f"[{v['id']}] {v['date']} — {v['title']}\n{pr.get('w')}×{pr.get('h')}, "
                                       f"{br.fmt_time(pr.get('dur'))}, {pr.get('fps')} fps, {pr.get('vcodec')}")
                self.player.player.stop()
                self.player.load(v["mp4"], start=0)
                self.ed_name.setText(f"{self.win.next_clip_order():03d}_{br.slug(v['title'], 36)}")
                self.sp_t0.setValue(0.0)
                self.sp_t1.setValue(min(10.0, float(pr.get("dur") or 10.0)))
        self._apply_pending_state(v)
        self._show_transcript(v)

    def _apply_pending_state(self, v: dict):
        """A not-downloaded placeholder has no media: lock the current-row editing controls.

        The Transcribe / Re-transcribe / Transcribe with… buttons follow the WHOLE selection: they
        are enabled when at least one selected row is a real (downloaded) video, even if the
        current row is a placeholder — placeholders in the selection are skipped when it runs.
        (Transcript buttons — Add speaker labels / Edit text / Versions — are handled by
        _show_transcript for the current row. The Stop button belongs to the running job and is
        never changed here.)
        """
        pend = bool(v.get("pending"))
        self._pending_current = pend
        for w in (self.btn_cut, self.ed_name, self.sp_t0, self.sp_t1, self.b_in, self.b_out):
            w.setEnabled(not pend)
        has_real = any(not x.get("pending") for x in self.selected_videos())
        for w in (self.btn_transcribe, self.btn_retr, self.btn_with):
            w.setEnabled(has_real)
        self.btn_dl.setEnabled(pend)
        self._update_catalogue_buttons()

    def _update_catalogue_buttons(self):
        pend = sum(1 for v in self.videos if v.get("pending"))
        self.btn_dl_all.setEnabled(bool(pend))
        self.btn_dl_all.setText(f"Download all pending ({pend})" if pend else "Download all pending")
        self.btn_hunt.setEnabled(bool(pend))
        try:
            has_ch = bool(br.read_catalogue()["channels"])
        except Exception:  # noqa: BLE001
            has_ch = False
        self.btn_refresh_ch.setEnabled(has_ch)
        cur = self._current
        self.btn_dl.setEnabled(bool(cur and cur.get("pending")))

    def _show_transcript(self, v: dict):
        if v.get("pending"):
            self._tr_segments, self._tr_ranges = [], []
            self.txt.setPlainText(
                "This video is listed from a YouTube channel but has not been downloaded yet.\n\n"
                + (f"URL: {v.get('url')}\n\n" if v.get("url") else "")
                + "Press “Download” under the video list (or “Download all pending”) to fetch it into the "
                  "archive — then it behaves like any other video here (preview, transcribe, cut).")
            self.lbl_tr.setText("Transcript — not downloaded yet")
            self.ed_find.setEnabled(False)
            self.txt.setExtraSelections([])
            self._hl_idx = None
            self.btn_edit.setEnabled(False)
            self.btn_versions.setEnabled(False)
            self.btn_names.setEnabled(False)
            self.txt.viewport().setCursor(Qt.IBeamCursor)
            return
        text = br.read_transcript(v)
        sp = br.speaker_summary(v)
        sp_txt = ("   ·   " + ", ".join(f"{s['label']} {s['share']}%" for s in sp["speakers"])) if sp else ""
        if sp:
            self.btn_names.setText("Name speakers…")
            self.btn_names.setToolTip("Rename SPEAKER_1 / SPEAKER_2 … to real names in the transcript")
            self.btn_names.setEnabled(True)
        else:
            self.btn_names.setText("Add speaker labels")
            self.btn_names.setToolTip(
                "Detect who spoke when and label the transcript paragraphs, reusing the cached Whisper "
                "words (no re-transcription). Needs pyannote.audio + torch and a Hugging Face token — "
                "see Settings → Transcription.")
            self.btn_names.setEnabled(bool(text))
        self._tr_segments, self._tr_ranges = [], []
        if text:
            self.txt.setPlainText(text)
            segs = br.transcript_segments(v) or []
            self._tr_segments = segs
            self._tr_ranges = self._build_ranges(text, segs)
            hint = "   ·   click a paragraph to jump the video there" if self._tr_ranges else \
                   "   ·   no timings for this transcript yet — retranscribe to enable click-to-jump"
            stale, why = br.transcript_stale(v)
            stale_txt = ("   ·   ⚠ made with other settings (" + why +
                         ") — press “Re-transcribe selected” to apply the current Settings") if stale else ""
            self.lbl_tr.setText(f"Transcript — {len(text):,} chars" + sp_txt + hint + stale_txt)
            self.ed_find.setEnabled(True)
        else:
            self.txt.setPlainText("No transcript for this video yet.\n\n"
                                  "Press “Transcribe selected” — Whisper model, device and speaker labels "
                                  "are in Settings → Transcription settings… — or go to Search & Cut and "
                                  "press “Locate (ASR)”: both transcribe on demand.")
            self.lbl_tr.setText("Transcript — none yet")
            self.ed_find.setEnabled(False)
        self.txt.setExtraSelections([])
        self._hl_idx = None
        self.btn_edit.setEnabled(bool(text))
        self.btn_versions.setEnabled(bool(text))
        self.txt.viewport().setCursor(Qt.PointingHandCursor
                                      if (self._tr_ranges and not self._editing) else Qt.IBeamCursor)

    @staticmethod
    def _build_ranges(text: str, segs: list[dict]) -> list[tuple[int, int, dict]]:
        """Locate each timed paragraph inside the displayed transcript text."""
        out: list[tuple[int, int, dict]] = []
        pos = 0
        for seg in segs:
            body = (seg.get("text") or "").strip()
            if not body:
                continue
            spk = seg.get("speaker")
            para = f"{spk}: {body}" if spk else body
            i = text.find(para, pos)
            if i >= 0:
                j = i + len(para)
            else:
                i = text.find(body, pos)              # tolerate a differing speaker prefix / layout
                if i < 0:
                    continue
                j = i + len(body)
            out.append((i, j, seg))
            pos = j
        return out

    # ---------------------------------------------------------------- click-to-seek in the transcript
    def eventFilter(self, obj, event):
        if (obj is self.txt.viewport() and event.type() == QEvent.MouseButtonRelease
                and event.button() == Qt.LeftButton and self._tr_ranges and not self._editing):
            if not self.txt.textCursor().hasSelection():
                cur = self.txt.cursorForPosition(event.pos())
                self._jump_to_cursor(cur.position())
        return super().eventFilter(obj, event)

    def _jump_to_cursor(self, pos: int):
        """Seek the preview video to the timed paragraph under (or nearest to) a transcript click."""
        if not self._tr_ranges or not self._current:
            return
        best_i = None
        for i, (a, b, seg) in enumerate(self._tr_ranges):
            if a <= pos <= b:
                best_i = i
                break
        if best_i is None:    # clicked in the blank space between paragraphs -> nearest paragraph
            best_i = min(range(len(self._tr_ranges)),
                         key=lambda i: min(abs(pos - self._tr_ranges[i][0]), abs(pos - self._tr_ranges[i][1])))
        a, b, seg = self._tr_ranges[best_i]
        start = float(seg.get("start") or 0.0)
        self.player.seek_and_play(max(0.0, start - 0.25), self._current["mp4"])
        self._hl_idx = None
        self._highlight_segment(best_i)                 # immediate feedback; follow keeps it in sync
        who = seg.get("speaker")
        self.win.status_msg(f"▶ {br.fmt_time(start)} — " + (f"{who}: " if who else "") +
                            (seg.get("text") or "")[:80])

    # ---------------------------------------------------------------- follow the playhead
    def _seg_index_for(self, t: float) -> int | None:
        """Index of the timed paragraph being spoken at time t (None before the first one)."""
        idx = None
        for i, (_a, _b, seg) in enumerate(self._tr_ranges):
            if float(seg.get("start") or 0.0) <= t + 0.05:
                idx = i
            else:
                break
        return idx

    def _follow_playhead(self, t: float):
        """Highlight (and reveal) the transcript paragraph that is being spoken as the video plays."""
        if self._editing or not self._tr_ranges or not self._current or not self._current.get("mp4"):
            return
        # only follow when the preview is playing THIS video (not a clip / another file)
        if not self.player._path or os.path.abspath(self._current.get("mp4", "")) != self.player._path:
            return
        idx = self._seg_index_for(float(t))
        if idx is not None:
            self._highlight_segment(idx)

    def _highlight_segment(self, idx: int):
        """Amber highlight on the timed paragraph at `idx`; scrolls it into view when it changes."""
        if not (0 <= idx < len(self._tr_ranges)):
            return
        if idx == self._hl_idx:
            return
        a, b, seg = self._tr_ranges[idx]
        sel = QTextEdit.ExtraSelection()
        fmt = QTextCharFormat()
        fmt.setBackground(QColor(224, 160, 48, 95))
        c = QTextCursor(self.txt.document())
        c.setPosition(a)
        c.setPosition(b, QTextCursor.KeepAnchor)
        sel.cursor = c
        sel.format = fmt
        self.txt.setExtraSelections([sel])
        self._hl_idx = idx
        self._scroll_to_pos(a)

    def _scroll_to_pos(self, pos: int):
        """Keep the highlighted paragraph inside the transcript view (a little below the top).

        QPlainTextEdit's vertical scrollbar counts text blocks, so scroll to the block of the
        paragraph minus a small margin instead of pixels.
        """
        doc = self.txt.document()
        blk = doc.findBlock(pos)
        if not blk.isValid():
            return
        sb = self.txt.verticalScrollBar()
        c = QTextCursor(doc)
        c.setPosition(pos)
        lh = max(8, self.txt.fontMetrics().lineSpacing())
        vh = self.txt.viewport().height()
        sb.setValue(min(sb.maximum(), max(sb.minimum(), blk.blockNumber() - 1)))
        for _ in range(8):                        # nudge by whole blocks until it sits near the top
            top = self.txt.cursorRect(c).top()
            if 0 <= top <= vh - 24:
                break
            step = int(round((top - 24) / lh))
            if step == 0:
                step = 1 if top > 0 else -1
            nv = max(sb.minimum(), min(sb.maximum(), sb.value() + step))
            if nv == sb.value():
                break
            sb.setValue(nv)

    # ---------------------------------------------------------------- edit text + versions
    def _set_editing(self, on: bool):
        self._editing = bool(on)
        if on:
            self._hl_idx = None
            self.txt.setExtraSelections([])
        self.txt.setReadOnly(not on)
        self.btn_edit.setText("Save changes" if on else "Edit text")
        self.btn_edit_cancel.setVisible(on)
        self.btn_edit_cancel.setEnabled(on)
        self.txt.viewport().setCursor(Qt.IBeamCursor if on else
                                      (Qt.PointingHandCursor if self._tr_ranges else Qt.IBeamCursor))

    def _toggle_edit(self):
        if self._editing:
            self._save_edit()
            return
        v = self._current
        if not v or not br.read_transcript(v):
            return
        # show the timed paragraph view so the paragraph count (=> timings) stays editable
        self.txt.setPlainText(br.editable_transcript(v))
        self._set_editing(True)
        self.txt.setFocus()
        self.win.status_msg("Editing transcript — change the text, then press “Save changes” "
                            "(a version of the current text is kept; keep one blank line between paragraphs)")

    def _cancel_edit(self):
        if not self._editing:
            return
        self._set_editing(False)
        if self._current:
            self._show_transcript(self._current)
        self.win.status_msg("Edit cancelled — transcript unchanged")

    def _confirm_leave_edit(self):
        """Leaving the video while editing: offer to save, otherwise discard."""
        v = self._current
        new = self.txt.toPlainText().strip()
        old = br.editable_transcript(v).strip() if v else ""
        if v and new and new != old:
            if QMessageBox.question(self, "Save transcript edits?",
                                    f"Save your edits to “{v['title'][:55]}” before switching videos?",
                                    QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes) == QMessageBox.Yes:
                self._save_edit()
        self._set_editing(False)

    def _save_edit(self) -> bool:
        v = self._current
        if not v:
            self._set_editing(False)
            return False
        new_text = self.txt.toPlainText().replace("\r\n", "\n").strip()
        old_text = br.editable_transcript(v).strip()        # what the editor was opened with
        if not new_text:
            QMessageBox.warning(self, "Cannot save", "The transcript cannot be empty.")
            return False
        if new_text == old_text:
            self._set_editing(False)
            self._show_transcript(v)
            return True
        plan = br.plan_transcript_edit(v, new_text)
        if plan["segments"] and not plan["timing_ok"]:
            if QMessageBox.question(
                    self, "Paragraph count changed",
                    f"The text now has {plan['paragraphs']} paragraphs but its timings have "
                    f"{plan['segments']}.\n\nIf you save like this, click-a-paragraph-to-jump is switched "
                    "off for this video until you re-transcribe (your text is kept, and the old text is "
                    "stored as a version).\n\nSave anyway?",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return False
        try:
            res = br.save_edited_transcript(v, new_text, self.win.log)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "Could not save", str(e))
            return False
        self._set_editing(False)
        self._show_transcript(v)
        note = "timings updated" if res["timing_ok"] else "timings cleared — re-transcribe to restore click-to-jump"
        msg = (f"Transcript saved · {res['paragraphs']} paragraphs · {note} · "
               f"version {os.path.basename(res['version'])} kept")
        self.win.status_msg(msg)
        self.win.log(msg)
        return True

    def _show_versions(self):
        v = self._current
        if not v:
            return
        if self._editing:
            self._cancel_edit()
        dlg = TranscriptVersionsDialog(self, v)
        if dlg.exec() != QDialog.Accepted or not dlg.chosen:
            return
        try:
            res = br.restore_transcript_version(v, dlg.chosen, self.win.log)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "Could not restore", str(e))
            return
        self._show_transcript(v)
        msg = (f"Transcript restored from {os.path.basename(dlg.chosen)[:-4]} · "
               + ("timings updated" if res["timing_ok"] else "timings cleared — re-transcribe to restore click-to-jump"))
        self.win.status_msg(msg)
        self.win.log(msg)

    # ---------------------------------------------------------------- transcript find/send
    def _find(self):
        q = self.ed_find.text().strip()
        if not q or not self.ed_find.isEnabled():
            return
        if not self.txt.find(q):
            cur = self.txt.textCursor()
            cur.movePosition(QTextCursor.Start)
            self.txt.setTextCursor(cur)
            self.txt.find(q)

    def _send(self):
        if not self._current or not br.read_transcript(self._current):
            return
        cur = self.txt.textCursor()
        text = cur.selectedText().replace("\u2029", " ").strip()
        if not text:
            cur.select(QTextCursor.LineUnderCursor)
            text = cur.selectedText().strip()
        if not text:
            return
        text = " ".join(text.split())[:110]
        self.win.goto_search(text)

    # ---------------------------------------------------------------- cut a range
    def _cut(self):
        v = self.current_video()
        if not v:
            return
        t0, t1 = self.sp_t0.value(), self.sp_t1.value()
        if t1 - t0 < 0.3:
            QMessageBox.warning(self, "Bad range", "Out must be at least 0.3 s after In.")
            return
        name = self.ed_name.text().strip() or f"{self.win.next_clip_order():03d}_{br.slug(v['title'], 36)}"
        st = br.settings()
        if os.path.exists(br.clip_path(name)) and st["confirm_overwrite"]:
            if QMessageBox.question(self, "Overwrite?", f"{name}.mp4 exists. Overwrite?") != QMessageBox.Yes:
                return
        treat = br.resolve_treatment(None, v.get("probe"))      # Settings → Editing defaults
        self.win.run_task(f"Cutting range from {v['title'][:40]}", br.cut_range_clip, self._cut_done,
                          v, t0, t1, name, treat, st["edit_flip"])

    def _cut_done(self, meta):
        self.win.refresh_library()
        self.win.log(f"Range clip ready: {meta['clip']} ({meta['dur']}s)")
        self.win.status_msg(f"✓ {os.path.basename(meta['clip'])}  {meta['dur']}s")
        self.player.load(meta["clip"], autoplay=True)

    # ---------------------------------------------------------------- channel catalogue actions
    def _dl_progress(self, d: dict):
        if d.get("event"):
            return
        self.win.status_msg(f"Downloading {d.get('index', '?')}/{d.get('total', '?')}: "
                            f"{str(d.get('title', ''))[:60]}")

    def _download_selected_placeholders(self):
        vids = [v for v in self.selected_videos() if v.get("pending")]
        if not vids:
            QMessageBox.information(self, "No placeholder selected",
                                    "Select a “not downloaded” row in the list, or use “Download all pending”.")
            return
        self._download_placeholders(vids)

    def _download_all_placeholders(self):
        vids = [v for v in self.videos if v.get("pending")]
        if not vids:
            return
        self._download_placeholders(vids)

    def _download_placeholders(self, vids):
        vids = [v for v in vids if v.get("pending")]
        if not vids:
            return
        if len(vids) > 1:
            if QMessageBox.question(self, "Download placeholders",
                                    f"Download {len(vids)} placeholder video(s) into the archive?\n\n"
                                    "Subtitles and auto-transcribe follow Settings → Import & Download.") \
                    != QMessageBox.Yes:
                return
        ids = [v["id"] for v in vids]
        label = (f"Downloading: {vids[0]['title'][:40]}" if len(vids) == 1
                 else f"Downloading {len(vids)} placeholder videos")
        self.win.run_task(label, self._dl_job, self._dl_done, ids, on_progress=self._dl_progress)

    @staticmethod
    def _dl_job(ids, log=None, progress=None):
        return br.catalogue_download(br.ROOT, ids, log=log, progress=progress)

    def _dl_done(self, res: dict):
        n = len(res.get("downloaded") or [])
        msg = (f"Downloaded {n} of {res.get('total', n)} placeholder video(s)"
               + (f" — {len(res.get('errors') or [])} error(s)" if res.get("errors") else "")
               + (" (cancelled)" if res.get("cancelled") else "")
               + f" · {res.get('pending', 0)} still pending")
        self.win.log(msg)
        for e in (res.get("errors") or [])[:5]:
            self.win.log("  ✗ " + str(e)[:200])
        self.win.reload_sources()
        self.win.status_msg(msg)

    def _refresh_channel(self):
        try:
            has_ch = bool(br.read_catalogue()["channels"])
        except Exception:  # noqa: BLE001
            has_ch = False
        if not has_ch:
            QMessageBox.information(self, "No channel cache",
                                    "This archive has no channel cache yet — create one from a YouTube channel in "
                                    "New archive (Target: YouTube channel → Create cache) or on Import & Download.")
            return
        self.win.run_task("Refreshing channel listing (no downloads)", br.catalogue_refresh,
                          self._refresh_done, br.ROOT)

    def _hunt_phrase(self):
        pending = [v for v in self.videos if v.get("pending")]
        if not pending:
            QMessageBox.information(self, "Nothing to hunt",
                                    "No pending cached videos. Create or refresh a channel cache first — "
                                    "placeholders marked “not downloaded” are what gets hunted.")
            return
        sel = [v for v in self.selected_videos() if v.get("pending")]
        dlg = PhraseHuntDialog(self, len(pending), len(sel), br.settings())
        if dlg.exec() != QDialog.Accepted:
            return
        opt = dlg.options()
        vids = sel if opt["scope"] == "selected" else pending
        ids = [v["id"] for v in vids]
        try:
            br.save_settings({"hunt_before_s": opt["before"], "hunt_after_s": opt["after"],
                              "hunt_delete_video": opt["delete_video"]})
        except Exception:  # noqa: BLE001
            pass
        br.clear_transcription_cancel()
        self.btn_stop_tr.setEnabled(True)             # Stop cancels the hunt after the current step
        phrases = opt["phrases"]
        what = (f"“{phrases[0][:28]}”" if len(phrases) == 1 else f"{len(phrases)} phrases")
        label = f"Hunting {what} in {len(ids)} cached video(s)"
        self.win.run_task(label, self._hunt_job, self._hunt_done, ids, phrases, opt["before"],
                          opt["after"], opt["delete_video"], on_progress=self._hunt_progress)

    @staticmethod
    def _hunt_job(ids, phrases, before, after, delete_video, log=None, progress=None):
        return br.hunt_cached_phrase(br.ROOT, ids, phrases, before, after, delete_video,
                                     log=log, progress=progress)

    def _hunt_progress(self, d: dict):
        if d.get("event"):
            return
        self.win.status_msg(f"Hunting {d.get('index', '?')}/{d.get('total', '?')}: "
                            f"{str(d.get('title', ''))[:48]} — {d.get('stage', '')}")

    def _hunt_done(self, res: dict):
        self.btn_stop_tr.setEnabled(False)
        br.clear_transcription_cancel()
        fp = res.get("found_phrases") or []
        hits = (" (“" + "”, “".join(fp[:4]) + (f"” +{len(fp) - 4}" if len(fp) > 4 else "") + "”)") if fp else ""
        msg = (f"Phrase hunt: {res.get('scanned', 0)} scanned, {res.get('found', 0)} with hits{hits}, "
               f"{len(res.get('clips') or [])} clip(s) cut"
               + (f", {res.get('deleted', 0)} video(s) removed (transcripts kept)" if res.get("deleted") else "")
               + (" (cancelled)" if res.get("cancelled") else ""))
        self.win.log(msg)
        for e in (res.get("errors") or [])[:6]:
            self.win.log("  ✗ " + str(e)[:200])
        self.win.refresh_library()
        self.win.reload_sources()          # starts the refresh task first…
        self.win.status_msg(msg)           # …then keep the summary on the status bar

    def _refresh_done(self, res: dict):
        msg = (f"Channel refresh: {res.get('added', 0)} new video(s) added as placeholders, "
               f"{res.get('pending', 0)} pending — nothing downloaded")
        self.win.log(msg)
        for t in (res.get("new_titles") or [])[:10]:
            self.win.log("  + " + t[:100])
        self.win.status_msg(msg)
        self.win.reload_sources()

    # ---------------------------------------------------------------- transcribe (multi)
    @staticmethod
    def _tr_plan():
        """(speakers, model, device, summary, note) from the current Settings."""
        st = br.tr_settings()
        s = br.settings()
        speakers = st["mode"] == "speakers"
        note = ""
        if speakers and not br.diarization_status()[0]:
            speakers = False
            note = "Speaker labels are unavailable here — transcribing as text only."
        lang = s["whisper_lang"] or "auto"
        summary = (f"Whisper {st['model']} on {st['device']}, language {lang}"
                   + (", prompt set" if s["whisper_prompt"] else "")
                   + (", speaker labels on" if speakers else ", text only"))
        return speakers, st["model"], st["device"], summary, note

    def _start_batch(self, vids, model, device, speakers, force: bool, num_speakers=None):
        label = "Re-transcribing" if force else "Transcribing"
        if len(vids) > 1:
            label += f" {len(vids)} videos"
        elif vids:
            label += f": {vids[0]['title'][:40]}"
        br.clear_transcription_cancel()
        self.btn_stop_tr.setEnabled(True)
        self.win.run_task(label, self._batch_job, self._transcribed, vids, model, device,
                          speakers, force, num_speakers, on_progress=self._progress)

    def _stop_transcription(self):
        br.cancel_transcription()
        self.btn_stop_tr.setEnabled(False)
        self.win.status_msg("Stopping after the current step…")

    def _ask_speaker_count(self, title: str, detail: str):
        """SpeakerCountDialog wrapper; returns the chosen count ('auto'/1/2/3/'4+') or None if cancelled."""
        dlg = SpeakerCountDialog(self, title, detail, "auto")
        if dlg.exec() != QDialog.Accepted:
            return None
        return dlg.choice

    def _transcribe(self):
        sel = self.selected_videos()
        vids = [v for v in sel if not v.get("pending")]
        if not vids:
            if sel:
                QMessageBox.information(self, "Not downloaded",
                                        "The selected row(s) are channel placeholders — press “Download” first.")
            else:
                QMessageBox.information(self, "No video", "Select one or more videos in the list first.")
            return
        if len(sel) > len(vids):
            self.win.log(f"{len(sel) - len(vids)} selected placeholder(s) skipped — download them before transcribing.")
        speakers, model, device, summary, note = self._tr_plan()
        if note:
            self.win.log(note)
        confirm = br.settings()["confirm_retranscribe"]
        have = [v for v in vids if v.get("has_transcript")]
        force = False
        num_speakers = None
        if speakers and len(vids) == 1:
            # single video + speaker labels: the per-video speaker count dialog doubles as confirm
            detail = (f"“{vids[0]['title'][:70]}”\n\n{summary}\n\n"
                      + ("This video already has a transcript — it will be redone; the original is kept once "
                         "as <name>.orig.txt.\n\n" if have else "")
                      + "How many speakers should be expected?")
            num_speakers = self._ask_speaker_count("Transcribe with speaker labels", detail)
            if num_speakers is None:
                return
            force = bool(have)
        else:
            if len(have) == len(vids) and vids:
                # everything selected is already transcribed: offer to redo it with the current settings
                if confirm and QMessageBox.question(
                        self, "Re-transcribe?",
                        f"All {len(vids)} selected video(s) already have a transcript.\n\n"
                        f"Re-transcribe with the current settings ({summary})?\n\n"
                        "Existing transcripts are kept once as <name>.orig.txt.") != QMessageBox.Yes:
                    return
                force = True
            elif have and speakers and confirm:
                if QMessageBox.question(self, "Re-run with speaker labels?",
                                        f"{len(have)} of {len(vids)} selected video(s) already have a transcript.\n"
                                        f"They will be re-transcribed and re-labelled using current settings ({summary}).\n"
                                        "The original transcript is kept once as <name>.orig.txt.\n\n"
                                        "Continue?") != QMessageBox.Yes:
                    return
                force = True
        self._start_batch(vids, model, device, speakers, force, num_speakers)

    def _retranscribe(self):
        """Redo the selected video(s) from scratch with the current Settings, ignoring caches."""
        sel = self.selected_videos()
        vids = [v for v in sel if not v.get("pending")]
        if not vids:
            if sel:
                QMessageBox.information(self, "Not downloaded",
                                        "The selected row(s) are channel placeholders — press “Download” first.")
            else:
                QMessageBox.information(self, "No video", "Select one or more videos in the list first.")
            return
        if len(sel) > len(vids):
            self.win.log(f"{len(sel) - len(vids)} selected placeholder(s) skipped — download them before transcribing.")
        speakers, model, device, summary, note = self._tr_plan()
        if note:
            self.win.log(note)
        num_speakers = None
        if speakers and len(vids) == 1:
            detail = (f"Re-transcribe “{vids[0]['title'][:70]}” from scratch:\n\n{summary}\n\n"
                      "Cached Whisper words and existing transcripts are ignored and replaced.\n"
                      "The previous transcript is kept once as <name>.orig.txt.\n\n"
                      "How many speakers should be expected?")
            num_speakers = self._ask_speaker_count("Re-transcribe with speaker labels", detail)
            if num_speakers is None:
                return
        elif br.settings()["confirm_retranscribe"]:
            if QMessageBox.question(
                    self, "Re-transcribe with current settings?",
                    f"Re-transcribe {len(vids)} video(s) from scratch:\n\n    {summary}\n\n"
                    "Cached Whisper words and existing transcripts are ignored and replaced.\n"
                    "The previous transcript is kept once as <name>.orig.txt.") != QMessageBox.Yes:
                return
        self._start_batch(vids, model, device, speakers, True, num_speakers)

    def _transcribe_missing(self):
        vids = [v for v in self.filtered if not v.get("has_transcript") and not v.get("pending")]
        if not vids:
            QMessageBox.information(self, "Nothing missing", "Every video shown already has a transcript.")
            return
        speakers, model, device, summary, note = self._tr_plan()
        if note:
            self.win.log(note)
        if br.settings()["confirm_retranscribe"]:
            if QMessageBox.question(self, "Transcribe all missing",
                                    f"Transcribe {len(vids)} video(s) that have no transcript yet?\n\n"
                                    f"{summary}") != QMessageBox.Yes:
                return
        self._start_batch(vids, model, device, speakers, False)

    def _transcribe_with(self):
        """One-off transcription options for the selected rows (Settings unchanged)."""
        sel = self.selected_videos()
        vids = [v for v in sel if not v.get("pending")]
        if not vids:
            if sel:
                QMessageBox.information(self, "Not downloaded",
                                        "The selected row(s) are channel placeholders — press “Download” first.")
            else:
                QMessageBox.information(self, "No video", "Select one or more videos in the list first.")
            return
        if len(sel) > len(vids):
            self.win.log(f"{len(sel) - len(vids)} selected placeholder(s) skipped — download them before transcribing.")
        dlg = TranscribeWithDialog(self, len(vids))
        if dlg.exec() != QDialog.Accepted:
            return
        opt = dlg.options()
        if opt["speakers"] and not br.diarization_status()[0]:
            self.win.log("Speaker labels are unavailable here — transcribing as text only.")
            opt["speakers"] = False
        br.clear_transcription_cancel()
        self.btn_stop_tr.setEnabled(True)
        self.win.run_task(f"Transcribing {len(vids)} video(s) with one-off options", self._with_job,
                          self._transcribed, vids, opt["overrides"], opt["speakers"],
                          opt["num_speakers"], opt["force"], on_progress=self._progress)

    @staticmethod
    def _with_job(vids, overrides, speakers, num_speakers, force, log=None, progress=None):
        return br.transcribe_with_options(vids, overrides, speakers, num_speakers, force, log, progress)

    @staticmethod
    def _batch_job(vids, model, device, speakers, force=False, num_speakers=None, log=None, progress=None):
        return br.transcribe_many(vids, model, device, speakers, log, progress, force, num_speakers)

    def _progress(self, d: dict):
        if d.get("event"):
            return
        self.win.status_msg(f"Transcribing {d.get('index')}/{d.get('total')}: {d.get('title', '')[:60]}")

    def _transcribed(self, results):
        self.btn_stop_tr.setEnabled(False)
        if isinstance(results, dict):
            results = [results]
        sent = next((r for r in results if r.get("cancelled")), None)
        items = [r for r in results if r.get("title")]
        if sent:
            msg = f"Cancelled — {sent.get('done', len(items))} of {sent.get('total', '?')} video(s) transcribed"
        else:
            msg = f"Transcribed {len(items)} video(s)"
        spk = [r for r in items if r.get("speakers")]
        if spk:
            msg += " · speakers: " + "; ".join(
                f"{r['title'][:28]} = {', '.join(s['label'] + ' ' + str(s['share']) + '%' for s in r['speakers'])}"
                for r in spk[:4])
        self.win.log(msg)
        self.win.reload_sources()
        if self._current:                       # refresh transcript pane (new text / stale hint gone)
            self._show_transcript(self._current)
        self.win.status_msg(msg)

    # ---------------------------------------------------------------- speaker labels / naming
    def _speakers_btn(self):
        """Context action: add speaker labels to a plain transcript, or name existing speakers."""
        v = self._current
        if not v or v.get("pending"):
            return
        if br.speaker_summary(v):
            self._name_speakers()
        else:
            self._add_speakers()

    def _add_speakers(self):
        """Label an existing transcript with speakers (diarization on the cached Whisper words)."""
        v = self._current
        if not v:
            return
        if not br.read_transcript(v):
            QMessageBox.information(self, "No transcript", "Transcribe this video first, then add speaker labels.")
            return
        ok, msg = br.diarization_status()
        if not ok:
            QMessageBox.warning(self, "Speaker labels unavailable",
                                "Speaker labels need pyannote.audio + torch in the venv, plus a "
                                "Hugging Face token (Settings → Transcription).\n\n" + msg)
            return
        st = br.tr_settings()
        dev = br.settings()["diar_device"]
        detail = (f"Label “{v['title'][:70]}” with speakers?\n\n"
                  "Who spoke when is detected with pyannote and aligned to the existing Whisper words — "
                  "no re-transcription.\n"
                  f"Speaker-labels device: {dev}  ·  Whisper model of the words: {st['model']}\n\n"
                  "The plain transcript is rewritten as speaker-labelled paragraphs and kept once as "
                  "<name>.orig.txt.")
        count = self._ask_speaker_count("Add speaker labels", detail)
        if count is None:
            return
        br.clear_transcription_cancel()
        self.btn_stop_tr.setEnabled(True)
        self.win.run_task(f"Adding speaker labels: {v['title'][:40]}", br.add_speaker_labels,
                          self._speakers_done, v, st["model"], st["device"], count,
                          on_progress=self._diar_progress)

    def _diar_progress(self, d: dict):
        parts = [d.get("file") or ""]
        if d.get("pct") is not None:
            parts.append(f"{float(d.get('pct') or 0):.0f}%")
        if d.get("speed"):
            parts.append(str(d["speed"]))
        self.win.status_msg(" · ".join(p for p in parts if p))

    def _speakers_done(self, meta):
        self.btn_stop_tr.setEnabled(False)
        sp = meta.get("speakers") or []
        msg = (f"Speaker labels added — {meta.get('speaker_count', len(sp))} speaker(s): "
               + ", ".join(f"{s['label']} {s['share']}%" for s in sp[:8]))
        self.win.log(msg)
        self.win.reload_sources()
        if self._current:
            self._show_transcript(self._current)
        self.win.status_msg(msg)

    def _name_speakers(self):
        v = self._current
        if not v:
            return
        meta = br.speaker_summary(v)
        if not meta:
            QMessageBox.information(self, "No speakers", "Transcribe this video with “Text + speaker labels” first.")
            return
        dlg = NameSpeakersDialog(meta, br.known_speaker_names(), self)
        if dlg.exec() != QDialog.Accepted or not dlg.mapping:
            return
        try:
            br.rename_speakers(v, dlg.mapping, self.win.log)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "Could not rename", str(e))
            return
        self.win.status_msg("Speaker names: " + ", ".join(f"{k} → {n}" for k, n in dlg.mapping.items()))
        self.win.reload_sources()
        if self._current:
            self._show_transcript(self._current)          # show the renamed paragraphs
