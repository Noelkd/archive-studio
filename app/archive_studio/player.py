"""player.py - embedded video player (Qt Multimedia) with scrub bar and in/out helpers."""
from __future__ import annotations

import os

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import (QFileDialog, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QSlider,
                               QVBoxLayout, QWidget)

from .bridge import fmt_tc


def br_root():
    from . import bridge
    return bridge.ROOT


class VideoPlayer(QWidget):
    positionChanged = Signal(float)   # seconds
    loaded = Signal(float)            # duration in seconds

    def __init__(self, parent=None):
        super().__init__(parent)
        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.player.setAudioOutput(self.audio)
        self.video = QVideoWidget(self)
        self.video.setMinimumHeight(220)
        self.video.setStyleSheet("background:#000;")
        self.player.setVideoOutput(self.video)
        self.audio.setVolume(0.8)

        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(0, 0)
        self.slider.sliderMoved.connect(self._seek_ms)
        self.btn_play = QPushButton("▶  Play")
        self.btn_play.setFixedWidth(96)
        self.btn_play.clicked.connect(self.toggle_play)
        self.btn_open = QPushButton("Open…")
        self.btn_open.clicked.connect(self.open_dialog)
        self.lbl_time = QLabel("0:00.00 / 0:00.00")
        self.lbl_time.setStyleSheet("font-family:Consolas,monospace;")
        self.lbl_name = QLabel("no media")
        self.lbl_name.setStyleSheet("color:#999;")
        self.lbl_name.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.lbl_name.setMinimumWidth(60)
        self._full_name = "no media"
        self.btn_back = QPushButton("« 5s")
        self.btn_back.setFixedWidth(56)
        self.btn_fwd = QPushButton("5s »")
        self.btn_fwd.setFixedWidth(56)
        self.btn_back.clicked.connect(lambda: self.nudge(-5))
        self.btn_fwd.clicked.connect(lambda: self.nudge(5))
        self.chk_loop = QPushButton("Loop: off")
        self.chk_loop.setCheckable(True)
        self.chk_loop.setFixedWidth(84)
        self.chk_loop.toggled.connect(self._toggle_loop)

        bar = QHBoxLayout()
        bar.setContentsMargins(0, 0, 0, 0)
        bar.addWidget(self.btn_play)
        bar.addWidget(self.btn_back)
        bar.addWidget(self.btn_fwd)
        bar.addWidget(self.slider, 1)
        bar.addWidget(self.lbl_time)
        bar.addWidget(self.chk_loop)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.addWidget(self.lbl_name, 1)
        top.addWidget(self.btn_open)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addLayout(top)
        lay.addWidget(self.video, 1)
        lay.addLayout(bar)

        self.player.positionChanged.connect(self._on_pos)
        self.player.durationChanged.connect(self._on_dur)
        self.player.mediaStatusChanged.connect(self._on_status)
        self.player.playbackStateChanged.connect(self._on_state)
        self._pending_seek_ms: int | None = None
        self._loop_range: tuple[int, int] | None = None
        self._path: str | None = None

    # ---------------------------------------------------------------- api
    def load(self, path: str, start: float = 0.0, autoplay: bool = False, loop_range=None):
        if not path or not os.path.exists(path):
            return
        self.player.stop()
        self._path = os.path.abspath(path)
        self._pending_seek_ms = int(max(0.0, start) * 1000)
        self._loop_range = (int(loop_range[0] * 1000), int(loop_range[1] * 1000)) if loop_range else None
        self.player.setSource(QUrl.fromLocalFile(self._path))
        self._full_name = os.path.basename(path) + f"   (start {fmt_tc(start)})"
        self.lbl_name.setToolTip(path)
        self._refresh_elide()
        if autoplay:
            self._autoplay = True
            self.player.play()
        else:
            self._autoplay = False

    def seek_and_play(self, seconds: float, path: str | None = None):
        """Jump to `seconds` and play. Loads `path` first if it is not the current media."""
        seconds = max(0.0, float(seconds))
        if path and os.path.abspath(path) != self._path:
            self.load(path, start=seconds, autoplay=True)
            return
        self._pending_seek_ms = None
        self._loop_range = None
        self.set_position(seconds)
        self.player.play()

    def toggle_play(self):
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
        else:
            self.player.play()

    def nudge(self, sec: float):
        self.set_position(max(0.0, self.position() + sec))

    def position(self) -> float:
        return self.player.position() / 1000.0

    def duration(self) -> float:
        return self.player.duration() / 1000.0

    def set_position(self, sec: float):
        self.player.setPosition(int(max(0.0, sec) * 1000))

    def preview_range(self, path: str, t0: float, t1: float, pad: float = 0.5):
        """Play [t0-pad, t1+pad] and loop it."""
        self.load(path, start=max(0.0, t0 - pad), autoplay=True,
                  loop_range=(max(0.0, t0 - pad), t1 + pad))

    def open_dialog(self):
        p, _ = QFileDialog.getOpenFileName(self, "Open video",
                                           br_root() or os.path.expanduser("~"),
                                           "Video (*.mp4 *.mov *.mkv *.webm)")
        if p:
            self.load(p)

    # ---------------------------------------------------------------- slots
    def _on_pos(self, ms: int):
        if not self.slider.isSliderDown():
            self.slider.blockSignals(True)
            self.slider.setValue(ms)
            self.slider.blockSignals(False)
        self.lbl_time.setText(f"{fmt_tc(ms / 1000)} / {fmt_tc(self.duration())}")
        self.positionChanged.emit(ms / 1000.0)
        if self._loop_range and self.player.playbackState() == QMediaPlayer.PlayingState:
            a, b = self._loop_range
            if ms > b and b > a:
                self.player.setPosition(a)

    def _on_dur(self, ms: int):
        self.slider.setRange(0, max(0, ms))
        self.loaded.emit(ms / 1000.0)

    def _on_status(self, status):
        if status == QMediaPlayer.LoadedMedia and self._pending_seek_ms is not None:
            self.player.setPosition(self._pending_seek_ms)
            self._pending_seek_ms = None

    def _on_state(self, state):
        playing = state == QMediaPlayer.PlayingState
        self.btn_play.setText("⏸  Pause" if playing else "▶  Play")

    def _seek_ms(self, ms: int):
        self.player.setPosition(ms)

    def _toggle_loop(self, on: bool):
        self.chk_loop.setText("Loop: on" if on else "Loop: off")
        self.player.setLoops(QMediaPlayer.Infinite if on else 1)

    # ---------------------------------------------------------------- elide
    def _refresh_elide(self):
        fm = self.lbl_name.fontMetrics()
        self.lbl_name.setText(fm.elidedText(self._full_name, Qt.ElideMiddle,
                                            max(60, self.lbl_name.width() - 4)))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._refresh_elide()
