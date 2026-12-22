"""
engine_core.py - phrase locator and clip cutter used by Archive Studio.

  transcript phrase
    -> fuzzy search over the transcripts  (cheap)
    -> proportional time guess
    -> word-level ASR of a +/-70 s window cut straight from the mp4  (ffmpeg)
    -> fuzzy token alignment -> sentence-boundary expansion
    -> re-encode cut with fade + loudnorm
    -> round-trip verification (re-ASR the clip, confirm the phrase)

Archive Studio's bridge sets ROOT / BUILD / CLIPS / FFMPEG / FFPROBE / INDEX on this module
at startup (bridge.set_root), so nothing here is tied to a particular folder.
"""
from __future__ import annotations

import argparse
import difflib
import json
import os
import re
import subprocess
import sys
import time
import unicodedata

ROOT = ""
TR = ""
FFMPEG = "ffmpeg"
FFPROBE = "ffprobe"
INDEX = ASR_DIR = WAV_DIR = BUILD = CLIPS = ""
DUR_CACHE = ""
_durs = {}

_WIN_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _run_quiet(cmd, **kw):
    """Run a child process without a console window flashing (Windows)."""
    kw.setdefault("creationflags", _WIN_FLAGS)
    kw.setdefault("stdin", subprocess.DEVNULL)
    return subprocess.run(cmd, **kw)


_UNITS = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
          "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13,
          "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
          "nineteen": 19, "first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5,
          "sixth": 6, "seventh": 7, "eighth": 8, "ninth": 9, "tenth": 10, "eleventh": 11,
          "twelfth": 12, "thirteenth": 13, "fourteenth": 14, "fifteenth": 15, "sixteenth": 16,
          "seventeenth": 17, "eighteenth": 18, "nineteenth": 19}
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70,
         "eighty": 80, "ninety": 90}


def _num_run(tokens: list[str]) -> list[str]:
    """'eighty ninth' -> '89'; 'a hundred and fifty five thousand' -> '155000'. Both sides of the
    alignment go through this, so only consistency matters."""
    out, i = [], 0
    while i < len(tokens):
        t = tokens[i]
        if t in _UNITS or t in _TENS or t in ("hundred", "thousand") or t in ("a", "and", "oh"):
            j, cur, total, started = i, 0, 0, False
            while j < len(tokens):
                w = tokens[j]
                if w in _UNITS:
                    cur += _UNITS[w]; started = True
                elif w in _TENS:
                    cur += _TENS[w]; started = True
                elif w == "hundred":
                    cur = max(cur, 1) * 100; started = True
                elif w == "thousand":
                    total += max(cur, 1) * 1000; cur = 0; started = True
                elif w in ("a", "and", "oh") and started:
                    pass
                elif w in ("a", "and") and j + 1 < len(tokens) and (
                        tokens[j + 1] in _UNITS or tokens[j + 1] in _TENS
                        or tokens[j + 1] in ("hundred", "thousand")):
                    pass
                else:
                    break
                j += 1
            if started:
                out.append(str(total + cur))
                i = j
                continue
        out.append(t)
        i += 1
    return out


def norm_words(s: str) -> list[str]:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower().replace("'", "")
    s = re.sub(r"([0-9]+)(?:st|nd|rd|th)\b", r"\1", s)   # 89th -> 89
    s = re.sub(r"[^a-z0-9\s]", " ", s)
    return _num_run([w for w in s.split() if w])


def slug(s: str, n: int = 60) -> str:
    return re.sub(r"[^a-z0-9]+", "_", s.lower())[:n].strip("_")


def duration(path: str) -> float:
    # cache entry is [mtime, seconds]; re-probe whenever the file changed (clips get re-cut in place)
    try:
        mt = os.path.getmtime(path)
    except OSError:
        mt = None
    hit = _durs.get(path)
    if isinstance(hit, list) and mt is not None and abs(hit[0] - mt) < 1e-3:
        return float(hit[1])
    if isinstance(hit, (int, float)):
        pass                      # legacy bare-number entry -> re-probe
    out = _run_quiet([FFPROBE, "-v", "error", "-show_entries", "format=duration",
                          "-of", "csv=p=0", path], capture_output=True, text=True, check=True).stdout
    sec = float(out.strip().splitlines()[0])
    _durs[path] = [mt, sec]
    json.dump(_durs, open(DUR_CACHE, "w"))
    return sec


def video_list() -> list[dict]:
    order = json.load(open(os.path.join(INDEX, "order.json"), encoding="utf-8"))
    items = []
    for i, (ct, mp4, txt) in enumerate(order):
        if not txt:
            continue
        items.append({"id": i, "date": ct[:10], "title": os.path.splitext(mp4)[0],
                      "mp4": os.path.join(ROOT, mp4), "txt": os.path.join(TR, txt)})
    return items


# ------------------------------------------------------------------ transcript search

def find_in_transcript(phrase: str, min_ratio: float = 0.55) -> list[dict]:
    pq = norm_words(phrase)
    hits = []
    for v in video_list():
        text = open(v["txt"], encoding="utf-8", errors="replace").read()
        low = text.lower()
        if sum(1 for w in pq if w in low) < max(2, int(len(pq) * 0.5)):
            continue
        words, offsets, pos = [], [], 0
        for m in re.finditer(r"[a-z0-9']+", low):
            for nw in norm_words(m.group(0)):
                words.append(nw)
                offsets.append(m.start())
        if len(words) < len(pq):
            continue
        n = len(pq)
        best_ratio, best_i = 0.0, -1
        for i in range(0, max(1, len(words) - n + 1), 2):
            for extra in range(0, 4):
                r = difflib.SequenceMatcher(None, pq, words[i:i + n + extra],
                                            autojunk=False).ratio()
                if r > best_ratio:
                    best_ratio, best_i = r, i
        if best_ratio >= min_ratio and best_i >= 0:
            hits.append({"video": v, "ratio": round(best_ratio, 3), "char": offsets[best_i],
                         "frac": round(offsets[best_i] / max(1, len(text)), 4),
                         "excerpt": text[max(0, offsets[best_i] - 60): offsets[best_i] + 220]})
    hits.sort(key=lambda h: -h["ratio"])
    return hits


# ------------------------------------------------------------------ ASR

_model = None


def get_model(name: str = "medium", device: str = "cuda"):
    global _model
    if _model is None:
        from faster_whisper import WhisperModel
        kw = dict(device=device, compute_type="float16" if device == "cuda" else "int8",
                  local_files_only=True)
        if device != "cuda":
            kw["cpu_threads"] = 8
        _model = WhisperModel(name, **kw)
    return _model


def _extract(mp4: str, wav: str, t0: float | None = None, t1: float | None = None) -> str:
    cmd = [FFMPEG, "-y", "-hide_banner", "-loglevel", "error"]
    if t0 is not None:
        cmd += ["-ss", f"{t0:.3f}"]
    cmd += ["-i", mp4]
    if t0 is not None and t1 is not None:
        cmd += ["-t", f"{t1 - t0:.3f}"]
    cmd += ["-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", wav]
    _run_quiet(cmd, check=True)
    return wav


def _transcribe_wav(wav: str, offset: float, model_name: str, device: str,
                    language: str = "en", prompt: str | None = None,
                    vad_filter: bool = False, vad_params: dict | None = None) -> list[dict]:
    import numpy as np
    import soundfile as sf
    a, sr = sf.read(wav, dtype="float32", always_2d=True)
    m = np.ascontiguousarray(a.mean(axis=1), dtype=np.float32)
    kw = dict(word_timestamps=True, language=(language or None), condition_on_previous_text=False,
              no_repeat_ngram_size=3, compression_ratio_threshold=2.2)
    if prompt:
        kw["initial_prompt"] = prompt
    if vad_filter:
        kw["vad_filter"] = True
        if vad_params:
            kw["vad_parameters"] = vad_params
    segs, _ = get_model(model_name, device).transcribe(m, **kw)
    out = []
    for s in segs:
        for w in s.words:
            out.append({"w": w.word, "s": round(offset + w.start, 2), "e": round(offset + w.end, 2)})
    return out


def words_window(v: dict, t0: float, t1: float, model_name="medium", device="cuda") -> list[dict]:
    """Word-level ASR for one window; cached per (video, window)."""
    tag = slug(v["title"], 48)
    cache = os.path.join(ASR_DIR, f"{tag}__w{int(t0)}_{int(t1)}.json")
    if os.path.exists(cache):
        return json.load(open(cache))
    wav = os.path.join(WAV_DIR, f"{tag}__w{int(t0)}_{int(t1)}.wav")
    _extract(v["mp4"], wav, t0, t1)
    words = _transcribe_wav(wav, t0, model_name, device)
    os.remove(wav)
    json.dump(words, open(cache, "w"))
    return words


def words_full(v: dict, model_name="medium", device="cuda") -> list[dict]:
    tag = slug(v["title"], 48)
    cache = os.path.join(ASR_DIR, f"{tag}__full.json")
    if os.path.exists(cache):
        return json.load(open(cache))
    wav = os.path.join(WAV_DIR, f"{tag}__full.wav")
    _extract(v["mp4"], wav)
    words = _transcribe_wav(wav, 0.0, model_name, device)
    os.remove(wav)
    json.dump(words, open(cache, "w"))
    return words


def align(phrase: str, words: list[dict], min_ratio: float = 0.55):
    pq = norm_words(phrase)
    flat, idx = [], []
    for i, w in enumerate(words):
        for x in norm_words(w["w"]):
            flat.append(x)
            idx.append(i)
    if not flat:
        return None
    n = len(pq)
    best = (0.0, -1, -1)
    for i in range(0, max(1, len(flat) - n + 1)):
        for extra in range(0, 4):
            r = difflib.SequenceMatcher(None, pq, flat[i:i + n + extra], autojunk=False).ratio()
            if r > best[0]:
                best = (r, i, i + n + extra)
    if best[0] < min_ratio or best[1] < 0:
        return None
    j1 = min(best[2], len(idx)) - 1
    return {"score": round(best[0], 3), "t0": words[idx[best[1]]]["s"],
            "t1": words[idx[j1]]["e"], "i0": idx[best[1]], "i1": idx[j1]}


def locate(phrase: str, video_hint: str | None = None, model_name: str = "medium",
           device: str = "cuda", span: float = 70.0, verbose: bool = False) -> list[dict]:
    hits = find_in_transcript(phrase)
    if video_hint:
        h = video_hint.lower()
        hits = [x for x in hits if h in x["video"]["title"].lower() or h in x["video"]["txt"].lower()]
    out = []
    for hit in hits[:3]:
        v = hit["video"]
        dur = duration(v["mp4"])
        center = hit["frac"] * dur
        words = words_window(v, max(0.0, center - span / 2), min(dur, center + span / 2),
                             model_name, device)
        a = align(phrase, words)
        if a is None:
            words = words_full(v, model_name, device)
            a = align(phrase, words)
            if verbose:
                print(f"# full-asr fallback: {v['title'][:50]}", file=sys.stderr)
        if a is None:
            if verbose:
                print(f"# no align: {v['title'][:50]} est={center:.0f}s", file=sys.stderr)
            continue
        i0, i1 = a["i0"], a["i1"]
        MAX_BACK, MAX_FWD = 3.5, 12.0
        while i0 > 0 and words[i0]["s"] - words[i0 - 1]["e"] < 0.9 \
                and words[i0 - 1]["w"].strip()[-1:] not in ".!?" \
                and words[i1]["e"] - words[i0 - 1]["s"] <= MAX_BACK + MAX_FWD:
            i0 -= 1
        while i1 < len(words) - 1 and words[i1 + 1]["s"] - words[i1]["e"] < 0.9 \
                and words[i1]["w"].strip()[-1:] not in ".!?" \
                and words[i1 + 1]["e"] - words[i0]["s"] <= MAX_BACK + MAX_FWD:
            i1 += 1
        out.append({"video_id": v["id"], "title": v["title"], "date": v["date"], "mp4": v["mp4"],
                    "score": a["score"], "t0": max(0.0, words[i0]["s"] - 0.18),
                    "t1": words[i1]["e"] + 0.45, "tr_ratio": hit["ratio"],
                    "text": "".join(w["w"] for w in words[i0:i1 + 1]).strip(),
                    "words": words[i0:i1 + 1]})
    return out


# ------------------------------------------------------------------ ffmpeg side

def cut(mp4: str, t0: float, t1: float, out: str, blur_fill: bool = False,
        target: str = "1920x1080") -> str:
    dur = t1 - t0
    vf = f"fade=t=in:st=0:d=0.06,fade=t=out:st={max(0, dur - 0.06):.2f}:d=0.06"
    af = (f"afade=t=in:st=0:d=0.05,afade=t=out:st={max(0, dur - 0.05):.2f}:d=0.05,"
          "loudnorm=I=-16:TP=-1.5:LRA=11")
    W, H = target.split("x")
    if blur_fill:
        fc = (f"[0:v]scale={target}:force_original_aspect_ratio=increase,crop={W}:{H},"
              f"boxblur=40:2,eq=brightness=-0.25[bg];"
              f"[0:v]scale={target}:force_original_aspect_ratio=decrease[fg];"
              f"[bg][fg]overlay=(W-w)/2:(H-h)/2,{vf}[v]")
    else:
        fc = (f"[0:v]scale={target}:force_original_aspect_ratio=decrease,"
              f"pad={W}:{H}:({W}-iw)/2:({H}-ih)/2:color=black,setsar=1,{vf}[v]")
    _run_quiet([FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-ss", f"{t0:.3f}",
                    "-i", mp4, "-t", f"{dur:.3f}", "-filter_complex", fc + f";[0:a]{af}[a]",
                    "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", "fast",
                    "-crf", "18", "-pix_fmt", "yuv420p", "-r", "30", "-c:a", "aac", "-b:a", "192k",
                    "-ar", "48000", "-ac", "2", "-movflags", "+faststart", out], check=True)
    return out


def clip_words(clip: str, device: str = "cuda") -> list[dict]:
    """Word-level ASR of a rendered clip (times relative to clip start)."""
    import numpy as np
    import soundfile as sf
    wav = os.path.join(WAV_DIR, "_clipwords.wav")
    _extract(clip, wav)
    a, _ = sf.read(wav, dtype="float32", always_2d=True)
    m = np.ascontiguousarray(a.mean(axis=1), dtype=np.float32)
    segs, _ = get_model("medium", device).transcribe(m, word_timestamps=True, language="en",
                                                     condition_on_previous_text=False,
                                                     no_repeat_ngram_size=3)
    return [{"w": w.word, "s": round(w.start, 2), "e": round(w.end, 2)} for s in segs for w in s.words]


def verify(clip: str, phrase: str, device: str = "cuda") -> dict:
    import numpy as np
    import soundfile as sf
    wav = os.path.join(WAV_DIR, "_verify.wav")
    _extract(clip, wav)
    a, _ = sf.read(wav, dtype="float32", always_2d=True)
    m = np.ascontiguousarray(a.mean(axis=1), dtype=np.float32)
    segs, _ = get_model("medium", device).transcribe(m, word_timestamps=True, language="en",
                                                     condition_on_previous_text=False)
    words = [{"w": w.word, "s": round(w.start, 2), "e": round(w.end, 2)}
             for s in segs for w in s.words]
    res = align(phrase, words, min_ratio=0.0)
    return {"heard": "".join(w["w"] for w in words)[:300],
            "ratio": res["score"] if res else 0.0, "ok": bool(res and res["score"] >= 0.6)}


def clip_phrase(phrase: str, name: str, hint: str | None = None, blur: bool = False,
                model_name: str = "medium", device: str = "cuda"):
    res = locate(phrase, hint, model_name, device)
    if not res:
        return None
    r = res[0]
    out = os.path.join(CLIPS, name + ".mp4")
    cut(r["mp4"], r["t0"], r["t1"], out, blur_fill=blur)
    meta = {k: r[k] for k in ("video_id", "title", "date", "score", "t0", "t1", "text")}
    meta.update({"clip": out, "phrase": phrase, "dur": round(r["t1"] - r["t0"], 2),
                 "clipped_at": time.strftime("%Y-%m-%dT%H:%M:%S")})
    json.dump(meta, open(os.path.splitext(out)[0] + ".json", "w", encoding="utf-8"), indent=1)
    meta["verify"] = verify(out, phrase, device)
    return meta


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for c in ("find", "locate", "cut"):
        p = sub.add_parser(c)
        p.add_argument("phrase")
        p.add_argument("--hint")
        if c != "find":
            p.add_argument("--model", default="medium")
            p.add_argument("--device", default="cuda")
        if c == "cut":
            p.add_argument("--name", required=True)
            p.add_argument("--blur", action="store_true")
    a = ap.parse_args()

    if a.cmd == "find":
        for h in find_in_transcript(a.phrase)[:5]:
            print(round(h["ratio"], 3), h["video"]["id"], h["video"]["date"], h["video"]["title"][:70])
    elif a.cmd == "locate":
        for r in locate(a.phrase, a.hint, a.model, a.device, verbose=True):
            print(json.dumps({k: r[k] for k in ("video_id", "date", "score", "t0", "t1", "tr_ratio", "title")}))
            print("  ", r["text"][:240])
    else:
        m = clip_phrase(a.phrase, a.name, a.hint, a.blur, a.model, a.device)
        print(json.dumps(m, indent=1) if m else "NO MATCH")


if __name__ == "__main__":
    main()
