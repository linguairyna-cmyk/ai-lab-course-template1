"""Automatic Reels cover (scripts/auto_cover.py): hook title, title placement, fallback without a face."""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

try:
    import cv2  # noqa: F401
    import auto_cover as ac
except ImportError:  # optional dependency (requirements-cover.txt)
    ac = None


@unittest.skipIf(ac is None, "needs opencv-python-headless (requirements-cover.txt)")
class HookTextTests(unittest.TestCase):
    def subs(self, *texts):
        return {"segments": [{"start": i, "end": i + 1, "text": t} for i, t in enumerate(texts)]}

    def test_first_sentence_short_kept(self):
        self.assertEqual(ac.hook_text(self.subs("Три помилки в англійській.", "Далі текст.")), "Три помилки в англійській")

    def test_long_sentence_cut_at_comma(self):
        self.assertEqual(ac.hook_text(self.subs("Чому ви роками вчите англійську, а говорити досі страшно?")),
                         "Чому ви роками вчите англійську")

    def test_long_without_comma_cut_to_seven_words(self):
        text = ac.hook_text(self.subs("один два три чотири п'ять шість сім вісім дев'ять"))
        self.assertEqual(len(text.split()), 7)

    def test_uncertain_brackets_removed_and_question_kept(self):
        self.assertEqual(ac.hook_text(self.subs("Ви знаєте [слово] це?")), "Ви знаєте слово це?")

    def test_no_subtitles(self):
        self.assertEqual(ac.hook_text(None), "")


@unittest.skipIf(ac is None, "needs opencv-python-headless (requirements-cover.txt)")
class PlacementTests(unittest.TestCase):
    def test_band_is_inside_the_4_5_grid_and_below_a_high_face(self):
        top, bottom = ac.title_band({"x": 340, "y": 300, "w": 400, "h": 400})
        self.assertGreaterEqual(top, 300 + 400)
        self.assertLessEqual(bottom, ac.GRID_BOTTOM)
        self.assertGreaterEqual(top, ac.GRID_TOP)

    def test_band_above_a_low_face(self):
        top, bottom = ac.title_band({"x": 340, "y": 1050, "w": 400, "h": 400})
        self.assertGreaterEqual(top, ac.GRID_TOP)
        self.assertLess(bottom, 1050)

    def test_plate_text_is_readable_on_the_accent(self):
        brand = {"font": "Montserrat", "accent": "#FFD23F", "tag_text": "#FFD23F", "plate_text": "#FFFFFF"}
        spec = ac.build_spec(Path("v.mp4"), 1.0, None, "Заголовок", "plate", brand, 100)
        block = spec["texts"][0]
        ratio = ac.cs.contrast_ratio(ac.cs.parse_color(block["color"]), ac.cs.parse_color(block["box"]["color"]))
        self.assertGreaterEqual(ratio, 3)
        self.assertEqual(spec["grid_crop"], "4:5")


@unittest.skipIf(ac is None or not shutil.which("ffmpeg"), "needs OpenCV and FFmpeg")
class SuggestTests(unittest.TestCase):
    def test_no_face_falls_back_to_sharp_frames_and_passes_checks(self):
        with tempfile.TemporaryDirectory() as tmp:
            video = Path(tmp) / "v.mp4"
            subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                            "testsrc2=size=1080x1920:rate=30:duration=4", "-pix_fmt", "yuv420p", str(video)], check=True)
            report = ac.suggest(video, Path(tmp) / "out", text="Тестовий заголовок", style={})
            self.assertFalse(report["face_found"])
            self.assertEqual(len(report["covers"]), 3)
            for cover in report["covers"]:
                self.assertEqual(cover["fail"], 0)
                self.assertTrue(Path(cover["cover"]).is_file())
            saved = json.loads((Path(tmp) / "out" / "auto-cover.json").read_text())
            self.assertEqual(saved["title"], "Тестовий заголовок")


if __name__ == "__main__":
    unittest.main()
