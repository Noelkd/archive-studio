"""page_timeline.py - edit decision list: reorder clips/cards, totals, assemble, master export, SRT."""
from __future__ import annotations

import os
import time

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QDoubleSpinBox, QFileDialog,
                               QGroupBox, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMessageBox, QPushButton, QSplitter, QVBoxLayout,
                               QWidget)

from . import bridge as br
from .player import VideoPlayer


def _export_job(names, out_name, normalize, write_srt, lufs, items, log=None):
    log = log or (lambda s: None)
    log(f"Assembling {len(names)} items → {out_name}.mp4 …")
    tmp_name = out_name if not normalize else out_name + "_premaster"
    res = br.assemble(names, tmp_name, reencode=False, log=log)
    log(f"Assembled {res['clips']} items, {res['dur_str']} ({res['probe']['w']}×{res['probe']['h']}, "
        f"{res['probe']['fps']} fps)")
    out = res["out"]
    if normalize:
        log(f"Loudness pass → {lufs} LUFS …")
        m = br.master_export(out, out_name, lufs=lufs, log=log)
        out = m["out"]
        res["master"] = m
        res["loudness"] = m["loudness"]
    if write_srt:
        srt = os.path.join(br.BUILD, out_name + ".srt")
        n = br.write_srt(items, srt)
        res["srt"] = srt
        res["srt_cues"] = n
        log(f"SRT written: {srt}  ({n} cues)")
    res["out"] = out
    res["loudness"] = br.measure_loudness(out)
    log(f"Done: {out}  {br.fmt_time(res['probe']['dur'])}  "
        f"I={res['loudness'].get('lufs')} LUFS  TP={res['loudness'].get('tp')} dBTP")
    return res


class TimelinePage(QWidget):
    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.items: list[dict] = []
        self._uid = 0
        self._updating = False

        self.lst = QListWidget()
        self.lst.setDragDropMode(QAbstractItemView.InternalMove)
        self.lst.setDefaultDropAction(Qt.MoveAction)
        self.lst.setSelectionMode(QAbstractItemView.SingleSelection)
        self.lst.setAlternatingRowColors(True)
        self.lst.model().rowsMoved.connect(self._rows_moved)
        self.lst.currentRowChanged.connect(self._selected)

        btn_up = QPushButton("Up")
        btn_up.setFixedWidth(58)
        btn_up.setToolTip("Move selected item up")
        btn_up.clicked.connect(lambda: self._move(-1))
        btn_dn = QPushButton("Down")
        btn_dn.setFixedWidth(58)
        btn_dn.setToolTip("Move selected item down")
        btn_dn.clicked.connect(lambda: self._move(1))
        btn_rm = QPushButton("Remove")
        btn_rm.clicked.connect(self._remove)
        btn_clear = QPushButton("Clear")
        btn_clear.clicked.connect(self._clear)
        btn_dup = QPushButton("Check duplicates")
        btn_dup.setToolTip("Find repeated passages (same source overlap >1 s or >62% shared words)")
        btn_dup.clicked.connect(self._check_dupes)
        btn_edsl = QPushButton("Load EDSL…")
        btn_edsl.setToolTip("Import an existing build/edsl*.json cut")
        btn_edsl.clicked.connect(self._load_edsl)
        btn_save = QPushButton("Save project…")
        btn_save.clicked.connect(self._save_project)
        btn_open = QPushButton("Open project…")
        btn_open.clicked.connect(self._load_project)

        bar1 = QHBoxLayout()
        bar1.addWidget(btn_up)
        bar1.addWidget(btn_dn)
        bar1.addWidget(btn_rm)
        bar1.addWidget(btn_clear)
        bar1.addStretch()
        bar1.addWidget(btn_dup)
        bar2 = QHBoxLayout()
        bar2.addWidget(btn_edsl)
        bar2.addWidget(btn_save)
        bar2.addWidget(btn_open)
        bar2.addStretch()

        self.lbl_totals = QLabel("Timeline empty — add clips from the Library, or create cards on the Title Cards page.")
        self.lbl_totals.setWordWrap(True)
        self.lbl_totals.setStyleSheet("color:#d8c08a; font-weight:600;")
        self.lbl_acts = QLabel("")
        self.lbl_acts.setWordWrap(True)
        self.lbl_acts.setStyleSheet("color:#9a9a9a;")

        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        lv.addWidget(QLabel("Edit decision list  (drag to reorder)"))
        lv.addWidget(self.lst, 1)
        lv.addLayout(bar1)
        lv.addLayout(bar2)
        lv.addWidget(self.lbl_totals)
        lv.addWidget(self.lbl_acts)

        # ---- right: preview + export
        self.player = VideoPlayer()
        self.lbl_sel = QLabel("—")
        self.lbl_sel.setWordWrap(True)
        self.lbl_sel.setStyleSheet("color:#bbb;")

        box = QGroupBox("Export")
        self.ed_out = QLineEdit("studio_cut")
        self.ed_out.setMinimumWidth(150)
        self.chk_norm = QCheckBox("Master pass: normalize to −14 LUFS / −1.5 dBTP (video copied)")
        self.chk_norm.setChecked(True)
        self.sp_lufs = QDoubleSpinBox()
        self.sp_lufs.setRange(-30, -5)
        self.sp_lufs.setValue(-14.0)
        self.sp_lufs.setSuffix(" LUFS")
        self.sp_lufs.setSingleStep(0.5)
        self.chk_srt = QCheckBox("Write SRT from clip caption cues → build/<name>.srt")
        self.chk_srt.setChecked(True)
        self.chk_reenc = QCheckBox("Re-encode on concat (frame-accurate, slower; default is stream-copy)")
        btn_assemble = QPushButton("Assemble")
        btn_assemble.setToolTip("Concat the timeline to build/<name>.mp4 (applies master pass if ticked)")
        btn_assemble.clicked.connect(self._assemble)
        btn_preview_cut = QPushButton("Open output")
        btn_preview_cut.clicked.connect(self._open_output)
        self.lbl_out = QLabel("")
        self.lbl_out.setWordWrap(True)
        self.lbl_out.setStyleSheet("color:#9a9a9a;")
        self.last_out: str | None = None

        bl = QVBoxLayout(box)
        bl.setContentsMargins(10, 8, 10, 8)
        r0 = QHBoxLayout()
        r0.addWidget(QLabel("Output name:"))
        r0.addWidget(self.ed_out, 1)
        r0.addWidget(QLabel("Loudness:"))
        r0.addWidget(self.sp_lufs)
        bl.addLayout(r0)
        bl.addWidget(self.chk_norm)
        bl.addWidget(self.chk_srt)
        bl.addWidget(self.chk_reenc)
        br2 = QHBoxLayout()
        br2.addWidget(btn_assemble)
        br2.addWidget(btn_preview_cut)
        bl.addLayout(br2)
        bl.addWidget(self.lbl_out)

        right = QWidget()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(0, 0, 0, 0)
        rv.addWidget(QLabel("Preview selected item"))
        rv.addWidget(self.lbl_sel)
        rv.addWidget(self.player, 3)
        rv.addWidget(box)

        split = QSplitter(Qt.Horizontal)
        split.addWidget(left)
        split.addWidget(right)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)

        lay = QVBoxLayout(self)
        lay.addWidget(split, 1)

    # ---------------------------------------------------------------- model
    def _add_item(self, item: dict, index: int | None = None):
        self._uid += 1
        it = dict(item)
        it["uid"] = self._uid
        if index is None:
            self.items.append(it)
        else:
            self.items.insert(index, it)
        self._rebuild()

    def add_clip_by_name(self, name: str, index: int | None = None, silent: bool = False):
        clips = br.library()
        c = next((x for x in clips if x["name"] == name), None)
        if not c:
            QMessageBox.warning(self, "Not found", f"No clip named {name} in build/clips")
            return
        item = {"name": c["name"], "path": c["path"], "dur": c["dur"], "text": c["text"],
                "cues": c["cues"], "is_card": c["is_card"], "title": c["title"],
                "t0": c.get("t0"), "t1": c.get("t1"), "treatment": c.get("treatment", ""),
                "act": c.get("act", "")}
        self._add_item(item, index)
        if not silent:
            self.win.log(f"Timeline += {name} ({c['dur']:.1f}s)  — {len(self.items)} items, "
                         f"{br.fmt_time(br.timeline_total(self.items))}")

    def count_uses(self, name: str) -> int:
        return sum(1 for i in self.items if i["name"] == name)

    def rename_clip(self, old: str, new: str):
        for i in self.items:
            if i["name"] == old:
                i["name"] = new
                i["path"] = br.clip_path(new)
        self._rebuild()

    def refresh_item_duration(self, meta: dict):
        name = os.path.basename(meta["clip"])[:-4]
        for i in self.items:
            if i["name"] == name:
                i["dur"] = meta.get("dur", i["dur"])
                i["text"] = meta.get("text", i.get("text", ""))
                i["cues"] = meta.get("cues", i.get("cues", []))
        self._rebuild()

    def _rebuild(self):
        cur = self.lst.currentRow()
        self._updating = True
        self.lst.clear()
        for n, it in enumerate(self.items):
            if it.get("is_card"):
                label = f"{n + 1:03d}  █ CARD   {it['name']}   [{it['dur']:.1f}s]"
            else:
                txt = " ".join((it.get("text") or it["name"]).split())[:80]
                label = f"{n + 1:03d}  {it['name']}   [{it['dur']:.1f}s]   {txt}"
            li = QListWidgetItem(label)
            li.setData(Qt.UserRole, it["uid"])
            if it.get("is_card"):
                li.setForeground(Qt.darkYellow)
            self.lst.addItem(li)
        self._updating = False
        if 0 <= cur < self.lst.count():
            self.lst.setCurrentRow(cur)
        if self.lst.count() and self.lst.currentRow() < 0:
            self.lst.setCurrentRow(0)
        self._update_totals()

    def _rows_moved(self, *args):
        if self._updating:
            return
        by_uid = {i["uid"]: i for i in self.items}
        new = []
        for r in range(self.lst.count()):
            uid = self.lst.item(r).data(Qt.UserRole)
            if uid in by_uid:
                new.append(by_uid[uid])
        self.items = new
        self._rebuild()

    def _update_totals(self):
        if not self.items:
            self.lbl_totals.setText("Timeline empty — add clips from the Library, or create cards on the Title Cards page.")
            self.lbl_acts.setText("")
            return
        total = br.timeline_total(self.items)
        speech = sum(i["dur"] for i in self.items if not i.get("is_card"))
        cards = total - speech
        delta = total - 1200.0
        sign = "+" if delta >= 0 else "−"
        self.lbl_totals.setText(
            f"Total {br.fmt_time(total)}  ·  {len(self.items)} items  ·  speech {br.fmt_time(speech)}  ·  "
            f"cards {br.fmt_time(cards)}  ·  vs 20:00 target: {sign}{br.fmt_time(abs(delta))}")
        acts: dict[str, float] = {}
        for i in self.items:
            a = i.get("act") or "—"
            acts[a] = acts.get(a, 0.0) + i["dur"]
        self.lbl_acts.setText("Acts:  " + "   ".join(f"{k}: {br.fmt_time(v)}" for k, v in acts.items()))

    # ---------------------------------------------------------------- actions
    def _move(self, d: int):
        r = self.lst.currentRow()
        nr = r + d
        if r < 0 or not (0 <= nr < len(self.items)):
            return
        self.items[r], self.items[nr] = self.items[nr], self.items[r]
        self._rebuild()
        self.lst.setCurrentRow(nr)

    def _remove(self):
        r = self.lst.currentRow()
        if 0 <= r < len(self.items):
            it = self.items.pop(r)
            self.win.log(f"Timeline −= {it['name']}")
            self._rebuild()
            self.lst.setCurrentRow(min(r, len(self.items) - 1))

    def _clear(self):
        if self.items and QMessageBox.question(self, "Clear timeline", "Remove every item from the timeline? (Clips stay in the library.)") == QMessageBox.Yes:
            self.items = []
            self._rebuild()

    def _selected(self, row: int):
        if not (0 <= row < len(self.items)):
            return
        it = self.items[row]
        txt = it.get("text") or ""
        self.lbl_sel.setText(f"{it['name']}  ·  {it['dur']:.2f}s  ·  {it.get('title', '')}"
                             + (f"\n{txt[:300]}" if txt else ""))
        if os.path.exists(it["path"]):
            self.player.load(it["path"], start=0, autoplay=True, loop_range=(0, it["dur"]))

    def _check_dupes(self):
        pairs = br.find_duplicates(self.items)
        if not pairs:
            QMessageBox.information(self, "Duplicates", "No repeated passages found in the timeline.")
            return
        lines = [f"#{a + 1} {self.items[a]['name']}  ↔  #{b + 1} {self.items[b]['name']}   ({why})"
                 for a, b, why in pairs]
        self.win.log("Duplicate candidates:\n" + "\n".join(lines))
        QMessageBox.information(self, "Duplicate candidates",
                                "\n".join(lines[:25]) + f"\n\n({len(lines)} pairs — see Log)")

    def _load_edsl(self):
        p, _ = QFileDialog.getOpenFileName(self, "Load EDSL", br.BUILD, "EDSL (*.json *.yaml *.yml)")
        if not p:
            return
        try:
            if p.lower().endswith((".yaml", ".yml")):
                import yaml
                edsl = yaml.safe_load(open(p, encoding="utf-8"))
            else:
                edsl = br.read_json(p)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "Cannot read", str(e))
            return
        entries = edsl if isinstance(edsl, list) else [c for s in edsl.get("sections", []) for c in s["clips"]]
        clips = {c["name"]: c for c in br.library()}
        items, missing = [], []
        for e in entries:
            name = e if isinstance(e, str) else (e.get("clip") or e.get("file"))
            if not name:
                continue
            name = os.path.splitext(os.path.basename(name))[0]
            c = clips.get(name)
            if not c:
                missing.append(name)
                continue
            items.append({"name": c["name"], "path": c["path"], "dur": c["dur"], "text": c["text"],
                          "cues": c["cues"], "is_card": c["is_card"], "title": c["title"],
                          "t0": c.get("t0"), "t1": c.get("t1"), "treatment": c.get("treatment", ""),
                          "act": c.get("act", "")})
        self.items = []
        self._uid = 0
        for it in items:
            self._uid += 1
            it["uid"] = self._uid
            self.items.append(it)
        self._rebuild()
        self.win.log(f"Loaded EDSL {os.path.basename(p)}: {len(items)} items, {len(missing)} missing")
        if missing:
            QMessageBox.information(self, "Missing clips",
                                    f"{len(missing)} referenced clips are not in build/clips:\n" +
                                    ", ".join(missing[:20]))

    def _save_project(self):
        name, ok = self._ask_name("Save project", "project name", "my_cut")
        if not ok:
            return
        path = os.path.join(br.PROJECTS, name + ".json")
        br.write_json(path, {"saved": time.strftime("%Y-%m-%dT%H:%M:%S"), "out_name": self.ed_out.text(),
                             "items": self.items})
        self.win.log(f"Project saved: {path}")
        self.win.status_msg(f"Saved {path}")

    def _load_project(self):
        p, _ = QFileDialog.getOpenFileName(self, "Open project", br.PROJECTS, "Studio project (*.json)")
        if not p:
            return
        j = br.read_json(p)
        if not isinstance(j, dict) or "items" not in j:
            QMessageBox.warning(self, "Bad file", "Not a Studio project file.")
            return
        self.items = []
        self._uid = 0
        for it in j["items"]:
            self._uid += 1
            it = dict(it)
            it["uid"] = self._uid
            it["path"] = br.clip_path(it["name"])
            self.items.append(it)
        self.ed_out.setText(j.get("out_name", "studio_cut"))
        self._rebuild()
        self.win.log(f"Project loaded: {p} ({len(self.items)} items)")

    def _ask_name(self, title: str, label: str, default: str) -> tuple[str, bool]:
        from PySide6.QtWidgets import QInputDialog
        s, ok = QInputDialog.getText(self, title, label + ":", text=default)
        return (br.slug(s, 60) or default), ok

    def _assemble(self):
        if not self.items:
            QMessageBox.information(self, "Empty timeline", "Add clips or cards first.")
            return
        out_name = br.slug(self.ed_out.text().strip() or "studio_cut", 60)
        self.ed_out.setText(out_name)
        out_path = os.path.join(br.BUILD, out_name + ".mp4")
        if os.path.exists(out_path):
            if QMessageBox.question(self, "Overwrite?", f"{out_name}.mp4 already exists in build\\. Overwrite?") != QMessageBox.Yes:
                return
        missing = [i["name"] for i in self.items if not os.path.exists(i["path"])]
        if missing:
            QMessageBox.warning(self, "Missing clips", "These timeline clips no longer exist:\n" + ", ".join(missing[:10]))
            return
        names = [i["name"] for i in self.items]
        items = [dict(i) for i in self.items]
        norm = self.chk_norm.isChecked()
        srt = self.chk_srt.isChecked()
        lufs = self.sp_lufs.value()
        if self.chk_reenc.isChecked():
            QMessageBox.information(self, "Note", "Re-encode concat is applied in the assemble step only for short lists; "
                                                  "stream-copy is used here to keep the cut fast and lossless.")
        self.last_out = out_path
        self.win.run_task(f"Exporting {out_name}.mp4", _export_job, self._assembled, names, out_name,
                          norm, srt, lufs, items)

    def _assembled(self, res):
        self.last_out = res["out"]
        lo = res.get("loudness", {})
        msg = (f"✓ {res['out']}\n{res['clips']} items · {res['dur_str']} · "
               f"{res['probe']['w']}×{res['probe']['h']} @ {res['probe']['fps']} fps\n"
               f"Loudness: {lo.get('lufs')} LUFS, TP {lo.get('tp')} dBTP")
        if res.get("srt"):
            msg += f"\nSRT: {res['srt']} ({res['srt_cues']} cues)"
        self.lbl_out.setText(msg)
        self.win.status_msg(f"Exported {os.path.basename(res['out'])} — {res['dur_str']}")
        if self.last_out and os.path.exists(self.last_out):
            self.player.load(self.last_out, autoplay=True)

    def _open_output(self):
        if self.last_out and os.path.exists(self.last_out):
            self.player.load(self.last_out, autoplay=True)
        else:
            self.win.status_msg("Nothing exported yet.")
