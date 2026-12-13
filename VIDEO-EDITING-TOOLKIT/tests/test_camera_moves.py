"""Camera moves on zoom events (M5): push, pull, jerk, pan and an anchor point.

The render tests draw one red dot on a white frame and check where it lands after the move,
so they prove the anchor really stays put (and that a plain centre zoom stays centred)."""
from __future__ import annotations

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
spec = importlib.util.spec_from_file_location("video_toolkit", SCRIPT)
vt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vt)
_look_spec = importlib.util.spec_from_file_location("look_for_camera_tests", ROOT / "v2" / "look.py")
look = importlib.util.module_from_spec(_look_spec)
_look_spec.loader.exec_module(look)

W, H = 1080, 1920
HAS_FFMPEG = shutil.which("ffmpeg") is not None


class TimelineTests(unittest.TestCase):
    def test_plain_zoom_has_no_camera_and_keeps_old_filter(self):
        timeline = vt.make_timeline(4.0, [], [{"start": 1, "end": 2, "zoom": 1.1}])
        self.assertTrue(all("camera" not in seg for seg in timeline))
        self.assertEqual(vt.camera_filter(timeline[1], W, H),
                         "scale=ceil(iw*1.1000/2)*2:ceil(ih*1.1000/2)*2,crop=1080:1920")

    def test_move_is_carried_to_every_piece_after_a_cut(self):
        event = {"start": 1, "end": 3, "zoom": 1.2, "move": "push", "anchor": {"x": 0.2, "y": 0.3}}
        timeline = vt.make_timeline(4.0, [{"start": 1.8, "end": 2.2}], [event])
        moved = [seg for seg in timeline if "camera" in seg]
        self.assertEqual(len(moved), 2)
        for seg in moved:
            self.assertEqual(seg["camera"]["start"], 1)
            self.assertEqual(seg["camera"]["end"], 3)
        # the second piece starts 1.2 s into the move, so its expression starts there
        self.assertIn("(t+1.200)", vt.camera_filter(moved[1], W, H))

    def test_bad_moves_are_refused(self):
        bad = [
            {"move": "spin"},
            {"move": "push", "zoom": 1.02},
            {"move": "pan", "anchor": {"x": 1, "y": 0.5}},
            {"move": "pan", "from_anchor": {"x": 0, "y": 0.5}, "anchor": {"x": 1, "y": 0.5}, "zoom": 1.0},
            {"move": "push", "from_anchor": {"x": 0, "y": 0}},
            {"anchor": {"x": 1.2, "y": 0.5}},
            {"anchor": {"x": 0.5}},
            {"move": "jerk", "start": 1.0, "end": 1.3},
        ]
        for extra in bad:
            event = {"start": 1, "end": 3, "zoom": 1.2, **extra}
            with self.subTest(extra=extra), self.assertRaises(vt.ToolkitError):
                vt.make_timeline(4.0, [], [event])

    def test_schema_lists_the_same_moves(self):
        schema = json.loads((ROOT / "schemas" / "edit-plan.schema.json").read_text(encoding="utf-8"))
        props = schema["properties"]["zoom_events"]["items"]["properties"]
        self.assertEqual(set(props["move"]["enum"]), vt.CAMERA_MOVES)
        self.assertIn("anchor", props)
        self.assertIn("from_anchor", props)


def _red_centre(frame: bytes, width: int, height: int) -> tuple[float, float]:
    xs, ys = [], []
    for i in range(0, len(frame), 3):
        r, g, b = frame[i], frame[i + 1], frame[i + 2]
        if r > 180 and g < 90 and b < 90:
            p = i // 3
            xs.append(p % width)
            ys.append(p // width)
    if not xs:
        raise AssertionError("red dot not found")
    return sum(xs) / len(xs), sum(ys) / len(ys)


@unittest.skipUnless(HAS_FFMPEG, "ffmpeg is not installed")
class RenderTests(unittest.TestCase):
    SMALL = (108, 192)   # frames are read back at 1/10 size

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="camera-moves-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def _source(self, dot: tuple[float, float]) -> Path:
        source = self.tmp / "source.mp4"
        x, y = int(dot[0] * W) - 30, int(dot[1] * H) - 30
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                        "-f", "lavfi", "-i", f"color=white:s={W}x{H}:r=30:d=3",
                        "-f", "lavfi", "-i", "sine=f=300:d=3",
                        "-vf", f"drawbox=x={x}:y={y}:w=60:h=60:color=red:t=fill",
                        "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(source)], check=True)
        return source

    def _frame(self, video: Path, at: float) -> bytes:
        w, h = self.SMALL
        return subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", f"{at}", "-i", str(video),
                               "-frames:v", "1", "-vf", f"scale={w}:{h}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                              check=True, capture_output=True).stdout

    def _render(self, source: Path, zoom_events: list[dict]) -> Path:
        approval = self.tmp / "approval.json"
        subprocess.run([sys.executable, str(SCRIPT), "approve", "--source", str(source), "--no-subtitles",
                        "--approval", str(approval), "--confirm-user-approval"], check=True, capture_output=True)
        plan = self.tmp / "plan.json"
        plan.write_text(json.dumps({"version": 1, "fps": 30, "cuts": [], "zoom_events": zoom_events,
                                    "titles": [], "sfx": []}), encoding="utf-8")
        out = self.tmp / "out.mp4"
        subprocess.run([sys.executable, str(SCRIPT), "render", "--input", str(source), "--plan", str(plan),
                        "--approval", str(approval), "--output", str(out)], check=True, capture_output=True)
        return out

    def test_push_keeps_the_anchor_in_place(self):
        source = self._source((0.2, 0.3))
        out = self._render(source, [{"start": 0.5, "end": 2.0, "zoom": 1.25, "move": "push",
                                     "anchor": {"x": 0.2, "y": 0.3}}])
        w, h = self.SMALL
        start, end = self._frame(out, 0.2), self._frame(out, 1.95)   # before and at the end of the push
        x, y = _red_centre(end, w, h)
        self.assertAlmostEqual(x, 0.2 * w, delta=1.5)
        self.assertAlmostEqual(y, 0.3 * h, delta=1.5)
        red = lambda frame: sum(1 for i in range(0, len(frame), 3) if frame[i + 1] < 90)  # noqa: E731
        self.assertGreater(red(end), red(start) * 1.3)   # the dot really grew

    def test_pan_travels_from_one_side_to_the_other(self):
        source = self._source((0.5, 0.5))
        out = self._render(source, [{"start": 0.2, "end": 2.8, "zoom": 1.2, "move": "pan",
                                     "from_anchor": {"x": 0.0, "y": 0.5}, "anchor": {"x": 1.0, "y": 0.5}}])
        w, h = self.SMALL
        x_start, _ = _red_centre(self._frame(out, 0.25), w, h)
        x_end, _ = _red_centre(self._frame(out, 2.75), w, h)
        # looking at the left edge the dot sits right of centre, at the right edge left of it
        self.assertGreater(x_start, 0.5 * w + 5)
        self.assertLess(x_end, 0.5 * w - 5)

    def test_v2_smooth_zoom_stays_centred(self):
        source = self._source((0.5, 0.5))
        out = self.tmp / "v2.mp4"
        expr = look.smooth_zoom_expr([(1.0, 3.0, 1.2)])   # starts at 1.0, as most reels do
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(source),
                        "-vf", look.zoom_filter(expr), "-an", str(out)], check=True)
        w, h = self.SMALL
        x, y = _red_centre(self._frame(out, 2.5), w, h)
        self.assertAlmostEqual(x, 0.5 * w, delta=1.5)
        self.assertAlmostEqual(y, 0.5 * h, delta=1.5)


if __name__ == "__main__":
    unittest.main()
