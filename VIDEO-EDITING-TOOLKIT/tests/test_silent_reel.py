"""silent_reel: a reel without a voice (photos, video pieces, on-screen text).

Synthetic media only: every picture and clip is generated with FFmpeg lavfi sources.
"""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import silent_reel as sr  # noqa: E402

HAS_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None


def plan(**over):
    rows = [{"file": "a.jpg", "seconds": 2.5, "text": "5 фраз, щоб замовити каву англійською"},
            {"file": "c.mp4", "clip_in": 2, "seconds": 3, "text": "Can I get a flat white?", "transition": "crossfade"},
            {"file": "b.png", "seconds": 2, "text": "Збережи", "transition": "dip_black"}]
    return {"fps": 30, "rows": rows, **over}


def probe(_path):
    return {"duration_seconds": 8.0}


class PlanTests(unittest.TestCase):
    def test_timeline_and_page_table(self):
        norm = sr.normalise(plan(), probe=probe)
        self.assertEqual(norm["duration"], 7.5)
        self.assertEqual([r["start"] for r in norm["rows"]], [0, 2.5, 5.5])
        self.assertEqual(norm["rows"][0]["transition"]["type"], "cut")  # nothing comes before the first row
        page = sr.page_table(norm)
        self.assertEqual(page["kind"], "silent")
        self.assertEqual([r["media"] for r in page["rows"]], ["фото 1", "відео 1", "фото 2"])
        self.assertEqual(page["rows"][1]["part"], "0:02–0:05")
        self.assertEqual(page["rows"][1]["transition"], "перетікання")
        self.assertEqual(page["key"], sr.table_key(norm))

    def test_any_change_needs_new_approval(self):
        norm = sr.normalise(plan(), probe=probe)
        approval = sr.approval_record(norm, sr.table_key(norm))
        sr.check_lock(norm, approval)
        changed = plan()
        changed["rows"][2]["text"] = "Збережи цей ролик"
        norm2 = sr.normalise(changed, probe=probe)
        with self.assertRaises(sr.SilentReelError):
            sr.check_lock(norm2, approval)
        with self.assertRaises(sr.SilentReelError):
            sr.approval_record(norm2, approval["table_key"])
        with self.assertRaises(sr.SilentReelError):
            sr.check_lock(norm, {"status": "proposed"})

    def test_rejects_bad_rows(self):
        bad = plan()
        bad["rows"][0]["text"] = "дуже " * 20
        with self.assertRaisesRegex(sr.SilentReelError, "lines"):
            sr.normalise(bad, probe=probe)
        bad = plan()
        bad["rows"][1]["clip_in"] = 6
        with self.assertRaisesRegex(sr.SilentReelError, "clip is"):
            sr.normalise(bad, probe=probe)
        bad = plan()
        bad["rows"][1]["clip_in"] = 0
        with self.assertRaisesRegex(sr.SilentReelError, "before"):
            sr.normalise(bad, probe=probe)
        bad = plan()
        bad["rows"][0]["seconds"] = 0.2
        with self.assertRaises(sr.SilentReelError):
            sr.normalise(bad, probe=probe)
        bad = plan()
        bad["rows"][0]["file"] = "a.pdf"
        with self.assertRaises(sr.SilentReelError):
            sr.normalise(bad, probe=probe)

    def test_text_sits_in_lower_zone_and_is_escaped(self):
        p = plan()
        p["rows"][2]["text"] = r"Збережи {\b1} це"
        doc = sr.ass_document(sr.normalise(p, probe=probe), {"font": "Montserrat"})
        self.assertIn(",Montserrat,66,", doc)
        self.assertIn(",2,80,80,540,1", doc)  # bottom-centred, last line ends at y 1380
        self.assertNotIn(r"{\b1}", doc)
        self.assertIn(r"5 фраз, щоб замовити\Nкаву англійською", doc)

    def test_no_audio_unless_asked(self):
        norm = sr.normalise(plan(), probe=probe)
        cmd = sr.build_command(norm, Path("t.ass"), Path("o.mp4"))
        self.assertIn("-an", cmd)
        self.assertNotIn("anullsrc=r=48000:cl=stereo", cmd)
        cmd = sr.build_command(norm, Path("t.ass"), Path("o.mp4"), silent_track=True)
        self.assertIn("anullsrc=r=48000:cl=stereo", cmd)


@unittest.skipUnless(HAS_FFMPEG, "ffmpeg not installed")
class RenderTests(unittest.TestCase):
    def test_render_preview(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            run = lambda *a: subprocess.run(["ffmpeg", "-loglevel", "error", "-y", *a], check=True)
            run("-f", "lavfi", "-i", "color=c=0x8a6f5a:s=600x800", "-frames:v", "1", str(d / "a.jpg"))
            run("-f", "lavfi", "-i", "color=c=0x3d5a6e:s=500x500", "-frames:v", "1", str(d / "b.png"))
            run("-f", "lavfi", "-i", "testsrc2=s=640x360:d=8:r=30", "-pix_fmt", "yuv420p", str(d / "c.mp4"))
            norm = sr.normalise(plan(), probe=sr.probe, base=d)
            approval = sr.approval_record(norm, sr.table_key(norm))
            result = sr.render(norm, approval, d / "out.mp4", preview=True, brand={"font": "DejaVu Sans"})
            self.assertTrue(result["qc_pass"], result)
            self.assertEqual(result["qc"]["audio"], "none")


if __name__ == "__main__":
    unittest.main()
