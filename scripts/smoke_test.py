"""Cross-platform smoke test for Archive Studio (Windows / Linux).

Run from the repo root with the project's Python:
    python scripts/smoke_test.py

It creates a throw-away archive, makes a tiny test video with ffmpeg, renders title cards
(exercises the per-OS font fallback), cuts clips, assembles an export, measures loudness,
writes an SRT and boots the Qt UI offscreen. Exits non-zero on the first failure.
"""
import os
import shutil
import subprocess
import sys
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

HERE = os.path.dirname(os.path.abspath(__file__))
APP_DIR = os.path.join(os.path.dirname(HERE), "app")
sys.path.insert(0, APP_DIR)

TMP = tempfile.mkdtemp(prefix="archive_studio_smoke_")
os.environ["ARCHIVE_STUDIO_CONFIG_DIR"] = os.path.join(TMP, "config")
WS = os.path.join(TMP, "ws")
os.makedirs(os.path.join(WS, "Transcripts"))


def main() -> int:
    from archive_studio import bridge as br

    br.set_root(WS, log=lambda s: None)
    print("[ok] tools:", os.path.basename(br.FFMPEG), "|", os.path.basename(br.FFPROBE), flush=True)

    # --- tiny 4 s test video -------------------------------------------------------------
    vid = os.path.join(WS, "Test Clip.mp4")
    subprocess.run([br.FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
                    "-f", "lavfi", "-i", "testsrc=size=640x360:rate=30:duration=4",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=4",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", vid],
                   check=True)
    vids = br.rescan()
    assert vids and vids[0]["probe"].get("w") == 640, f"probe failed: {vids}"
    v = vids[0]
    print("[ok] indexed:", v["title"], f'{v["probe"]["w"]}x{v["probe"]["h"]}', f'{v["probe"]["dur"]}s', flush=True)

    # --- title cards (font fallback per OS) + tile ----------------------------------------
    card = br.make_card("Smoke Test", "card_smoke", sub="subtitle line", seconds=1.2, kicker="ACT I")
    assert os.path.getsize(card["png"]) > 5000, "card PNG looks empty"
    tile = br.make_card("", "tl_smoke", seconds=1.2, style="tile",
                        rows=["Age 12 | first time homeless", "Age 13 | coma, hand, Algebra 2"])
    assert os.path.getsize(tile["png"]) > 5000, "tile PNG looks empty"
    print("[ok] cards rendered:", os.path.basename(card["png"]), os.path.basename(tile["png"]), flush=True)

    # --- range cuts (A full frame, B blur-fill) -------------------------------------------
    c1 = br.cut_range_clip(v, 0.5, 2.5, "000_smoke_clip", "A")
    c2 = br.cut_range_clip(v, 0.0, 1.5, "001_smoke_blur", "B")
    p = br.probe(c1["clip"])
    assert (p["w"], p["h"]) == (1920, 1080), f"cut is not 1080p: {p}"
    print("[ok] cuts:", c1["dur"], "s /", c2["dur"], "s ->", p["w"], "x", p["h"], flush=True)

    # --- assemble + loudness + srt --------------------------------------------------------
    res = br.assemble(["card_smoke", "000_smoke_clip", "tl_smoke"], "smoke_cut")
    assert res["probe"]["dur"] > 3, f"assembled output too short: {res}"
    lo = br.measure_loudness(res["out"])
    assert lo.get("lufs") is not None, "loudness measurement failed"
    items = br.library()
    cues = br.write_srt([{k: i.get(k) for k in ("name", "dur", "cues", "text", "is_card")} for i in items],
                        os.path.join(br.BUILD, "smoke.srt"))
    print("[ok] assembled:", res["dur_str"], f'{res["probe"]["w"]}x{res["probe"]["h"]}', f'I={lo["lufs"]} LUFS',
          f"| srt cues={cues}", flush=True)

    # --- search helpers on an archive with no transcripts must not crash ------------------
    assert br.search_transcripts("smoke") == []
    print("[ok] search on empty archive", flush=True)

    # --- GUI boots offscreen ---------------------------------------------------------------
    from PySide6.QtWidgets import QApplication
    import main as m
    app = QApplication.instance() or QApplication([])
    w = m.MainWindow()
    nav = [w.nav.item(i).text().strip() for i in range(w.nav.count())]
    assert nav[0] == "Import & Download" and len(nav) == 6, f"unexpected nav: {nav}"
    w.close()
    print("[ok] GUI offscreen; nav:", " | ".join(nav), flush=True)
    print("SMOKE OK")
    return 0


if __name__ == "__main__":
    try:
        rc = main()
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        print("SMOKE FAILED:", e)
        rc = 1
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
    sys.exit(rc)
