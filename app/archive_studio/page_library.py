"""page_library.py - clip library: browse, preview, trim/re-cut, flip, verify, rename, delete."""
from __future__ import annotations

import os
import subprocess

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout,
                               QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox,
                               QPlainTextEdit, QPushButton, QSplitter, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from . import bridge as br
from .page_search import TREATMENTS
from .player import VideoPlayer


class LibraryPage(QWidget):
    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.clips: list[dict] = []
        self.filtered: list[dict] = []

        self.ed_filter = QLineEdit()
        self.ed_filter.setPlaceholderText("filter by name / source / text…")
        self.ed_filter.textChanged.connect(self._apply_filter)
        self.cmb_kind = QComboBox()
        self.cmb_kind.addItems(["All clips", "Speech clips", "Cards / beats", "Failed verify"])
        self.cmb_kind.currentIndexChanged.connect(self._apply_filter)
        btn_refresh = QPushButton("Refresh")
        btn_refresh.clicked.connect(self.win.refresh_library)
        btn_folder = QPushButton("Open folder")
        btn_folder.clicked.connect(lambda: subprocess.Popen(["explorer", br.CLIPS]))

        top = QHBoxLayout()
        top.addWidget(QLabel("Library:"))
        top.addWidget(self.ed_filter, 1)
        top.addWidget(self.cmb_kind)
        top.addWidget(btn_refresh)
        top.addWidget(btn_folder)

        self.tbl = QTableWidget(0, 7)
        self.tbl.setHorizontalHeaderLabels(["#", "Name", "Dur", "Treat", "Verify", "Source video", "Text"])
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tbl.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.horizontalHeader().setSectionResizeMode(6, QHeaderView.Stretch)
        for c, w in ((0, 40), (1, 250), (2, 56), (3, 46), (4, 60), (5, 240)):
            self.tbl.setColumnWidth(c, w)
        self.tbl.itemSelectionChanged.connect(self._selected)

        # ---- right pane
        self.player = VideoPlayer()
        self.lbl_name = QLabel("—")
        self.lbl_name.setStyleSheet("font-weight:600;")
        self.lbl_src = QLabel("")
        self.lbl_src.setWordWrap(True)
        self.lbl_src.setStyleSheet("color:#999;")
        self.txt_meta = QPlainTextEdit()
        self.txt_meta.setReadOnly(True)
        self.txt_meta.setMaximumHeight(110)

        self.sp_t0 = QDoubleSpinBox()
        self.sp_t1 = QDoubleSpinBox()
        for sp in (self.sp_t0, self.sp_t1):
            sp.setDecimals(2)
            sp.setRange(0, 100000)
            sp.setSuffix(" s")
            sp.setSingleStep(0.1)
        btn_in = QPushButton("Set In = playhead")
        btn_in.clicked.connect(lambda: self._set_playhead(self.sp_t0))
        btn_out = QPushButton("Set Out = playhead")
        btn_out.clicked.connect(lambda: self._set_playhead(self.sp_t1))
        self.cmb_treat = QComboBox()
        for label, _ in TREATMENTS:
            self.cmb_treat.addItem(label)
        self.chk_flip = QCheckBox("Rotate 180°")
        self.ed_rename = QLineEdit()
        self.ed_rename.setPlaceholderText("new name")

        btn_recut = QPushButton("Re-cut from source (apply trim / treatment)")
        btn_recut.setObjectName("primary")
        btn_recut.clicked.connect(self._recut)
        btn_verify = QPushButton("Verify")
        btn_verify.setToolTip("Re-transcribe the clip and check it still contains the phrase")
        btn_verify.clicked.connect(self._verify)
        btn_add = QPushButton("Add to timeline")
        btn_add.clicked.connect(self._add)
        btn_rename = QPushButton("Rename")
        btn_rename.clicked.connect(self._rename)
        btn_delete = QPushButton("Delete")
        btn_delete.setObjectName("danger")
        btn_delete.clicked.connect(self._delete)

        form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.addRow("In (source t0):", self.sp_t0)
        form.addRow("Out (source t1):", self.sp_t1)
        form.addRow("Treatment:", self.cmb_treat)
        form.addRow("", self.chk_flip)
        r1 = QHBoxLayout()
        r1.addWidget(btn_in)
        r1.addWidget(btn_out)
        form.addRow("", r1)
        form.addRow("Rename to:", self.ed_rename)
        r2 = QHBoxLayout()
        r2.addWidget(btn_rename)
        r2.addWidget(btn_delete)
        form.addRow("", r2)
        r3 = QHBoxLayout()
        r3.addWidget(btn_add)
        r3.addWidget(btn_verify)
        form.addRow("", r3)

        right = QWidget()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(0, 0, 0, 0)
        rv.addWidget(self.lbl_name)
        rv.addWidget(self.lbl_src)
        rv.addWidget(self.player, 3)
        rv.addWidget(self.txt_meta)
        rv.addLayout(form)
        rv.addWidget(btn_recut)
        rv.addStretch()

        split = QSplitter(Qt.Horizontal)
        split.addWidget(self.tbl)
        split.addWidget(right)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)

        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(split, 1)

    # ---------------------------------------------------------------- data
    def set_clips(self, clips: list[dict]):
        cur = self.current()
        self.clips = clips
        self._apply_filter()
        if cur:
            for r, c in enumerate(self.filtered):
                if c["name"] == cur["name"]:
                    self.tbl.selectRow(r)
                    break

    def _apply_filter(self):
        f = self.ed_filter.text().strip().lower()
        kind = self.cmb_kind.currentIndex()
        out = []
        for c in self.clips:
            if f and f not in (c["name"] + " " + c["title"] + " " + c["text"]).lower():
                continue
            if kind == 1 and c["is_card"]:
                continue
            if kind == 2 and not c["is_card"]:
                continue
            if kind == 3 and (c["verify"].get("ok") or c["is_card"]):
                continue
            out.append(c)
        self.filtered = out
        self.tbl.setRowCount(len(out))
        for r, c in enumerate(out):
            v = c["verify"]
            vtxt = "card" if c["is_card"] else ("✓ " + f"{v.get('ratio', 0):.2f}" if v.get("ok") else
                                               ("✗ " + f"{v.get('ratio', 0):.2f}" if v else "—"))
            vals = [str(c["order"]), c["name"], f"{c['dur']:.1f}s", c["treatment"] or "—", vtxt,
                    c["title"][:60], " ".join((c["text"] or c["phrase"]).split())[:160]]
            for k, val in enumerate(vals):
                it = QTableWidgetItem(val)
                if k == 4 and not c["is_card"] and v.get("ok"):
                    it.setForeground(Qt.green)
                self.tbl.setItem(r, k, it)
        self.win.status_msg(f"{len(out)} / {len(self.clips)} clips in build/clips")

    def current(self) -> dict | None:
        r = self.tbl.currentRow()
        if 0 <= r < len(self.filtered):
            return self.filtered[r]
        return None

    # ---------------------------------------------------------------- selection
    def _selected(self):
        c = self.current()
        if not c:
            return
        j = c["meta"] or {}
        self.lbl_name.setText(f"{c['name']}   ·   {c['dur']:.2f}s")
        self.lbl_src.setText(f"{c['date']}  —  {c['title']}" + (f"   [{br.fmt_tc(c['t0'])} – {br.fmt_tc(c['t1'])}]" if c.get("t0") is not None else ""))
        self.txt_meta.setPlainText(c["text"] or c["phrase"] or f"(card) {j.get('text', '')}")
        self.sp_t0.setValue(float(c.get("t0") or 0.0))
        self.sp_t1.setValue(float(c.get("t1") or c["dur"]))
        idx = {"A": 0, "B": 1, "C": 2}.get(c["treatment"], 0)
        self.cmb_treat.setCurrentIndex(idx)
        self.chk_flip.setChecked(bool(c.get("flip")))
        self.ed_rename.setText(c["name"])
        if c["is_card"]:
            self.player.load(c["path"], start=0, autoplay=False)
        else:
            # source preview around the cut
            src = br._find_source_mp4(j) if j else None
            if src and c.get("t0") is not None:
                self.player.load(src, start=max(0.0, c["t0"] - 0.5), autoplay=False,
                                 loop_range=(max(0.0, c["t0"] - 0.3), c["t1"] + 0.3))
            else:
                self.player.load(c["path"], start=0, autoplay=False)

    def _set_playhead(self, spin: QDoubleSpinBox):
        spin.setValue(self.player.position())

    # ---------------------------------------------------------------- actions
    def _add(self):
        c = self.current()
        if c:
            self.win.timeline.add_clip_by_name(c["name"])

    def _recut(self):
        c = self.current()
        if not c:
            return
        if c["is_card"]:
            QMessageBox.information(self, "Card clip", "Cards have no source video. Edit them on the Title Cards page, or delete and re-render.")
            return
        t0, t1 = self.sp_t0.value(), self.sp_t1.value()
        if t1 - t0 < 0.3:
            QMessageBox.warning(self, "Bad range", "Out must be at least 0.3 s after In.")
            return
        treat = TREATMENTS[self.cmb_treat.currentIndex()][1]
        self.win.run_task(f"Re-cutting {c['name']}", br.recut, self._recut_done, c["name"], treat,
                          t0, t1, self.chk_flip.isChecked())

    def _recut_done(self, meta):
        self.win.refresh_library()
        self.win.timeline.refresh_item_duration(meta)
        self.win.log(f"Re-cut {os.path.basename(meta['clip'])} → {meta['dur']}s, treatment {meta['treatment']}, "
                     f"verify {meta.get('verify', {}).get('ratio')}")

    def _verify(self):
        c = self.current()
        if not c or c["is_card"]:
            return
        phrase = c["phrase"] or c["text"][:120]
        if not phrase:
            QMessageBox.information(self, "No phrase", "This clip has no stored phrase (range cut).")
            return
        self.win.run_task(f"Verifying {c['name']}", br.verify_clip, self._verify_done, c["name"],
                          phrase, self.win.cmb_device.currentText() if hasattr(self.win, "cmb_device") else "cuda")

    def _verify_done(self, res):
        self.win.refresh_library()
        self.win.log(f"Verify: ratio {res['ratio']} ok={res['ok']} heard: {res['heard'][:120]}")
        self.win.status_msg(f"Verify result: ratio {res['ratio']}  ok={res['ok']}")

    def _rename(self):
        c = self.current()
        if not c:
            return
        new = self.ed_rename.text().strip()
        if not new or new == c["name"]:
            return
        new = br.slug(new, 70)
        if os.path.exists(br.clip_path(new)):
            QMessageBox.warning(self, "Exists", f"{new}.mp4 already exists.")
            return
        os.rename(c["path"], br.clip_path(new))
        old_j = os.path.splitext(c["path"])[0] + ".json"
        new_j = os.path.splitext(br.clip_path(new))[0] + ".json"
        if os.path.exists(old_j):
            j = br.read_json(old_j) or {}
            j["clip"] = br.clip_path(new)
            br.write_json(new_j, j)
            os.remove(old_j)
        self.win.timeline.rename_clip(c["name"], new)
        self.win.refresh_library()
        self.win.log(f"Renamed {c['name']} → {new}")

    def _delete(self):
        c = self.current()
        if not c:
            return
        used = self.win.timeline.count_uses(c["name"])
        msg = f"Delete {c['name']}.mp4 and its metadata?" + (f"\n\nIt is used {used}× in the timeline." if used else "")
        if QMessageBox.question(self, "Delete clip", msg) != QMessageBox.Yes:
            return
        if self.player.player.playbackState() != 0:
            self.player.player.stop()
        try:
            br.delete_clip(c["name"])
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "Could not delete", str(e))
            return
        self.win.refresh_library()
        self.win.log(f"Deleted {c['name']}")
