"""Tests for scripts/frame_check.py. Pure-logic tests use synthetic byte frames; the media tests make tiny clips
with FFmpeg lavfi in a temp dir (no committed media, no user footage)."""
import importlib.util
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
spec = importlib.util.spec_from_file_location("frame_check", SCRIPTS / "frame_check.py")
fc = importlib.util.module_from_spec(spec)
sys.modules["frame_check"] = fc
spec.loader.exec_module(fc)

SIZE = fc.GRID_W * fc.GRID_H


def flat(v):
    return bytes([v]) * SIZE


class Logic(unittest.TestCase):
    def test_static_runs_split_at_changes(self):
        frames = [flat(50)] * 24 + [flat(120)] * 24          # 6 s still, then a visible change, 6 s still
        runs = fc.static_runs(frames, fps=4)
        self.assertEqual(len(runs), 2)
        self.assertAlmostEqual(runs[0][0], 0.0)
        self.assertGreater(runs[0][1], 5.0)
        self.assertLessEqual(runs[1][1], 12.0)

    def test_constant_small_motion_is_static(self):
        frames = [flat(50 + (i % 2)) for i in range(40)]      # sensor noise only
        self.assertEqual(fc.static_runs(frames, fps=4), [(0.0, 10.0)])

    def test_flash_detected_only_on_big_jump(self):
        frames = [flat(100)] * 4 + [flat(250)] + [flat(100)] * 4
        self.assertEqual(fc.flashes(frames, fps=4), [1.0, 1.25])
        self.assertEqual(fc.flashes([flat(100), flat(120)], fps=4), [])
        self.assertEqual(fc.flashes([flat(0), flat(30)], fps=4), [])     # dark fade-in is not a flash


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg not installed")
class Media(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dir = Path(cls.tmp.name)
        common = ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", "30", "-c:a", "aac", "-shortest", "-y", "-v", "error"]

        def make(name, vin, ain, extra=()):
            out = cls.dir / name
            subprocess.run(["ffmpeg", *vin, *ain, *extra, *common, str(out)], check=True)
            return out
        tone = ["-f", "lavfi", "-i", "sine=f=440:d={d},volume=0.25"]
        cls.zoom_still = cls.dir / "still.png"
        subprocess.run(["ffmpeg", "-f", "lavfi", "-i", "testsrc=s=540x960:r=1:d=1", "-frames:v", "1", "-y", "-v", "error",
                        str(cls.zoom_still)], check=True)
        cls.zoom = make("zoom.mp4", ["-loop", "1", "-i", str(cls.zoom_still)], [a.format(d=6) for a in tone],
                        ["-vf", "zoompan=z='1+0.15*on/180':d=180:s=540x960:fps=30", "-t", "6"])
        cls.static = make("static.mp4", ["-f", "lavfi", "-i", "color=c=0x335577:s=540x960:r=30:d=7"],
                          [a.format(d=7) for a in tone])
        cls.black = make("black.mp4", ["-f", "lavfi", "-i", "testsrc2=s=540x960:r=30:d=2", "-f", "lavfi", "-i",
                                       "color=c=black:s=540x960:r=30:d=1", "-f", "lavfi", "-i", "testsrc2=s=540x960:r=30:d=2"],
                         ["-f", "lavfi", "-i", "sine=f=440:d=5,volume=0.25"],
                         ["-filter_complex", "[0:v][1:v][2:v]concat=n=3:v=1:a=0[v]", "-map", "[v]", "-map", "3:a"])
        cls.loud = make("loud.mp4", ["-f", "lavfi", "-i", "testsrc2=s=540x960:r=30:d=4"],
                        ["-f", "lavfi", "-i", "sine=f=440:d=4,volume=4"])

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_slow_zoom_counts_as_change(self):
        r = fc.analyse(self.zoom)
        self.assertEqual(r["checks"]["static_composition"]["status"], "PASS")
        self.assertEqual(r["checks"]["black_gap"]["status"], "PASS")
        self.assertEqual(r["checks"]["av_duration"]["status"], "PASS")
        self.assertEqual(r["checks"]["frame_rate"]["status"], "PASS")

    def test_static_picture_is_a_warning_not_a_failure(self):
        r = fc.analyse(self.static)
        self.assertEqual(r["checks"]["static_composition"]["status"], "WARN")
        self.assertEqual(r["checks"]["frozen_picture"]["status"], "WARN")
        self.assertNotEqual(r["status"], "FAIL")

    def test_black_gap_inside_fails(self):
        r = fc.analyse(self.black)
        self.assertEqual(r["checks"]["black_gap"]["status"], "FAIL")
        self.assertEqual(r["status"], "FAIL")
        self.assertEqual(fc.main(["--input", str(self.black)]), 1)

    def test_clipping_fails_true_peak(self):
        r = fc.analyse(self.loud)
        self.assertEqual(r["checks"]["true_peak"]["status"], "FAIL")


if __name__ == "__main__":
    unittest.main()
