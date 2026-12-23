"""settings_dialog.py - the Settings menu: every user preference in one tabbed dialog.

Tabs: Transcription · Import & Download · Editing defaults · Title Cards · Timeline & Export ·
Behaviour & Paths. Pages keep only their action buttons/fields and read these values.
"""
from __future__ import annotations

import os

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QDoubleSpinBox, QFileDialog, QFormLayout, QFrame, QHBoxLayout,
                               QHeaderView, QLabel, QLineEdit, QMessageBox, QPushButton,
                               QScrollArea, QSpinBox, QTabWidget, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from . import bridge as br

MODEL_HINTS = {
    "medium": "balanced accuracy and speed (default)",
    "small.en": "fast, English only",
    "large-v3": "best accuracy, slowest, needs the most GPU memory",
    "large-v2": "previous large model",
    "base.en": "fast, English only, lower accuracy",
    "tiny.en": "smallest and fastest, English only, least accurate",
}
LANG_LABEL = {"": "Auto-detect", "en": "English"}
QUALITY_LABELS = {"1080": "Best up to 1080p (mp4)", "720": "Best up to 720p (mp4)",
                  "480": "Best up to 480p (mp4)", "best": "Best available (any size)"}


def _hint(text: str) -> QLabel:
    lbl = QLabel(text)
    lbl.setWordWrap(True)
    lbl.setStyleSheet("color:#888; font-size:8.5pt;")
    return lbl


class SettingsDialog(QDialog):
    """Tabbed settings dialog; OK saves every tab to config.json."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.setMinimumSize(920, 720)
        self.st = br.settings()
        self.diar_ok, self.diar_msg = br.diarization_status()

        lay = QVBoxLayout(self)
        self.tabs = QTabWidget()
        lay.addWidget(self.tabs, 1)
        self.tabs.addTab(self._wrap(self._tab_transcription()), "Transcription")
        self.tabs.addTab(self._tab_download(), "Import && Download")
        self.tabs.addTab(self._tab_editing(), "Editing defaults")
        self.tabs.addTab(self._tab_cards(), "Title Cards")
        self.tabs.addTab(self._tab_timeline(), "Timeline && Export")
        self.tabs.addTab(self._tab_behaviour(), "Behaviour && Paths")

        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._save)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    # ================================================================ tabs
    @staticmethod
    def _wrap(widget: QWidget) -> QScrollArea:
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setFrameShape(QFrame.NoFrame)
        sc.setWidget(widget)
        return sc

    def _tab_transcription(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        form = QFormLayout()
        st = self.st

        self.cmb_model = QComboBox()
        for m_ in br.TR_MODELS:
            self.cmb_model.addItem(m_, m_)
            self.cmb_model.setItemData(self.cmb_model.count() - 1, MODEL_HINTS.get(m_, ""), Qt.ToolTipRole)
        self.cmb_model.setCurrentIndex(max(0, br.TR_MODELS.index(st["whisper_model"])))
        form.addRow("Whisper model:", self.cmb_model)
        self.lbl_model_hint = _hint(MODEL_HINTS.get(st["whisper_model"], ""))
        form.addRow("", self.lbl_model_hint)
        self.cmb_model.currentTextChanged.connect(
            lambda m_: self.lbl_model_hint.setText(MODEL_HINTS.get(m_, "")))
        self.lbl_model_local = QLabel("")
        self.lbl_model_local.setWordWrap(True)
        self.lbl_model_local.setStyleSheet("font-size:8.5pt;")
        form.addRow("", self.lbl_model_local)
        self._cache_map: dict = {}
        self.cmb_model.currentTextChanged.connect(self._update_model_local)

        self.cmb_device = QComboBox()
        self.cmb_device.addItems(br.TR_DEVICES)
        self.cmb_device.setCurrentText(st["whisper_device"])
        self.cmb_device.setToolTip("auto = CUDA when available, else CPU; cuda = NVIDIA GPU (fast); "
                                   "cpu = works everywhere, slower")
        form.addRow("Device:", self.cmb_device)
        ci = br.cuda_info()
        self.lbl_dev = QLabel(("[ok] CUDA available — " + ci["name"]) if ci["available"]
                              else "[i] No CUDA device — transcription runs on the CPU (" + str(ci["error"]) + ")")
        self.lbl_dev.setStyleSheet("color:#7c7;" if ci["available"] else "color:#c90;")
        self.lbl_dev.setWordWrap(True)
        form.addRow("", self.lbl_dev)

        self.cmb_lang = QComboBox()
        for code in br.WHISPER_LANGS:
            self.cmb_lang.addItem(LANG_LABEL.get(code, code), code)
        self.cmb_lang.setCurrentIndex(max(0, br.WHISPER_LANGS.index(st["whisper_lang"])))
        self.cmb_lang.setToolTip("Spoken language of your videos. Auto-detect works but is slower per file.")
        form.addRow("Language:", self.cmb_lang)

        self.ed_prompt = QLineEdit(st["whisper_prompt"])
        self.ed_prompt.setPlaceholderText("optional: names / jargon to help Whisper (initial prompt)")
        form.addRow("Prompt:", self.ed_prompt)

        self.cmb_mode = QComboBox()
        for label, _key in br.TR_MODES:
            self.cmb_mode.addItem(label)
        self.cmb_mode.setCurrentIndex(1 if st["transcribe_mode"] == "speakers" else 0)
        self.cmb_mode.setEnabled(self.diar_ok)
        self.cmb_mode.setToolTip(
            ("Speaker labels use pyannote (" + self.diar_msg + ") — applied on top of the Whisper words")
            if self.diar_ok else "Speaker labels need pyannote.audio + torch in the venv: " + self.diar_msg)
        form.addRow("Transcripts:", self.cmb_mode)

        self.cmb_diar_dev = QComboBox()
        self.cmb_diar_dev.addItems(br.DIAR_DEVICES)
        self.cmb_diar_dev.setCurrentText(st["diar_device"])
        self.cmb_diar_dev.setToolTip("auto = GPU when available. Speaker labels are slower than Whisper.")
        form.addRow("Speaker-labels device:", self.cmb_diar_dev)

        self.chk_keep_spk = QCheckBox("Keep speaker labels when re-transcribing text-only "
                                      "(re-aligns the saved speaker turns to the new words — no diarization run)")
        self.chk_keep_spk.setChecked(st["keep_speakers"])
        form.addRow("", self.chk_keep_spk)
        v.addLayout(form)

        # ---- VAD (voice activity detection)
        v.addWidget(QLabel("<b>VAD — voice activity detection</b>"))
        self.chk_vad = QCheckBox("Skip silence with a VAD filter (fewer hallucinated lines, faster on long "
                                 "recordings; may clip very quiet speech)")
        self.chk_vad.setChecked(st["vad_filter"])
        v.addWidget(self.chk_vad)
        vf = QFormLayout()
        self.sp_vad_thr = QDoubleSpinBox()
        self.sp_vad_thr.setRange(0.05, 0.95)
        self.sp_vad_thr.setSingleStep(0.05)
        self.sp_vad_thr.setDecimals(2)
        self.sp_vad_thr.setValue(st["vad_threshold"])
        self.sp_vad_thr.setToolTip("Speech probability threshold per audio frame; lower = more sensitive "
                                   "(more quiet speech kept). Default 0.50")
        vf.addRow("Speech threshold:", self.sp_vad_thr)
        self.sp_vad_sil = QSpinBox()
        self.sp_vad_sil.setRange(0, 15000)
        self.sp_vad_sil.setSingleStep(100)
        self.sp_vad_sil.setSuffix(" ms")
        self.sp_vad_sil.setValue(st["vad_min_silence_ms"])
        self.sp_vad_sil.setToolTip("Silences longer than this are cut before Whisper sees them. Default 2000 ms")
        vf.addRow("Min silence to cut:", self.sp_vad_sil)
        self.sp_vad_pad = QSpinBox()
        self.sp_vad_pad.setRange(0, 2000)
        self.sp_vad_pad.setSingleStep(50)
        self.sp_vad_pad.setSuffix(" ms")
        self.sp_vad_pad.setValue(st["vad_speech_pad_ms"])
        self.sp_vad_pad.setToolTip("Audio kept before/after each speech region so word starts aren't clipped. "
                                   "Default 400 ms")
        vf.addRow("Speech padding:", self.sp_vad_pad)
        self.sp_vad_min = QSpinBox()
        self.sp_vad_min.setRange(0, 5000)
        self.sp_vad_min.setSingleStep(50)
        self.sp_vad_min.setSuffix(" ms")
        self.sp_vad_min.setValue(st["vad_min_speech_ms"])
        self.sp_vad_min.setToolTip("Sounds shorter than this are ignored as noise. Default 250 ms")
        vf.addRow("Min speech burst:", self.sp_vad_min)
        self.sp_vad_max = QDoubleSpinBox()
        self.sp_vad_max.setRange(0.0, 300.0)
        self.sp_vad_max.setDecimals(1)
        self.sp_vad_max.setSingleStep(1.0)
        self.sp_vad_max.setSuffix(" s (0 = no limit)")
        self.sp_vad_max.setValue(st["vad_max_speech_s"])
        self.sp_vad_max.setToolTip("Longest single speech region before the VAD splits it. 0 = no limit")
        vf.addRow("Max speech segment:", self.sp_vad_max)
        v.addLayout(vf)
        self._vad_widgets = (self.sp_vad_thr, self.sp_vad_sil, self.sp_vad_pad, self.sp_vad_min, self.sp_vad_max)
        self.chk_vad.toggled.connect(self._vad_toggle)
        self._vad_toggle(self.chk_vad.isChecked())
        v.addWidget(_hint("VAD runs on the audio before Whisper: silence is skipped, word timestamps stay "
                          "correct. Changing any VAD setting changes the word cache key, and existing "
                          "transcripts made with other VAD settings are flagged “made with other settings”."))

        if not self.diar_ok:
            note = QLabel("Speaker labels are unavailable here (" + self.diar_msg + "). Install the "
                          "diarization requirements to enable them.")
            note.setWordWrap(True)
            note.setStyleSheet("color:#c90;")
            v.addWidget(note)

        # ---- Hugging Face (needed for speaker labels)
        self.lbl_hf = QLabel("")
        self.lbl_hf.setWordWrap(True)
        self.lbl_hf.setStyleSheet("color:#999;")
        btn_hf = QPushButton("Check Hugging Face sign-in")
        btn_hf.clicked.connect(self._check_hf)
        hf_row = QHBoxLayout()
        hf_row.addWidget(self.lbl_hf, 1)
        hf_row.addWidget(btn_hf)
        v.addLayout(hf_row)

        # ---- Corrections & vocabulary
        v.addWidget(QLabel("<b>Corrections &amp; vocabulary</b>"))
        v.addWidget(_hint("Find → replace applied to every transcript this app writes (timings stay intact; "
                          "works on cached words too). Replacements are also fed to Whisper as vocabulary hints."))
        self.tbl_corr = QTableWidget(0, 2)
        self.tbl_corr.setHorizontalHeaderLabels(["Heard as (ASR)", "Replace with"])
        self.tbl_corr.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.tbl_corr.verticalHeader().setVisible(False)
        self.tbl_corr.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl_corr.setMinimumHeight(96)
        self.tbl_corr.setMaximumHeight(140)
        for a, b in st["corrections"]:
            self._add_corr_row(a, b)
        cb = QHBoxLayout()
        btn_add_c = QPushButton("Add row")
        btn_add_c.clicked.connect(lambda: (self._add_corr_row("", ""),
                                           self.tbl_corr.editItem(self.tbl_corr.item(self.tbl_corr.rowCount() - 1, 0))))
        btn_rm_c = QPushButton("Remove selected")
        btn_rm_c.clicked.connect(self._rm_corr_row)
        cb.addWidget(btn_add_c)
        cb.addWidget(btn_rm_c)
        cb.addStretch()
        v.addWidget(self.tbl_corr)
        v.addLayout(cb)

        # ---- Whisper models on this PC (cache status, download, space)
        v.addWidget(QLabel("<b>Whisper models on this PC</b>"))
        self.tbl_models = QTableWidget(0, 3)
        self.tbl_models.setHorizontalHeaderLabels(["Model", "Status", "Size"])
        self.tbl_models.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.tbl_models.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.tbl_models.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.tbl_models.verticalHeader().setVisible(False)
        self.tbl_models.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl_models.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl_models.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tbl_models.setMinimumHeight(130)
        self.tbl_models.setMaximumHeight(170)
        self.lbl_space = QLabel("")
        self.lbl_space.setStyleSheet("color:#9a9a9a;")
        self.lbl_space.setWordWrap(True)
        btn_dl = QPushButton("Download / refresh selected model")
        btn_dl.setToolTip("Fetch the highlighted model into the local cache now (needs internet)")
        btn_dl.clicked.connect(self._download_selected_model)
        rowm = QHBoxLayout()
        rowm.addWidget(self.lbl_space, 1)
        rowm.addWidget(btn_dl)
        self.lbl_dl = QLabel("")
        self.lbl_dl.setStyleSheet("color:#9a9a9a;")
        self.lbl_dl.setWordWrap(True)
        v.addWidget(self.tbl_models)
        v.addLayout(rowm)
        v.addWidget(self.lbl_dl)
        self._dl_worker = None
        self._refresh_models()

        v.addWidget(_hint("Speaker labels need a one-time Hugging Face token: accept the terms on "
                          "pyannote/speaker-diarization-community-1, pyannote/segmentation-3.0 and "
                          "pyannote/embedding, create a read token, then run "
                          "venv\\Scripts\\hf.exe auth login (Windows) or venv/bin/hf auth login (Linux)."))
        v.addWidget(_hint("Changed the model, language, prompt, corrections or speaker-label mode after a "
                          "transcript was made? Videos & Transcripts marks such transcripts with “made with "
                          "other settings” — press “Re-transcribe selected” (or Transcribe selected on an "
                          "already-transcribed video, or “Transcribe with…” for a one-off run)."))
        v.addStretch()
        self._check_hf(silent=True)
        return w

    def _vad_toggle(self, on: bool):
        for w in getattr(self, "_vad_widgets", ()):
            w.setEnabled(bool(on))

    # ---- corrections table helpers
    def _add_corr_row(self, a: str = "", b: str = ""):
        r = self.tbl_corr.rowCount()
        self.tbl_corr.insertRow(r)
        self.tbl_corr.setItem(r, 0, QTableWidgetItem(a))
        self.tbl_corr.setItem(r, 1, QTableWidgetItem(b))

    def _rm_corr_row(self):
        rows = sorted({i.row() for i in self.tbl_corr.selectedIndexes()}, reverse=True)
        for r in rows:
            self.tbl_corr.removeRow(r)

    def _corrections_value(self) -> list[list[str]]:
        out = []
        for r in range(self.tbl_corr.rowCount()):
            it0, it1 = self.tbl_corr.item(r, 0), self.tbl_corr.item(r, 1)
            a = (it0.text().strip() if it0 else "")
            b = (it1.text().strip() if it1 else "")
            if a:
                out.append([a, b])
        return out

    # ---- model cache helpers
    def _refresh_models(self):
        inf = br.model_cache_info()
        self.tbl_models.setRowCount(len(inf["models"]))
        for r, m in enumerate(inf["models"]):
            self.tbl_models.setItem(r, 0, QTableWidgetItem(m["name"]))
            if m["downloaded"]:
                status = f"[ok] downloaded — {m['bytes'] / 1e6:,.0f} MB on disk"
                size = f"{m['bytes'] / 1e6:,.0f} MB"
            else:
                status = f"not downloaded — about {m['approx_mb']:,} MB to fetch"
                size = f"~{m['approx_mb']:,} MB"
            self.tbl_models.setItem(r, 1, QTableWidgetItem(status))
            self.tbl_models.setItem(r, 2, QTableWidgetItem(size))
        used_gb = inf["used_bytes"] / 1e9
        free = inf["disk_free"]
        drive = os.path.splitdrive(inf["cache_dir"])[0] or ""
        txt = f"Space: Whisper models use {used_gb:,.2f} GB"
        if free is not None:
            txt += f" · {free / 1e9:,.1f} GB free on {drive or 'disk'}"
            if inf.get("disk_total"):
                txt += f" of {inf['disk_total'] / 1e9:,.1f} GB"
        txt += f" · cache folder: {inf['cache_dir']}"
        self.lbl_space.setText(txt)
        self._cache_map = {m["name"]: m for m in inf["models"]}
        if hasattr(self, "lbl_model_local"):
            self._update_model_local(self.cmb_model.currentText())
        sel = self.tbl_models.currentRow()
        if sel < 0 and inf["models"]:
            self.tbl_models.selectRow(0)

    def _update_model_local(self, name: str):
        """Say whether the selected Whisper model is on this PC (and what happens if it isn't)."""
        m = getattr(self, "_cache_map", {}).get(name)
        if not m:
            self.lbl_model_local.setText("")
            return
        if m["downloaded"]:
            self.lbl_model_local.setText(f"[ok] {name} is on this PC ({m['bytes'] / 1e6:,.0f} MB)")
            self.lbl_model_local.setStyleSheet("font-size:8.5pt; color:#7c7;")
        else:
            self.lbl_model_local.setText(
                f"[!] {name} is not downloaded yet — it is fetched automatically on first use "
                f"(about {m['approx_mb']:,} MB, needs internet), or press “Download / refresh selected "
                f"model” below to get it now.")
            self.lbl_model_local.setStyleSheet("font-size:8.5pt; color:#c90;")

    def _download_selected_model(self):
        if self._dl_worker is not None and self._dl_worker.isRunning():
            return
        r = self.tbl_models.currentRow()
        models = br.model_cache_info()["models"]
        if not (0 <= r < len(models)):
            QMessageBox.information(self, "Model", "Select a model row first.")
            return
        name = models[r]["name"]
        from .workers import Worker
        self.lbl_dl.setText(f"Downloading Whisper model {name} …")
        w = Worker(br.download_model, name)
        w.log.connect(lambda s_: self.lbl_dl.setText(str(s_)[:220]))
        w.done.connect(lambda res_: (self._refresh_models(),
                                     self.lbl_dl.setText(f"Model {res_.get('name', name)} ready.")))
        w.failed.connect(lambda e: self.lbl_dl.setText(f"Download failed: {str(e).splitlines()[0]}"))
        self._dl_worker = w
        w.start()

    def _check_hf(self, silent: bool = False):
        try:
            from huggingface_hub import HfApi
            who = HfApi().whoami().get("name") or ""
            self.lbl_hf.setText(f"[ok] Hugging Face token stored — account: {who}" if who
                                else "[warn] Hugging Face token stored, but no account name returned")
            self.lbl_hf.setStyleSheet("color:#7c7;" if who else "color:#c90;")
        except Exception as e:  # noqa: BLE001
            self.lbl_hf.setText("Not signed in to Hugging Face — speaker labels stay disabled until you "
                                "run the hf auth login step. (" + type(e).__name__ + ")")
            self.lbl_hf.setStyleSheet("color:#c90;")

    def _tab_download(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        form = QFormLayout()
        st = self.st

        self.cmb_quality = QComboBox()
        for q in br.DL_QUALITIES:
            self.cmb_quality.addItem(QUALITY_LABELS.get(q, q), q)
        self.cmb_quality.setCurrentIndex(max(0, br.DL_QUALITIES.index(st["dl_quality"])))
        form.addRow("Quality:", self.cmb_quality)

        self.sp_max = QSpinBox()
        self.sp_max.setRange(0, 100000)
        self.sp_max.setValue(st["dl_max"])
        self.sp_max.setSpecialValueText("all")
        self.sp_max.setSuffix(" items")
        self.sp_max.setToolTip("0 = download the whole playlist/channel")
        form.addRow("Limit per playlist/channel:", self.sp_max)

        self.chk_playlist = QCheckBox("Whole playlist / channel when a playlist URL is pasted")
        self.chk_playlist.setChecked(st["dl_playlist"])
        form.addRow("", self.chk_playlist)

        self.chk_subs = QCheckBox("Download subtitles (incl. auto-generated) → Transcripts/<title>.txt")
        self.chk_subs.setChecked(st["dl_subs"])
        form.addRow("", self.chk_subs)

        self.chk_autotr = QCheckBox("Transcribe downloaded videos that have no subtitles (Whisper)")
        self.chk_autotr.setChecked(st["auto_transcribe"])
        form.addRow("", self.chk_autotr)
        v.addLayout(form)
        v.addWidget(_hint("Whisper model, device and speaker labels come from the Transcription tab. "
                          "The Import & Download page keeps just the URL box and the buttons."))
        v.addStretch()
        return w

    def _tab_editing(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        form = QFormLayout()
        st = self.st

        self.cmb_treat = QComboBox()
        for label, key in br.TREAT_CHOICES:
            self.cmb_treat.addItem(label, key)
        self.cmb_treat.setCurrentIndex(max(0, [k for _, k in br.TREAT_CHOICES].index(st["edit_treat"])))
        self.cmb_treat.setToolTip("Used for range cuts and phrase cuts. Auto picks blur-fill for portrait sources.")
        form.addRow("Default treatment:", self.cmb_treat)

        self.chk_flip = QCheckBox("Upside-down source videos (rotate 180°)")
        self.chk_flip.setChecked(st["edit_flip"])
        form.addRow("", self.chk_flip)

        self.chk_add_tl = QCheckBox("Add new cuts and cards to the timeline automatically")
        self.chk_add_tl.setChecked(st["edit_add_timeline"])
        form.addRow("", self.chk_add_tl)

        self.chk_verify = QCheckBox("Verify clips after a phrase cut (re-transcribe the clip; slower)")
        self.chk_verify.setChecked(st["verify_clips"])
        form.addRow("", self.chk_verify)
        v.addLayout(form)

        # ---- phrase hunt: wide window around a phrase found in cached (not downloaded) videos ----
        v.addSpacing(6)
        v.addWidget(QLabel("<b>Phrase hunt (cached channel videos)</b>"))
        hf = QFormLayout()
        self.sp_hunt_before = QSpinBox()
        self.sp_hunt_after = QSpinBox()
        for sp, key, tip in (
                (self.sp_hunt_before, "hunt_before_s",
                 "Seconds kept BEFORE the phrase in a hunt clip (wide window for inspection). Default 20 s"),
                (self.sp_hunt_after, "hunt_after_s",
                 "Seconds kept AFTER the phrase in a hunt clip. Default 30 s")):
            sp.setRange(0, 600)
            sp.setSingleStep(5)
            sp.setSuffix(" s")
            sp.setValue(int(round(float(st[key]))))
            sp.setToolTip(tip)
        hrow = QHBoxLayout()
        hrow.addWidget(QLabel("before"))
        hrow.addWidget(self.sp_hunt_before)
        hrow.addSpacing(12)
        hrow.addWidget(QLabel("after"))
        hrow.addWidget(self.sp_hunt_after)
        hrow.addStretch()
        hw = QWidget()
        hw.setLayout(hrow)
        hrow.setContentsMargins(0, 0, 0, 0)
        hf.addRow("Window around the found phrase:", hw)
        self.chk_hunt_del = QCheckBox("Delete the downloaded video after cutting — keep only the clips and "
                                      "the transcript")
        self.chk_hunt_del.setChecked(st["hunt_delete_video"])
        self.chk_hunt_del.setToolTip("On: after a cached video has been hunted, the full video file is removed; "
                                     "the clips in the Clip Library and the transcript stay. Off: the video is "
                                     "kept as a normal downloaded video.")
        hf.addRow("", self.chk_hunt_del)
        v.addLayout(hf)
        v.addWidget(_hint("Used by “Hunt phrase…” on Videos & Transcripts: cached videos are downloaded one at a "
                          "time, transcribed, searched for the phrase and a wide clip is cut around every hit "
                          "(overlapping windows merge into one clip). Hunt clips are plain range cuts."))
        v.addStretch()
        return w

    def _tab_cards(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        form = QFormLayout()
        st = self.st

        self.cmb_card_style = QComboBox()
        self.cmb_card_style.addItems(br.CARD_STYLES)
        self.cmb_card_style.setCurrentIndex(st["card_style"])
        self.cmb_card_style.setToolTip("Style preselected on the Title Cards page")
        form.addRow("Default card style:", self.cmb_card_style)

        self.sp_card_sec = QDoubleSpinBox()
        self.sp_card_sec.setRange(0.5, 60.0)
        self.sp_card_sec.setDecimals(1)
        self.sp_card_sec.setSingleStep(0.5)
        self.sp_card_sec.setSuffix(" s")
        self.sp_card_sec.setValue(st["card_seconds"])
        self.sp_card_sec.setToolTip("On-screen time for rendered title cards / quote beats / tiles")
        form.addRow("Card duration:", self.sp_card_sec)
        v.addLayout(form)
        v.addWidget(_hint("Card text still lives on the Title Cards page; the style preselected there "
                          "and the duration come from here."))
        v.addStretch()
        return w

    def _tab_timeline(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        form = QFormLayout()
        st = self.st

        self.chk_norm = QCheckBox("Master pass: normalize loudness (video copied)")
        self.chk_norm.setChecked(st["tl_norm"])
        form.addRow("", self.chk_norm)

        self.sp_lufs = QDoubleSpinBox()
        self.sp_lufs.setRange(-30, -5)
        self.sp_lufs.setValue(st["tl_lufs"])
        self.sp_lufs.setSuffix(" LUFS")
        self.sp_lufs.setSingleStep(0.5)
        form.addRow("Target loudness:", self.sp_lufs)

        self.chk_srt = QCheckBox("Write SRT from clip caption cues → build/<name>.srt")
        self.chk_srt.setChecked(st["tl_srt"])
        form.addRow("", self.chk_srt)

        self.chk_reenc = QCheckBox("Re-encode on concat (frame-accurate, slower; default is stream-copy)")
        self.chk_reenc.setChecked(st["tl_reenc"])
        form.addRow("", self.chk_reenc)

        self.sp_target = QDoubleSpinBox()
        self.sp_target.setRange(0.5, 600.0)
        self.sp_target.setDecimals(1)
        self.sp_target.setSuffix(" min")
        self.sp_target.setValue(st["tl_target_min"])
        self.sp_target.setToolTip("Shown in the timeline totals as the target runtime")
        form.addRow("Target runtime:", self.sp_target)

        self.ed_out_name = QLineEdit(st["tl_out_name"])
        self.ed_out_name.setPlaceholderText("studio_cut")
        form.addRow("Default output name:", self.ed_out_name)
        v.addLayout(form)
        v.addWidget(_hint("The Timeline & Export page keeps only the output name, Assemble and Open output."))
        v.addStretch()
        return w

    def _tab_behaviour(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        st = self.st
        self.chk_reopen = QCheckBox("Reopen the last archive when the app starts")
        self.chk_reopen.setChecked(st["reopen_last"])
        self.chk_confirm_ow = QCheckBox("Ask before overwriting an existing clip / export")
        self.chk_confirm_ow.setChecked(st["confirm_overwrite"])
        self.chk_confirm_retr = QCheckBox("Ask before re-transcribing / batch-transcribing")
        self.chk_confirm_retr.setChecked(st["confirm_retranscribe"])
        self.chk_show_log = QCheckBox("Show the task log dock when the app starts")
        self.chk_show_log.setChecked(st["show_task_log"])
        self.chk_keep_vtt = QCheckBox("Keep .vtt subtitle files after converting them to transcripts")
        self.chk_keep_vtt.setChecked(st["keep_vtt"])
        for c in (self.chk_reopen, self.chk_confirm_ow, self.chk_confirm_retr, self.chk_show_log,
                  self.chk_keep_vtt):
            v.addWidget(c)

        form = QFormLayout()
        self.ed_new_parent = QLineEdit(st["new_archive_parent"])
        self.ed_new_parent.setPlaceholderText("empty = last archive's parent folder (or Videos)")
        btn_p = QPushButton("Browse…")
        btn_p.clicked.connect(self._browse_new_parent)
        row = QHBoxLayout()
        row.addWidget(self.ed_new_parent, 1)
        row.addWidget(btn_p)
        form.addRow("New archive location:", row)

        self.ed_ffmpeg = QLineEdit(load_config_ffmpeg())
        self.ed_ffmpeg.setPlaceholderText("empty = bundled ffmpeg/ or PATH")
        btn_f = QPushButton("Browse…")
        btn_f.clicked.connect(self._browse_ffmpeg)
        row2 = QHBoxLayout()
        row2.addWidget(self.ed_ffmpeg, 1)
        row2.addWidget(btn_f)
        form.addRow("ffmpeg executable:", row2)
        v.addLayout(form)
        v.addWidget(_hint("ffmpeg: point at a specific ffmpeg binary; ffprobe is looked up next to it. "
                          "Leave empty to use the bundled ffmpeg folder, then PATH."))
        v.addStretch()
        return w

    def _browse_new_parent(self):
        d = QFileDialog.getExistingDirectory(self, "Default location for new archives",
                                             self.ed_new_parent.text().strip() or os.path.expanduser("~"))
        if d:
            self.ed_new_parent.setText(d)

    def _browse_ffmpeg(self):
        p, _ = QFileDialog.getOpenFileName(self, "Choose ffmpeg executable",
                                           self.ed_ffmpeg.text().strip() or os.path.expanduser("~"),
                                           "ffmpeg (ffmpeg ffmpeg.exe);;All files (*)")
        if p:
            self.ed_ffmpeg.setText(p)

    # ================================================================ save
    def _download_running(self) -> bool:
        return self._dl_worker is not None and self._dl_worker.isRunning()

    def closeEvent(self, event):
        if self._download_running():
            QMessageBox.information(self, "Download in progress",
                                    "Wait for the Whisper model download to finish before closing Settings.")
            event.ignore()
            return
        super().closeEvent(event)

    def _save(self):
        if self._download_running():
            QMessageBox.information(self, "Download in progress",
                                    "Wait for the Whisper model download to finish before saving.")
            return
        br.save_settings({
            "whisper_model": self.cmb_model.currentText(),
            "whisper_device": self.cmb_device.currentText(),
            "whisper_lang": self.cmb_lang.currentData() or "",
            "whisper_prompt": self.ed_prompt.text().strip(),
            "transcribe_mode": "speakers" if self.cmb_mode.currentIndex() == 1 else "text",
            "diar_device": self.cmb_diar_dev.currentText(),
            "keep_speakers": self.chk_keep_spk.isChecked(),
            "corrections": self._corrections_value(),
            "vad_filter": self.chk_vad.isChecked(),
            "vad_threshold": float(self.sp_vad_thr.value()),
            "vad_min_speech_ms": int(self.sp_vad_min.value()),
            "vad_min_silence_ms": int(self.sp_vad_sil.value()),
            "vad_speech_pad_ms": int(self.sp_vad_pad.value()),
            "vad_max_speech_s": float(self.sp_vad_max.value()),
            "dl_quality": self.cmb_quality.currentData() or "1080",
            "dl_max": int(self.sp_max.value()),
            "dl_playlist": self.chk_playlist.isChecked(),
            "dl_subs": self.chk_subs.isChecked(),
            "auto_transcribe": self.chk_autotr.isChecked(),
            "edit_treat": self.cmb_treat.currentData() or "auto",
            "hunt_before_s": float(self.sp_hunt_before.value()),
            "hunt_after_s": float(self.sp_hunt_after.value()),
            "hunt_delete_video": self.chk_hunt_del.isChecked(),
            "edit_flip": self.chk_flip.isChecked(),
            "edit_add_timeline": self.chk_add_tl.isChecked(),
            "verify_clips": self.chk_verify.isChecked(),
            "card_style": int(self.cmb_card_style.currentIndex()),
            "card_seconds": float(self.sp_card_sec.value()),
            "tl_norm": self.chk_norm.isChecked(),
            "tl_lufs": float(self.sp_lufs.value()),
            "tl_srt": self.chk_srt.isChecked(),
            "tl_reenc": self.chk_reenc.isChecked(),
            "tl_target_min": float(self.sp_target.value()),
            "tl_out_name": self.ed_out_name.text().strip() or "studio_cut",
            "reopen_last": self.chk_reopen.isChecked(),
            "confirm_overwrite": self.chk_confirm_ow.isChecked(),
            "confirm_retranscribe": self.chk_confirm_retr.isChecked(),
            "show_task_log": self.chk_show_log.isChecked(),
            "keep_vtt": self.chk_keep_vtt.isChecked(),
            "new_archive_parent": self.ed_new_parent.text().strip(),
        })
        # ffmpeg override lives outside SETTINGS_DEFAULTS typing (plain config key)
        ff = self.ed_ffmpeg.text().strip()
        cfg = br.load_config()
        if ff:
            cfg["ffmpeg"] = ff
        else:
            cfg.pop("ffmpeg", None)
        br.save_config(cfg)
        self.accept()


def load_config_ffmpeg() -> str:
    return str(br.load_config().get("ffmpeg") or "")
