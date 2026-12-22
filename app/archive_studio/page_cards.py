"""page_cards.py - title cards, quote beats and 'what follows' timeline tiles (PIL → 1080p mp4)."""
from __future__ import annotations

import os
import subprocess

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QGroupBox,
                               QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton,
                               QScrollArea, QVBoxLayout, QWidget)

from . import bridge as br


class CardsPage(QWidget):
    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self._name_touched = False

        self.cmb_style = QComboBox()
        self.cmb_style.addItems(["Title card (kicker / title / rule / sub)",
                                 "Quote beat (rule / quote / GUNNY)",
                                 "What follows tile (rows)"])
        self.cmb_style.currentIndexChanged.connect(self._style_changed)
        self.ed_kicker = QLineEdit()
        self.ed_kicker.setPlaceholderText("e.g.  ACT II  ·  2023-12  ·  or leave empty")
        self.ed_title = QLineEdit()
        self.ed_title.setPlaceholderText("Title or quote text — auto-fits to 1560 px")
        self.ed_title.textEdited.connect(self._suggest)
        self.ed_sub = QLineEdit()
        self.ed_sub.setPlaceholderText("sub line (optional)")
        self.txt_rows = QPlainTextEdit()
        self.txt_rows.setPlaceholderText("One row per line:   Age 12 | first time homeless\n"
                                         "Label is amber and right-aligned against the rail; sentence is white.")
        self.txt_rows.setFixedHeight(150)
        self.sp_sec = QDoubleSpinBox()
        self.sp_sec.setRange(0.5, 60.0)
        self.sp_sec.setDecimals(1)
        self.sp_sec.setValue(4.0)
        self.sp_sec.setSuffix(" s")
        self.ed_name = QLineEdit()
        self.ed_name.setPlaceholderText("clip name, e.g. card_100_I or tl_I")
        self.chk_add = QCheckBox("Add to timeline after rendering")
        self.chk_add.setChecked(True)

        form = QFormLayout()
        form.addRow("Style:", self.cmb_style)
        form.addRow("Kicker:", self.ed_kicker)
        form.addRow("Title:", self.ed_title)
        form.addRow("Sub:", self.ed_sub)
        form.addRow("Rows:", self.txt_rows)
        form.addRow("Duration:", self.sp_sec)
        form.addRow("Name:", self.ed_name)
        form.addRow("", self.chk_add)

        btn_prev = QPushButton("Preview still")
        btn_prev.clicked.connect(self._preview)
        btn_make = QPushButton("Render card clip → build/clips")
        btn_make.setObjectName("primary")
        btn_make.clicked.connect(self._render)
        btn_folder = QPushButton("Open cards folder")
        btn_folder.clicked.connect(lambda: subprocess.Popen(["explorer", br.CARDS_DIR]))
        btns = QHBoxLayout()
        btns.addWidget(btn_prev)
        btns.addWidget(btn_make)
        btns.addWidget(btn_folder)

        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        lv.addWidget(QLabel("Card design — dark gradient, vignette, grain, Bahnschrift + amber rule"))
        lv.addLayout(form)
        lv.addLayout(btns)
        lv.addStretch()

        self.lbl_prev = QLabel("Preview appears here (16:9)")
        self.lbl_prev.setAlignment(Qt.AlignCenter)
        self.lbl_prev.setStyleSheet("background:#050505; color:#666; min-height:300px;")
        self.lbl_prev.setMinimumWidth(480)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.lbl_prev)

        split = QHBoxLayout()
        split.addWidget(left, 2)
        split.addWidget(scroll, 3)

        lay = QVBoxLayout(self)
        lay.addLayout(split, 1)
        self._style_changed(0)

    def _style_changed(self, idx: int):
        is_tile = idx == 2
        self.txt_rows.setEnabled(is_tile)
        self.ed_title.setEnabled(not is_tile)
        self.ed_sub.setEnabled(not is_tile)
        self.ed_kicker.setEnabled(not is_tile)
        if is_tile:
            self.sp_sec.setValue(4.4)
        elif idx == 1:
            self.sp_sec.setValue(4.0)

    def _suggest(self):
        if self._name_touched or not self.ed_name.text().strip():
            t = self.ed_title.text().strip()
            if t:
                self.ed_name.setText("card_" + br.slug(t, 36) if self.cmb_style.currentIndex() == 0
                                     else "beat_" + br.slug(t, 36))

    def _style_key(self) -> str:
        return ["title", "quote", "tile"][self.cmb_style.currentIndex()]

    def _params(self):
        idx = self.cmb_style.currentIndex()
        title = self.ed_title.text().strip()
        sub = self.ed_sub.text().strip()
        kicker = self.ed_kicker.text().strip()
        rows = [r.strip() for r in self.txt_rows.toPlainText().splitlines() if r.strip()] if idx == 2 else None
        return kicker, title, sub, self.sp_sec.value(), rows, self._style_key()

    def _preview(self):
        kicker, title, sub, sec, rows, style = self._params()
        if style == "tile" and not rows:
            QMessageBox.information(self, "No rows", "Add at least one row:  Label | sentence")
            return
        if style != "tile" and not title:
            QMessageBox.information(self, "No title", "Enter the card title / quote text.")
            return
        png = os.path.join(br.CARDS_DIR, "_preview.png")
        try:
            br.render_card_png(png, kicker=kicker, title=title, sub=sub, style=style, seconds=sec, rows=rows)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "Render error", str(e))
            return
        self._show_pixmap(png)

    def _show_pixmap(self, png: str):
        pm = QPixmap(png)
        if pm.isNull():
            return
        w = max(480, self.lbl_prev.width() - 8)
        self.lbl_prev.setPixmap(pm.scaledToWidth(min(w, 1200), Qt.SmoothTransformation))
        self.lbl_prev.adjustSize()

    def _render(self):
        kicker, title, sub, sec, rows, style = self._params()
        if style == "tile" and not rows:
            QMessageBox.information(self, "No rows", "Add at least one row:  Label | sentence")
            return
        if style != "tile" and not title:
            QMessageBox.information(self, "No title", "Enter the card title / quote text.")
            return
        name = br.slug(self.ed_name.text().strip(), 60) or ("card_" + br.slug(title or "card", 36))
        self.ed_name.setText(name)
        if os.path.exists(br.clip_path(name)):
            if QMessageBox.question(self, "Overwrite?", f"{name}.mp4 exists. Overwrite?") != QMessageBox.Yes:
                return
        self.win.run_task(f"Rendering card {name}", br.make_card, self._rendered, title, name, sub,
                          sec, kicker, style, rows)

    def _rendered(self, meta):
        name = os.path.basename(meta["clip"])[:-4]
        self.win.refresh_library()
        self.win.log(f"Card ready: {meta['clip']} ({meta['dur']}s)")
        if meta.get("png") and os.path.exists(meta["png"]):
            self._show_pixmap(meta["png"])
        if self.chk_add.isChecked():
            self.win.timeline.add_clip_by_name(name)
        self.win.status_msg(f"✓ card {name} rendered ({meta['dur']}s)")
