"""M8 animated graphics on Remotion: plan checks always, a real render when Node + Remotion are installed."""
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

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "video_toolkit.py"
spec = importlib.util.spec_from_file_location("motion_graphics_for_tests", ROOT / "scripts" / "motion_graphics.py")
mg = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mg)


def item(**over):
    base = {"type": "counter", "start": 1.0, "end": 3.0, "params": {"from": 0, "to": 120, "suffix": "+", "label": "учнів"}}
    base.update(over)
    return base


class ValidationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="m8v-")
        self.addCleanup(tmp.cleanup)
        self.picture = Path(tmp.name) / "screen.png"
        self.picture.write_bytes(b"not decoded during the check")

    def test_good_items_of_every_type(self):
        good = [
            item(type="words", params={"text": "Три кроки до мети", "accent_word": "мети"}),
            item(type="marker", start=3.5, end=5.0, params={"text": "Говоріть щодня"}),
            item(start=5.5, end=7.0),
            item(type="chart", start=7.5, end=10.0, params={"values": [1, 2.5, 4], "labels": ["A", "B", "C"]}),
            item(type="cards", start=10.5, end=13.0, params={"items": ["Слухай", "Говори"]}, style={"font": "Golos Text", "plate": "#1A1A1A"}),
            item(type="glass", start=13.5, end=15.0, params={"text": "Ґрунтовно"}),
            item(type="orbit", start=15.5, end=18.0, params={"items": ["CAE", {"image": str(self.picture), "text": "Клуб"},
                                                                       {"image": str(self.picture)}],
                                                                   "path": {"tilt": -30, "roll": 20, "width": "wide",
                                                                            "speed": "slow", "direction": "right"}}),
            item(type="phone", start=18.5, end=20.0, params={"image": str(self.picture), "frame": "deep_blue"}),
        ]
        checked = mg.validate(good, 21.0)
        self.assertEqual([c["type"] for c in checked], list(mg.TYPES))
        self.assertEqual(checked[4]["style"]["font"], "Golos Text")
        self.assertEqual(checked[0]["style"]["font"], mg.DEFAULT_STYLE["font"])

    def test_refusals(self):
        bad = [
            [item(type="explode")],
            [item(start=0, end=0.5)],                               # too short
            [item(start=0, end=9.5)],                               # too long
            [item(end=20.0)],                                       # past the end
            [item(), item(start=2.0, end=4.0)],                     # overlap
            [item(params={"from": 5, "to": 5})],
            [item(params={"from": "0", "to": 10})],                 # numbers are numbers
            [item(type="words", params={"text": "Привіт", "accent_word": "світ"})],
            [item(type="words", params={"text": "x" * 61})],
            [item(type="chart", params={"values": [1, 2], "labels": ["A"]})],
            [item(type="chart", params={"values": [1, -2], "labels": ["A", "B"]})],
            [item(type="cards", params={"items": ["одна"]})],
            [item(style={"font": "Comic Sans MS"})],
            [item(style={"accent": "red;background:url(x)"})],
            [item(style={"script": "alert(1)"})],
            [item(params={"from": 0, "to": 1, "html": "<b>"})],
            [item(position="left")],
            [item(type="glass", params={"text": "x" * 17})],
            [item(type="glass", params={"text": "два\nрядки"})],
            [item(type="orbit", params={"items": ["A", "B"]})],
            [item(type="orbit", params={"items": ["A", "B", "x" * 15]})],
            [item(type="phone", params={"image": "/no/such/file.png"})],
            [item(type="orbit", params={"items": ["A", "B", {"image": "/no/such/photo.jpg"}]})],
            [item(type="orbit", params={"items": ["A", "B", "C"], "path": {"tilt": 80}})],
            [item(type="orbit", params={"items": ["A", "B", "C"], "path": {"speed": "warp"}})],
            [item(type="orbit", params={"items": ["A", "B", "C"], "path": {"loop": True}})],
            [item(type="orbit", params={"items": ["A", "B", {"image": str(self.picture), "link": "x"}]})],
            [item(type="phone", params={"image": str(self.picture), "frame": "gold"})],
            [item(type="phone", params={"image": str(self.picture.with_suffix(".gif"))})],
        ]
        for graphics in bad:
            with self.subTest(graphics=graphics), self.assertRaises(mg.GraphicsError):
                mg.validate(graphics, 15.0)

    def test_overlay_parts_chain_in_order(self):
        checked = mg.validate([item(), item(start=4.0, end=6.0)], 10.0)
        parts, label = mg.overlay_parts(checked, 3, "vcat")
        self.assertEqual(label, "vgfx1main")
        self.assertIn("[3:v]", parts[0]); self.assertIn("+1.000/TB", parts[0])
        self.assertIn("[4:v]", parts[2]); self.assertIn("[vgfx0main]", parts[3])

    def test_orbit_puts_the_person_between_its_two_layers(self):
        checked = mg.validate([item(type="orbit", params={"items": ["A", "B", "C"]}),
                               item(type="glass", start=4.0, end=6.0, behind_person=True, params={"text": "Скло"})], 10.0)
        self.assertEqual([mg.layers(c) for c in checked], [("back", "front"), ("main",)])
        parts, label = mg.overlay_parts(checked, 5, "vmain", "vperson")
        text = ";".join(parts)
        self.assertIn("[vperson]split=2[gperson0][gperson1]", text)
        order = [text.index(x) for x in ("[5:v]", "[gperson0]overlay", "[6:v]", "[7:v]", "[gperson1]overlay")]
        self.assertEqual(order, sorted(order))   # back cards, speaker, front cards; then glass, speaker on top
        self.assertEqual(label, "vgfxp1")
        with self.assertRaises(mg.GraphicsError):
            mg.overlay_parts(checked[:1], 5, "vmain")   # an orbit needs the person matte

    def test_schema_lists_the_same_types(self):
        schema = json.loads((ROOT / "schemas" / "edit-plan.schema.json").read_text(encoding="utf-8"))
        self.assertEqual(tuple(schema["properties"]["graphics"]["items"]["properties"]["type"]["enum"]), mg.TYPES)


@unittest.skipUnless(shutil.which("ffmpeg") and mg.ready() is None, "Node/Remotion not installed (npm ci in motion-remotion)")
class RenderTests(unittest.TestCase):
    def test_counter_shows_up_inside_its_window_only(self):
        with tempfile.TemporaryDirectory(prefix="m8-") as name:
            tmp = Path(name)
            source = tmp / "s.mp4"
            subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                            "color=0x203040:s=1080x1920:r=30:d=4", "-f", "lavfi", "-i", "sine=d=4", "-shortest",
                            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(source)], check=True)
            approval = tmp / "a.json"
            subprocess.run([sys.executable, str(SCRIPT), "approve", "--source", str(source), "--no-subtitles",
                            "--approval", str(approval), "--confirm-user-approval"], check=True, capture_output=True)
            plan = tmp / "p.json"
            plan.write_text(json.dumps({"version": 1, "fps": 30, "cuts": [], "zoom_events": [], "titles": [], "sfx": [],
                                        "graphics": [item(params={"from": 0, "to": 99, "label": "тест"},
                                                          style={"accent": "#FFC83D"})]}), encoding="utf-8")
            out = tmp / "o.mp4"
            res = subprocess.run([sys.executable, str(SCRIPT), "render", "--input", str(source), "--plan", str(plan),
                                  "--approval", str(approval), "--output", str(out)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr[-1500:])
            self.assertIn("Graphic: Лічильник 1.00–3.00s", res.stdout)

            def bright(at):   # share of bright-yellow pixels in the frame (the accent number)
                raw = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", str(at), "-i", str(out),
                                      "-frames:v", "1", "-vf", "scale=108:192", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                                     check=True, capture_output=True).stdout
                px = [raw[i:i + 3] for i in range(0, len(raw), 3)]
                return sum(1 for r, g, b in px if r > 200 and g > 150 and b < 120) / len(px)
            self.assertEqual(bright(0.5), 0)
            self.assertGreater(bright(2.5), 0.003)
            self.assertEqual(bright(3.5), 0)

    def test_behind_person_keeps_the_person_on_top(self):
        """Synthetic matte: the left half of the frame is «the person». A card graphic behind the person must be
        hidden on the left and visible on the right, and only while it runs."""
        with tempfile.TemporaryDirectory(prefix="m8p-") as name:
            tmp = Path(name)
            source = tmp / "s.mp4"
            subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                            "color=0x30c060:s=1080x1920:r=30:d=4", "-f", "lavfi", "-i", "sine=d=4", "-shortest",
                            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(source)], check=True)
            sha = hashlib.sha256(source.read_bytes()).hexdigest()
            matte_dir = ROOT / "job" / "matte" / f"{sha[:16]}-modnet-matte-v1"
            matte_dir.mkdir(parents=True, exist_ok=True)
            self.addCleanup(shutil.rmtree, matte_dir, ignore_errors=True)
            subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                            "color=black:s=540x960:r=30:d=4", "-vf", "geq=lum='if(lt(X,270),255,0)'",
                            "-c:v", "ffv1", "-pix_fmt", "gray", str(matte_dir / "matte.mkv")], check=True)
            (matte_dir / "matte.json").write_text(json.dumps({"version": 1, "status": "complete", "source_sha256": sha,
                                                              "model": "synthetic", "frames": 120, "file": "matte.mkv"}))
            approval = tmp / "a.json"
            subprocess.run([sys.executable, str(SCRIPT), "approve", "--source", str(source), "--no-subtitles",
                            "--approval", str(approval), "--confirm-user-approval"], check=True, capture_output=True)
            plan = tmp / "p.json"
            card = {"type": "cards", "start": 1.0, "end": 3.0, "position": "top", "behind_person": True,
                    "params": {"items": ["Перша", "Друга"]}, "style": {"plate": "#101010"}}
            plan.write_text(json.dumps({"version": 1, "fps": 30, "cuts": [], "zoom_events": [], "titles": [], "sfx": [],
                                        "graphics": [card]}), encoding="utf-8")
            out = tmp / "o.mp4"
            res = subprocess.run([sys.executable, str(SCRIPT), "render", "--input", str(source), "--plan", str(plan),
                                  "--approval", str(approval), "--output", str(out)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr[-1500:])

            def green(at, x):   # is the source colour showing at (x, top of the first card)?
                raw = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", str(at), "-i", str(out),
                                      "-frames:v", "1", "-vf", f"crop=8:8:{x}:400", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                                     check=True, capture_output=True).stdout
                return raw[1] > 150 and raw[0] < 100
            self.assertTrue(green(2.5, 300))     # the person (left) stays in front of the card
            self.assertFalse(green(2.5, 760))    # the card shows on the right
            self.assertTrue(green(3.6, 760))     # and is gone after its window


    def test_orbit_front_cards_cover_the_person_back_cards_do_not(self):
        """Synthetic matte: the whole frame is «the person». Only the orbit's front cards can show, and only in its window."""
        with tempfile.TemporaryDirectory(prefix="m8o-") as name:
            tmp = Path(name)
            source = tmp / "s.mp4"
            subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                            "color=0x30c060:s=1080x1920:r=30:d=3", "-f", "lavfi", "-i", "sine=d=3", "-shortest",
                            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(source)], check=True)
            sha = hashlib.sha256(source.read_bytes()).hexdigest()
            matte_dir = ROOT / "job" / "matte" / f"{sha[:16]}-modnet-matte-v1"
            matte_dir.mkdir(parents=True, exist_ok=True)
            self.addCleanup(shutil.rmtree, matte_dir, ignore_errors=True)
            subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                            "color=white:s=540x960:r=30:d=3", "-c:v", "ffv1", "-pix_fmt", "gray",
                            str(matte_dir / "matte.mkv")], check=True)
            (matte_dir / "matte.json").write_text(json.dumps({"version": 1, "status": "complete", "source_sha256": sha,
                                                              "model": "synthetic", "frames": 90, "file": "matte.mkv"}))
            approval = tmp / "a.json"
            subprocess.run([sys.executable, str(SCRIPT), "approve", "--source", str(source), "--no-subtitles",
                            "--approval", str(approval), "--confirm-user-approval"], check=True, capture_output=True)
            plan = tmp / "p.json"
            orbit = {"type": "orbit", "start": 0.5, "end": 2.0, "params": {"items": ["A", "B", "C", "D"]},
                     "style": {"plate": "#101010"}}
            plan.write_text(json.dumps({"version": 1, "fps": 30, "cuts": [], "zoom_events": [], "titles": [], "sfx": [],
                                        "graphics": [orbit]}), encoding="utf-8")
            out = tmp / "o.mp4"
            res = subprocess.run([sys.executable, str(SCRIPT), "render", "--input", str(source), "--plan", str(plan),
                                  "--approval", str(approval), "--output", str(out)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr[-1500:])

            def dark(at):   # share of card-plate pixels
                raw = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", str(at), "-i", str(out),
                                      "-frames:v", "1", "-vf", "scale=108:192", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                                     check=True, capture_output=True).stdout
                px = [raw[i:i + 3] for i in range(0, len(raw), 3)]
                return sum(1 for r, g, b in px if r < 60 and g < 60 and b < 60) / len(px)
            self.assertGreater(dark(1.3), 0.005)   # front cards over the person
            self.assertEqual(dark(2.5), 0)


if __name__ == "__main__":
    unittest.main()
