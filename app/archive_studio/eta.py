"""eta.py — slow, averaged time-left estimates for whatever job is running in the status bar.

Two kinds of progress events reach the UI:

* item based  — {"index": i, "total": n, ...}   (catalogue downloads, phrase hunts, transcription batches)
* percent     — {"pct": 0..100, "file": ...}    (yt-dlp downloads, diarization)

`JobEta.feed()` only records events (cheap).  `JobEta.snapshot()` is called by a slow timer
(MainWindow polls it every `POLL_MS`) and works out the remaining time from a plain average:

* items  : average seconds per finished item = (time since start) / (items finished so far);
           remaining = items left (including the current one) * average - time already spent on it.
           Nothing is shown but "estimating…" until the second item has started (one sample is no average).
* percent: average percent per second since the current file/scale started; remaining = (100 - pct) / rate.
           A new `file` value or a drop in pct restarts the window (next video in a batch).
"""
from __future__ import annotations

import time

POLL_MS = 2000          # the progress bar text is refreshed on this slow poll, not on every event


def fmt_eta(seconds: float | None) -> str:
    """Short human duration for the progress bar: '45 s', '2 min', '1 h 5 min'."""
    if seconds is None:
        return ""
    s = max(0.0, float(seconds))
    if s < 1.5:
        return "<1 s"
    if s < 59.5:
        return f"{int(round(s))} s"
    if s < 3595:
        return f"{max(1, int(round(s / 60.0)))} min"
    h = int(s // 3600)
    m = int(round((s - h * 3600) / 60.0))
    if m >= 60:
        h, m = h + 1, m - 60
    return f"{h} h {m} min"


class JobEta:
    """Averaged ETA bookkeeping for the current job (feed on events, snapshot on the slow poll)."""

    def __init__(self, clock=None):
        self._clock = clock or time.monotonic
        self.reset()

    def reset(self):
        now = self._clock()
        self.kind: str | None = None
        self.t0 = now
        # item-based
        self.total = 0
        self.index = 0
        self.item_started = now
        self.avg: float | None = None
        # percent-based (current file / scale)
        self.pct: float | None = None
        self.last_pct: float | None = None
        self.last_file = None
        self.seg_start = now

    # ------------------------------------------------------------------ events
    def feed(self, d: dict):
        if not isinstance(d, dict):
            return
        now = self._clock()
        try:
            if d.get("total") and d.get("index"):
                total, idx = int(d["total"]), max(1, int(d["index"]))
                if total <= 1:
                    total = max(1, total)
                if self.kind != "items" or total != self.total:
                    self.kind = "items"
                    self.total = total
                    self.index = 0
                    self.avg = None
                    self.t0 = now
                if idx != self.index:
                    if idx > 1 and self.index:                 # at least one finished item -> average
                        finished = idx - 1
                        self.avg = max(0.01, (now - self.t0) / finished)
                    elif idx > 1 and not self.index:
                        self.avg = max(0.01, (now - self.t0) / (idx - 1))
                    self.index = idx
                    self.item_started = now
                return
            if d.get("pct") is not None:
                pct = max(0.0, min(100.0, float(d.get("pct") or 0.0)))
                f = d.get("file")
                restart = (self.kind != "pct" or self.pct is None
                           or (f is not None and self.last_file is not None and f != self.last_file)
                           or (self.last_pct is not None and pct < self.last_pct - 2.0))
                if restart:
                    self.kind = "pct"
                    self.seg_start = now
                    self.pct = 0.0
                    self.last_pct = 0.0
                    self.last_file = f
                self.pct = pct
                self.last_pct = pct
                if f is not None:
                    self.last_file = f
        except (TypeError, ValueError):
            return

    # ------------------------------------------------------------------ slow-poll snapshot
    def snapshot(self) -> dict:
        """{"kind", "fraction" (0..1 or None), "text", "eta"} — text is what the bar shows."""
        now = self._clock()
        if self.kind == "items" and self.total:
            idx = max(1, self.index or 1)
            frac = min(1.0, max(0.0, (idx - 1) / float(self.total)))
            if self.avg:
                left_items = self.total - idx + 1                   # including the one in progress
                remaining = max(0.0, left_items * self.avg - (now - self.item_started))
                return {"kind": "items", "fraction": frac,
                        "text": f"{idx}/{self.total} · ~{fmt_eta(remaining)} left", "eta": remaining}
            return {"kind": "items", "fraction": frac,
                    "text": f"{idx}/{self.total} · estimating…", "eta": None}
        if self.kind == "pct" and self.pct is not None:
            pct = max(0.0, min(100.0, self.pct))
            elapsed = now - self.seg_start
            rate = (pct / elapsed) if (elapsed > 0.2 and pct > 0) else 0.0
            if pct >= 99.5:
                return {"kind": "pct", "fraction": 1.0, "text": "100% · finishing…", "eta": 0.0}
            if rate > 0:
                remaining = max(0.0, (100.0 - pct) / rate)
                return {"kind": "pct", "fraction": pct / 100.0,
                        "text": f"{pct:.0f}% · ~{fmt_eta(remaining)} left", "eta": remaining}
            return {"kind": "pct", "fraction": pct / 100.0, "text": f"{pct:.0f}%", "eta": None}
        return {"kind": None, "fraction": None, "text": "", "eta": None}
