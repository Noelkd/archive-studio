"""workers.py - background task runner (QThread) so long ffmpeg / ASR / download jobs never block the UI."""
from __future__ import annotations

import inspect
import traceback

from PySide6.QtCore import QThread, Signal


def _accepts(fn, name: str) -> bool:
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return False
    if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()):
        return True
    return name in sig.parameters


class Worker(QThread):
    log = Signal(str)
    progress = Signal(object)
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, fn, *args, **kwargs):
        super().__init__()
        self.fn, self.args, self.kwargs = fn, args, kwargs

    def run(self):
        try:
            if _accepts(self.fn, "log"):
                self.kwargs.setdefault("log", self.log.emit)
            if _accepts(self.fn, "progress"):
                self.kwargs.setdefault("progress", self.progress.emit)
            res = self.fn(*self.args, **self.kwargs)
            self.done.emit(res)
        except Exception as e:  # noqa: BLE001
            self.failed.emit(f"{type(e).__name__}: {e}\n{traceback.format_exc(limit=4)}")
