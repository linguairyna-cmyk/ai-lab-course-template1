"""M6 transitions: «Зсув угору» (slide), «Шторка» (wipe), «Розсипання» (pixel).

A red shot is cut to a blue one; frames inside each transition window must show what the
transition promises (both shots stacked, a red/blue split across the edge, the old shot fading)."""
from __future__ import annotations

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
HAS_FFMPEG = shutil.which("ffmpeg") is not None


def rgb_at(video: Path, at: float, x: float, y: float) -> tuple[int, int, int]:
    """Average colour of a small patch at (x, y) as fractions of the 1080x1920 frame."""
    out = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", f"{at}", "-i", str(video),
                          "-frames:v", "1", "-vf", f"crop=40:40:{int(x * 1080) - 20}:{int(y * 1920) - 20},scale=1:1",
                          "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], check=True, capture_output=True).stdout
    return out[0], out[1], out[2]


def is_red(c):
    return c[0] > 150 and c[2] < 100


def is_blue(c):
    return c[2] > 150 and c[0] < 100


@unittest.skipUnless(HAS_FFMPEG, "ffmpeg is not installed")
class NewTransitionRenders(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="m6-"))
        cls.source = cls.tmp / "source.mp4"
        # red 0-3.5 s, blue after; the plan cuts 2.8-3.6, so the cut on the final timeline is at 2.8 s and the
        # old shot has red footage past the cut (dissolve-like transitions read it)
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                        "-f", "lavfi", "-i", "color=0xd02020:s=1080x1920:r=30:d=6",
                        "-f", "lavfi", "-i", "sine=f=300:d=6",
                        "-vf", "drawbox=x=0:y=0:w=1080:h=1920:color=0x2030d0:t=fill:enable='gte(t,3.5)'",
                        "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(cls.source)], check=True)
        cls.approval = cls.tmp / "approval.json"
        subprocess.run([sys.executable, str(V1), "approve", "--source", str(cls.source), "--no-subtitles",
                        "--approval", str(cls.approval), "--confirm-user-approval"], check=True, capture_output=True)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def render(self, kind: str) -> Path:
        plan = self.tmp / f"{kind}.json"
        plan.write_text(json.dumps({"version": 1, "fps": 30, "cuts": [{"start": 2.8, "end": 3.6}], "zoom_events": [],
                                    "titles": [], "inserts": [], "transitions": [{"type": kind, "at": 2.8}]}))
        out = self.tmp / f"{kind}.mp4"
        res = subprocess.run([sys.executable, str(V2), "render", "--input", str(self.source), "--plan", str(plan),
                              "--approval", str(self.approval), "--output", str(out)], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr[-2000:])
        self.assertIn(f"Transition: {kind} at 2.80s", res.stdout)
        return out

    def test_slide_stacks_old_over_new(self):
        out = self.render("slide")
        self.assertTrue(is_red(rgb_at(out, 2.80, 0.5, 0.2)))    # mid-move: old shot still on top
        self.assertTrue(is_blue(rgb_at(out, 2.80, 0.5, 0.8)))   # the new one already below
        self.assertTrue(is_blue(rgb_at(out, 3.2, 0.5, 0.2)))

    def test_wipe_splits_across_the_edge(self):
        out = self.render("wipe")
        self.assertTrue(is_red(rgb_at(out, 2.97, 0.1, 0.5)))    # left of the edge: old shot
        self.assertTrue(is_blue(rgb_at(out, 2.97, 0.9, 0.5)))   # right of it: new shot
        self.assertTrue(is_blue(rgb_at(out, 3.25, 0.1, 0.5)))

    def test_pixel_fades_the_old_shot_away(self):
        out = self.render("pixel")
        self.assertTrue(is_red(rgb_at(out, 2.85, 0.5, 0.5)))
        mid = rgb_at(out, 3.0, 0.5, 0.5)
        self.assertFalse(is_red(mid) or is_blue(mid))           # half way between
        self.assertTrue(is_blue(rgb_at(out, 3.3, 0.5, 0.5)))


if __name__ == "__main__":
    unittest.main()
