"""Cover → Design canvas (scripts/cover_design.py): the person's own design system only, canvas files in shape."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import cover_design as cd  # noqa: E402

try:
    import cv2  # noqa: F401
except ImportError:
    cv2 = None

DS_TOKENS = {"name": "Учасниця", "color": {"tokens": [
    {"name": "bg", "value": {"light": "#ffffff"}, "usage": "Background"},
    {"name": "coral", "value": {"light": "#ff6f61"}, "usage": "The one accent colour of the brand."}]},
    "type": {"families": {"display": "Rubik, sans-serif", "script": "\"Caveat\", cursive"}}}
KIT_TOKENS = {"status": "approved", "colors": {"accent": "#2266AA"},
              "fonts": {"heading": {"family": "Onest", "weight": 800}, "script": None}}


class BrandTests(unittest.TestCase):
    def test_design_system_artifact_tokens(self):
        b = cd.brand_from_tokens(DS_TOKENS)
        self.assertEqual((b["accent"], b["title_font"], b["script_font"]), ("#ff6f61", "Rubik", "Caveat"))

    def test_carousel_kit_tokens(self):
        b = cd.brand_from_tokens(KIT_TOKENS)
        self.assertEqual((b["accent"], b["title_font"], b["script_font"]), ("#2266AA", "Onest", None))

    def test_no_tokens_is_neutral_never_the_owner_look(self):
        b = cd.brand_from_tokens(None)
        self.assertEqual(b["source"], "neutral")
        self.assertNotIn(b["accent"].lower(), {"#fea613", "#694fa1"})
        self.assertIsNone(b["script_font"])
        self.assertEqual(cd.brand_from_tokens({"status": "draft", "colors": {"accent": "#123456"}})["source"], "neutral")

    def test_key_word_is_longest(self):
        self.assertEqual(cd.key_word("Чому ви роками вчите англійську"), "англійську")


class CanvasTests(unittest.TestCase):
    report = {"title": "Три помилки в англійській", "second_line": "і як їх прибрати",
              "covers": [{"number": 1, "at": 1.0, "frame": {"face": {"x": 340, "y": 300, "w": 400, "h": 400}}}]}

    @unittest.skipIf(cv2 is None, "auto_cover needs OpenCV")
    def test_canvas_files_and_grid_guide(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = cd.write_canvas(self.report, 1, Path(tmp), DS_TOKENS, "/_blob/abc",
                                  ds_title="Учасниця DS", ds_address="https://claude.ai/artifact/XYZ")
            index = json.loads((Path(tmp) / "project" / "canvas.json").read_text())
            board = index["boards"]["Main.dc.html"]
            self.assertEqual((board["w"], board["h"]), (1080, 1920))
            self.assertEqual(board["guides"][0]["margin"], cd.GRID_TOP)
            self.assertEqual(index["designSystems"][0]["namespace"], "ds")   # Cyrillic-only name → safe folder
            html = (Path(tmp) / "project" / "Main.dc.html").read_text()
            self.assertIn('<script src="./support.js"></script>', html)
            self.assertIn("/_blob/abc", html)
            self.assertIn("Caveat", html)
            self.assertIn("#ff6f61", html)
            self.assertNotIn("Montserrat", html)
            self.assertGreaterEqual(out["band"][0], cd.GRID_TOP)
            self.assertLessEqual(out["band"][1], cd.GRID_BOTTOM)

    @unittest.skipIf(cv2 is None, "auto_cover needs OpenCV")
    def test_without_frame_url_a_picture_slot(self):
        with tempfile.TemporaryDirectory() as tmp:
            cd.write_canvas(self.report, 1, Path(tmp), None, None, title="Мій заголовок")
            html = (Path(tmp) / "project" / "Main.dc.html").read_text()
            self.assertIn("data-picture-slot", html)
            self.assertIn("МІЙ ЗАГОЛОВОК", html.replace('<span style="display: inline-block; padding: 0 18px; border: 6px solid #FFD23F; border-radius: 50%; transform: rotate(-2deg)">', "").replace("</span>", ""))
            self.assertNotIn("і як їх прибрати", html)   # own title: no auto second line


if __name__ == "__main__":
    unittest.main()
