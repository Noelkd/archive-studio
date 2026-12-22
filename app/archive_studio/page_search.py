"""page_search.py - Search & Cut: transcript search -> word-accurate locate -> cut + verify."""
from __future__ import annotations

import os

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout,
                               QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox,
                               QPushButton, QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout,
                               QWidget)

from . import bridge as br
from .player import VideoPlayer

TREATMENTS = [
    ("A — Full frame (landscape ≥720p)", "A"),
    ("B — Blur-fill (portrait footage)", "B"),
    ("C — Audio over title card", "C"),
]


class SearchPage(QWidget):
    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.hits: list[dict] = []
        self.cands: list[dict] = []
        self._cand_phrase = None
        self._name_touched = False

        # ---- query row
        self.ed_phrase = QLineEdit()
        self.ed_phrase.setPlaceholderText("spoken phrase, e.g.  I've been poor my whole life")
        self.ed_phrase.returnPressed.connect(self.search)
        self.ed_phrase.textEdited.connect(self._suggest_name)
        btn_search = QPushButton("Search transcripts")
        btn_search.clicked.connect(self.search)
        self.ed_hint = QLineEdit()
        self.ed_hint.setPlaceholderText("optional: video title hint (substring)")
        btn_locate = QPushButton("Locate (ASR)")
        btn_locate.setToolTip("Resolve the phrase to word-accurate timecodes in the audio")
        btn_locate.clicked.connect(self.locate)

        row1 = QHBoxLayout()
        row1.addWidget(QLabel("Phrase:"))
        row1.addWidget(self.ed_phrase, 2)
        row1.addWidget(btn_search)
        row1.addSpacing(12)
        row1.addWidget(QLabel("Hint:"))
        row1.addWidget(self.ed_hint, 1)
        row1.addWidget(btn_locate)

        # ---- options row
        self.ed_name = QLineEdit()
        self.ed_name.setPlaceholderText("clip name (auto)")
        self.ed_name.textEdited.connect(lambda *_: setattr(self, "_name_touched", True))
        self.cmb_treat = QComboBox()
        for label, _ in TREATMENTS:
            self.cmb_treat.addItem(label)
        self.chk_flip = QCheckBox("Upside-down source (rotate 180°)")
        self.chk_flip.setToolTip("Applies hflip+vflip before scaling (for phone footage filmed upside down)")
        self.cmb_model = QComboBox()
        self.cmb_model.addItems(["medium", "small.en", "large-v3", "large-v2", "base.en"])
        self.cmb_device = QComboBox()
        self.cmb_device.addItems(["cuda", "cpu"])
        self.chk_add = QCheckBox("Add to timeline after cut")
        self.chk_add.setChecked(True)

        row2 = QHBoxLayout()
        row2.addWidget(QLabel("Name:"))
        row2.addWidget(self.ed_name, 2)
        row2.addWidget(QLabel("Treatment:"))
        row2.addWidget(self.cmb_treat, 1)
        row2.addWidget(self.chk_flip)
        row3 = QHBoxLayout()
        row3.addWidget(QLabel("Whisper model:"))
        row3.addWidget(self.cmb_model)
        row3.addWidget(self.cmb_device)
        row3.addSpacing(16)
        row3.addWidget(self.chk_add)
        row3.addStretch()

        # ---- transcript hits
        self.tbl_hits = QTableWidget(0, 5)
        self.tbl_hits.setHorizontalHeaderLabels(["Ratio", "Date", "Video", "ID", "Excerpt"])
        self.tbl_hits.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl_hits.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tbl_hits.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl_hits.verticalHeader().setVisible(False)
        self.tbl_hits.horizontalHeader().setSectionResizeMode(4, QHeaderView.Stretch)
        for c, w in ((0, 56), (1, 86), (2, 300), (3, 40)):
            self.tbl_hits.setColumnWidth(c, w)
        self.tbl_hits.itemSelectionChanged.connect(self._hit_selected)
        self.tbl_hits.itemDoubleClicked.connect(lambda *_: self._use_hit_and_locate())

        # ---- located candidates
        self.tbl_cands = QTableWidget(0, 7)
        self.tbl_cands.setHorizontalHeaderLabels(["Score", "In (t0)", "Out (t1)", "Dur", "Date",
                                                  "Video", "Matched text"])
        self.tbl_cands.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl_cands.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tbl_cands.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl_cands.verticalHeader().setVisible(False)
        self.tbl_cands.horizontalHeader().setSectionResizeMode(6, QHeaderView.Stretch)
        for c, w in ((0, 56), (1, 84), (2, 84), (3, 56), (4, 86), (5, 260)):
            self.tbl_cands.setColumnWidth(c, w)
        self.tbl_cands.itemSelectionChanged.connect(self._cand_selected)

        btn_cut = QPushButton("Cut this clip  (locate → cut → verify)")
        btn_cut.setObjectName("primary")
        btn_cut.clicked.connect(self.cut)
        self.lbl_status = QLabel("Type a phrase and press Enter. Transcript search is instant; Locate runs Whisper on a 70 s window around the guess.")
        self.lbl_status.setWordWrap(True)
        self.lbl_status.setStyleSheet("color:#9a9a9a;")
        self.lbl_excerpt = QLabel("")
        self.lbl_excerpt.setWordWrap(True)
        self.lbl_excerpt.setStyleSheet("color:#d8c08a; padding:4px;")

        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        lv.addWidget(QLabel("1 · Transcript matches (no audio touched)"))
        lv.addWidget(self.tbl_hits, 2)
        lv.addWidget(self.lbl_excerpt)
        lv.addWidget(QLabel("2 · Word-accurate candidates (from ASR)"))
        lv.addWidget(self.tbl_cands, 3)
        lv.addWidget(self.lbl_status)
        lv.addWidget(btn_cut, 0, Qt.AlignRight)

        self.player = VideoPlayer()
        split = QSplitter(Qt.Horizontal)
        split.addWidget(left)
        split.addWidget(self.player)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        split.setSizes([820, 440])

        lay = QVBoxLayout(self)
        lay.addLayout(row1)
        lay.addLayout(row2)
        lay.addLayout(row3)
        lay.addWidget(split, 1)

    # ------------------------------------------------------------------ naming
    def _suggest_name(self):
        if self._name_touched:
            return
        phrase = self.ed_phrase.text().strip()
        if not phrase:
            self.ed_name.setText("")
            return
        n = self.win.next_clip_order()
        self.ed_name.setText(f"{n:03d}_{br.slug(phrase, 40)}")

    def set_phrase(self, text: str):
        self.ed_phrase.setText(text)
        self._suggest_name()
        self.search()

    def _use_hit_and_locate(self):
        row = self.tbl_hits.currentRow()
        if 0 <= row < len(self.hits):
            self.ed_hint.setText(self.hits[row]["title"][:50])
            self.locate()

    # ------------------------------------------------------------------ search
    def search(self):
        phrase = self.ed_phrase.text().strip()
        if not phrase:
            return
        self.win.run_task("Searching transcripts", br.search_transcripts, self._search_done, phrase)

    def _search_done(self, hits):
        self.hits = hits
        self.tbl_hits.setRowCount(len(hits))
        for r, h in enumerate(hits):
            vals = [f"{h['ratio']:.2f}", h["date"], h["title"], str(h["id"]),
                    " ".join(h["excerpt"].split())[:200]]
            for c, v in enumerate(vals):
                self.tbl_hits.setItem(r, c, QTableWidgetItem(v))
        self.tbl_cands.setRowCount(0)
        self.cands = []
        self.lbl_excerpt.setText("")
        if not hits and not br.video_list():
            self.lbl_status.setText("No transcripts in this workspace yet. Press “Locate (ASR)” — Whisper will "
                                    "transcribe the video on demand, save a transcript, then align the phrase.")
        else:
            self.lbl_status.setText(f"{len(hits)} transcript match(es). Select one and press Locate, or double-click to locate it directly.")
        if len(hits) == 1:
            self.tbl_hits.selectRow(0)
        self.win.log(f"Transcript search “{self.ed_phrase.text().strip()}”: {len(hits)} hits")

    def _hit_selected(self):
        row = self.tbl_hits.currentRow()
        if 0 <= row < len(self.hits):
            h = self.hits[row]
            self.lbl_excerpt.setText(f"…{h['excerpt'].strip()}…   —  {h['title'][:70]}  ({h['date']})")

    # ------------------------------------------------------------------ locate
    def locate(self):
        phrase = self.ed_phrase.text().strip()
        if not phrase:
            return
        hint = self.ed_hint.text().strip() or None
        self.win.run_task("Locating phrase (Whisper ASR)", br.locate_phrase, self._locate_done,
                          phrase, hint, self.cmb_model.currentText(), self.cmb_device.currentText())

    def _locate_done(self, res):
        self.cands = res
        self._cand_phrase = self.ed_phrase.text().strip()
        self.tbl_cands.setRowCount(len(res))
        for r, c in enumerate(res):
            vals = [f"{c['score']:.2f}", br.fmt_tc(c["t0"]), br.fmt_tc(c["t1"]),
                    f"{c['t1'] - c['t0']:.1f}s", c["date"], c["title"], " ".join(c["text"].split())]
            for k, v in enumerate(vals):
                self.tbl_cands.setItem(r, k, QTableWidgetItem(v))
        if res:
            self.tbl_cands.selectRow(0)
            self.lbl_status.setText(f"{len(res)} candidate(s) located. Preview on the right, then Cut this clip.")
        else:
            self.lbl_status.setText("No alignment. Try a different phrase (paraphrase) or remove the hint.")
        self.win.log(f"Locate “{self.ed_phrase.text().strip()}”: {len(res)} candidate(s)")

    def _cand_selected(self):
        row = self.tbl_cands.currentRow()
        if 0 <= row < len(self.cands):
            c = self.cands[row]
            self.player.preview_range(c["mp4"], c["t0"], c["t1"])

    # ------------------------------------------------------------------ cut
    def cut(self):
        phrase = self.ed_phrase.text().strip()
        if not phrase:
            return
        name = self.ed_name.text().strip() or f"{self.win.next_clip_order():03d}_{br.slug(phrase, 40)}"
        if not self.ed_name.text().strip():
            self.ed_name.setText(name)
        if os.path.exists(br.clip_path(name)):
            if QMessageBox.question(self, "Overwrite clip?", f"build/clips/{name}.mp4 already exists.\nOverwrite it?") != QMessageBox.Yes:
                return
        treat = TREATMENTS[self.cmb_treat.currentIndex()][1]
        hint = self.ed_hint.text().strip() or None
        cands = self.cands if (self.cands and self._cand_phrase == phrase) else None
        chosen = max(0, self.tbl_cands.currentRow()) if cands else 0
        self.win.run_task("Cutting + verifying clip", br.cut_phrase_clip, self._cut_done,
                          phrase, name, hint, treat, self.cmb_model.currentText(),
                          self.cmb_device.currentText(), self.chk_flip.isChecked(), cands, chosen)

    def _cut_done(self, meta):
        self.win.refresh_library()
        self.win.log(f"Clip ready: {meta['clip']}  ({meta['dur']}s, treatment {meta['treatment']}, "
                     f"verify {meta['verify']['ratio']})")
        if self.chk_add.isChecked():
            self.win.timeline.add_clip_by_name(os.path.basename(meta["clip"])[:-4])
        QGuiApplication.clipboard().setText(os.path.basename(meta["clip"])[:-4])
        self.lbl_status.setText(f"✓ {os.path.basename(meta['clip'])} — {meta['dur']}s, verify "
                                f"{meta['verify']['ratio']} ({'OK' if meta['verify']['ok'] else 'CHECK'}). Name copied to clipboard.")
        self.player.load(meta["clip"], start=0, autoplay=True)
