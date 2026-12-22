"""settings_dialog.py - application settings. Transcription options live here (Settings menu),
not on the working pages: Whisper model, device and whether transcripts get speaker labels."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel,
                               QVBoxLayout)

from . import bridge as br

MODEL_HINTS = {
    "medium": "balanced accuracy and speed (default)",
    "small.en": "fast, English only",
    "large-v3": "best accuracy, slowest, needs the most GPU memory",
    "large-v2": "previous large model",
    "base.en": "fastest, English only, lower accuracy",
}


class SettingsDialog(QDialog):
    """Transcription settings: Whisper model, device and speaker-label mode."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Settings — Transcription")
        self.setMinimumWidth(460)
        st = br.tr_settings()
        diar_ok, diar_msg = br.diarization_status()

        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("<b>Transcription settings</b>"))
        intro = QLabel()
        intro.setTextFormat(Qt.PlainText)
        intro.setText("Used by “Transcribe selected” / “Transcribe all missing” on Videos & "
                      "Transcripts and by “Locate (ASR)” on Search & Cut.")
        intro.setWordWrap(True)
        intro.setStyleSheet("color:#999;")
        lay.addWidget(intro)

        form = QFormLayout()
        self.cmb_model = QComboBox()
        for m_ in br.TR_MODELS:
            self.cmb_model.addItem(m_, m_)
            self.cmb_model.setItemData(self.cmb_model.count() - 1, MODEL_HINTS.get(m_, ""),
                                       Qt.ToolTipRole)
        self.cmb_model.setCurrentIndex(max(0, br.TR_MODELS.index(st["model"])))
        form.addRow("Whisper model:", self.cmb_model)

        self.cmb_device = QComboBox()
        self.cmb_device.addItems(br.TR_DEVICES)
        self.cmb_device.setCurrentText(st["device"])
        self.cmb_device.setToolTip("cuda = NVIDIA GPU (much faster); cpu = works everywhere, slower")
        form.addRow("Device:", self.cmb_device)

        self.cmb_mode = QComboBox()
        for label, _key in br.TR_MODES:
            self.cmb_mode.addItem(label)
        self.cmb_mode.setCurrentIndex(1 if st["mode"] == "speakers" else 0)
        self.cmb_mode.setEnabled(diar_ok)
        self.cmb_mode.setToolTip(
            ("Speaker labels use pyannote (" + diar_msg + ") — applied on top of the Whisper words")
            if diar_ok else "Speaker labels need pyannote.audio + torch in the venv: " + diar_msg)
        form.addRow("Transcripts:", self.cmb_mode)
        lay.addLayout(form)

        if not diar_ok:
            note = QLabel("Speaker labels are unavailable here (" + diar_msg + "). Install the "
                          "diarization requirements to enable them.")
            note.setWordWrap(True)
            note.setStyleSheet("color:#c90;")
            lay.addWidget(note)

        self.lbl_hint = QLabel(MODEL_HINTS.get(st["model"], ""))
        self.lbl_hint.setWordWrap(True)
        self.lbl_hint.setStyleSheet("color:#999;")
        lay.addWidget(self.lbl_hint)
        self.cmb_model.currentTextChanged.connect(
            lambda m_: self.lbl_hint.setText(MODEL_HINTS.get(m_, "")))

        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._save)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _save(self):
        br.save_tr_settings(model=self.cmb_model.currentText(),
                            device=self.cmb_device.currentText(),
                            mode="speakers" if self.cmb_mode.currentIndex() == 1 else "text")
        self.accept()
