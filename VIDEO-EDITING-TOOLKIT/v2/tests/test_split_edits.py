"""J-cut and L-cut: only the picture change moves; the voice, the length and the sync stay those of a plain cut."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
V2 = HERE / "v2_toolkit.py"
V1 = HERE.parent / "scripts" / "video_toolkit.py"
_spec = importlib.util.spec_from_file_location("reel_transitions_split", HERE / "transitions.py")
tr_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tr_mod)

TL = [{"start": 0.0, "end": 4.0}, {"start": 6.0, "end": 9.0}]


class Rules(unittest.TestCase):
    def check(self, item, timeline=TL, source=20.0):
        return tr_mod.validate([item], timeline, source, sum(s["end"] - s["start"] for s in timeline), ValueError)[0]

    def test_windows_and_shown_source(self):
        j, l = self.check({"type": "j-cut", "at": 4.1, "duration": 0.5}), self.check({"type": "l-cut", "at": 4.0})
        self.assertEqual((tr_mod.window(j), tr_mod.split_shown(j)), ((4.0, 4.5), (4.0, 4.5)))
        self.assertEqual((tr_mod.window(l), tr_mod.split_shown(l)), ((3.7, 4.0), (5.7, 6.0)))

    def test_refusals(self):
        for item, timeline, source in (
                ({"type": "j-cut", "at": 4.0, "duration": 0.9}, TL, 20.0),                                            # too long a shift
                ({"type": "j-cut", "at": 3.0}, [{"start": 2.0, "end": 5.0}, {"start": 0.0, "end": 2.0}], 5.0),        # nothing after the old shot
                ({"type": "l-cut", "at": 3.0}, [{"start": 2.0, "end": 5.0}, {"start": 0.0, "end": 2.0}], 5.0),        # nothing before the new one
                ({"type": "j-cut", "at": 4.0, "duration": 0.5},
                 [{"start": 0.0, "end": 4.0}, {"start": 6.0, "end": 6.6}, {"start": 8.0, "end": 9.0}], 20.0)):        # the next piece is too short
            with self.assertRaises(ValueError):
                self.check(item, timeline, source)

    def test_lips_saying_other_words_are_refused(self):
        words = [{"start": 4.1, "end": 4.6, "text": "інше"}, {"start": 6.0, "end": 6.4, "text": "далі"}]
        j, l = self.check({"type": "j-cut", "at": 4.0}), self.check({"type": "l-cut", "at": 4.0})
        self.assertIn("інше", tr_mod.lip_problems([j], words)[0])
        self.assertEqual(tr_mod.lip_problems([l], words), [])
        self.assertEqual(tr_mod.lip_problems([j], words, lambda a, b: 0.0), [])      # the word edge only covers silence
        self.assertEqual(tr_mod.lip_problems([self.check({"type": "j-cut", "at": 4.0, "lips_ok": True})], words), [])
        self.assertTrue(tr_mod.lip_problems([self.check({"type": "j-cut", "at": 4.0, "lips_ok": "так"})], words))


@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg is not installed")
class Renders(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="split-"))
        cls.source = cls.tmp / "s.mp4"
        # red until 3.2 s, blue after; a tone that keeps changing, so any shift of the voice changes the samples;
        # white flash + loud beep together at 1.0 and 5.0 s, away from the cut, to measure sync
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                        "-f", "lavfi", "-i", "color=0xd02020:s=360x640:r=30:d=6.5",
                        "-f", "lavfi", "-i", "aevalsrc='0.05*sin(2*PI*(200+40*t)*t)+0.8*sin(2*PI*1500*t)*(between(t,1,1.1)+between(t,5,5.1))':s=48000:d=6.5",
                        "-vf", "drawbox=c=0x2030d0:t=fill:enable='gte(t,3.2)',"
                               "drawbox=c=white:t=fill:enable='between(t,0.99,1.09)+between(t,4.99,5.09)'",
                        "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(cls.source)], check=True)
        subprocess.run([sys.executable, str(V1), "approve", "--source", str(cls.source), "--no-subtitles",
                        "--approval", str(cls.tmp / "a.json"), "--confirm-user-approval"], check=True, capture_output=True)
        (cls.tmp / "t.json").write_text(json.dumps({"segments": [{"start": 4.0, "end": 5.0, "text": "далі", "words": [
            {"start": 4.0, "end": 4.6, "text": "далі"}]}]}))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def render(self, name, items, transcript=True, **look):
        plan, out = self.tmp / f"{name}.json", self.tmp / f"{name}.mp4"
        plan.write_text(json.dumps({"version": 1, "fps": 30, "cuts": [{"start": 2.8, "end": 3.6, "reason": "pause"}], "zoom_events": [],
                                    "titles": [], "inserts": [], "transitions": items, "look": look}))
        res = subprocess.run([sys.executable, str(V2), "render", "--input", str(self.source), "--plan", str(plan),
                              "--approval", str(self.tmp / "a.json"), "--output", str(out)]
                             + (["--transcript", str(self.tmp / "t.json")] if transcript else []), capture_output=True, text=True)
        return out, res

    def frames(self, video):
        raw = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(video), "-vf", "scale=1:1", "-f", "rawvideo",
                              "-pix_fmt", "rgb24", "-"], check=True, capture_output=True).stdout
        kinds = []
        for i in range(0, len(raw), 3):
            r, g, b = raw[i:i + 3]
            kinds.append("W" if g > 150 else "R" if r > b else "B")
        return "".join(kinds)

    def voice(self, video):
        return subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(video), "-ac", "1", "-ar", "48000",
                               "-f", "s16le", "-"], check=True, capture_output=True).stdout

    def test_only_the_picture_change_moves(self):
        import array
        seen = {}
        for name, items in (("plain", []), ("j", [{"type": "j-cut", "at": 2.8}]), ("l", [{"type": "l-cut", "at": 2.8}]),
                            ("shade", [{"type": "j-cut", "at": 2.8}])):
            out, res = self.render(name, items, **({"shade": "bottom"} if name == "shade" else {}))
            self.assertEqual(res.returncode, 0, res.stderr[-2000:])
            seen[name] = (self.frames(out), self.voice(out))
        change = {k: v[0].index("B") for k, v in seen.items()}
        self.assertEqual({k: change[k] - change["plain"] for k in ("j", "l", "shade")}, {"j": 9, "l": -9, "shade": 9})  # 0.3 s at 30 fps
        for name in ("j", "l"):
            self.assertEqual(len(seen[name][0]), len(seen["plain"][0]))
            self.assertEqual(seen[name][0].count("BR"), 0)                      # no stray frame of the other shot
            self.assertEqual(hashlib.md5(seen[name][1]).digest(), hashlib.md5(seen["plain"][1]).digest())   # voice bit for bit
            # flash and beep still land together, before and after the cut
            pcm = array.array("h", seen[name][1])
            for start, end in ((0.5, 1.5), (3.6, 4.8)):
                flash = seen[name][0].index("W", int(start * 30)) / 30
                a = int(start * 48000)
                beep = next(i for i in range(a, int(end * 48000)) if abs(pcm[i]) > 9000) / 48000
                self.assertLess(abs(flash - beep), 0.05)

    def test_sync_does_not_drift_over_many_cuts(self):
        """A flash and a beep every 1.5 s, twelve cuts between frames: picture and voice stay within half a frame."""
        import array
        import re
        t = self.tmp
        length, n = 20, 12
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                        "-f", "lavfi", "-i", f"color=0x202020:s=360x640:r=30:d={length}",
                        "-f", "lavfi", "-i", f"aevalsrc='0.8*sin(2*PI*1500*t)*lt(mod(t,1.5),0.1)':s=48000:d={length}",
                        "-vf", "drawbox=c=white:t=fill:enable='lt(mod(t+0.001,1.5),0.1)'", "-shortest",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(t / "many.mp4")], check=True)
        subprocess.run([sys.executable, str(V1), "approve", "--source", str(t / "many.mp4"), "--no-subtitles",
                        "--approval", str(t / "many-a.json"), "--confirm-user-approval"], check=True, capture_output=True)
        cuts = [{"start": 1.5 * k + 0.607, "end": round(1.5 * k + 1.013 + 0.011 * (k % 5), 3), "reason": "pause"} for k in range(n)]
        items, removed = [], 0.0
        for k, c in enumerate(cuts):
            items.append({"type": ("j-cut", "l-cut")[k % 2], "at": round(c["start"] - removed, 3)})
            removed += c["end"] - c["start"]
        (t / "many.json").write_text(json.dumps({"version": 1, "fps": 30, "cuts": cuts, "zoom_events": [], "titles": [],
                                                 "inserts": [], "transitions": items}))
        (t / "many-t.json").write_text('{"segments": []}')
        res = subprocess.run([sys.executable, str(V2), "render", "--input", str(t / "many.mp4"), "--plan", str(t / "many.json"),
                              "--approval", str(t / "many-a.json"), "--transcript", str(t / "many-t.json"),
                              "--output", str(t / "many-out.mp4")], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr[-2000:])
        log = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(t / "many-out.mp4"), "-vf",
                              "scale=1:1,signalstats,metadata=print:key=lavfi.signalstats.YAVG:file=-", "-f", "null", "-"],
                             capture_output=True, text=True).stdout
        light = [(float(a), float(b)) for a, b in re.findall(r"pts_time:([\d.]+)\s+lavfi.signalstats.YAVG=([\d.]+)", log)]
        flashes = [at for i, (at, y) in enumerate(light) if y > 150 and (i == 0 or light[i - 1][1] <= 150)]
        beeps, last = [], -10 ** 9
        for i, x in enumerate(array.array("h", self.voice(t / "many-out.mp4"))):
            if abs(x) > 9000:
                if i - last > 9600:
                    beeps.append(i / 48000)
                last = i
        self.assertEqual((len(flashes), len(beeps)), (14, 14))
        self.assertLess(max(abs(f - b) for f, b in zip(flashes, beeps)), 0.02)

    def test_render_refuses_wrong_lips_and_missing_transcript(self):
        words = json.loads((self.tmp / "t.json").read_text())
        words["segments"][0]["words"].append({"start": 2.85, "end": 3.1, "text": "зайве"})
        (self.tmp / "t.json").write_text(json.dumps(words))
        try:
            item = {"type": "j-cut", "at": 2.8}
            out, res = self.render("lips", [item])
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("зайве", res.stderr + res.stdout)
            self.assertFalse(out.exists())
            out, res = self.render("none", [item], transcript=False)
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("--transcript", res.stderr + res.stdout)
            out, res = self.render("ok", [{**item, "lips_ok": True}])
            self.assertEqual(res.returncode, 0, res.stderr[-2000:])
            self.assertIn("lips NOT CHECKED", res.stdout)
        finally:
            words["segments"][0]["words"].pop()
            (self.tmp / "t.json").write_text(json.dumps(words))


if __name__ == "__main__":
    unittest.main()
