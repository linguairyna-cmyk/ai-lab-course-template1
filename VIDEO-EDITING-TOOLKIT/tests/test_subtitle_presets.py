"""Subtitle presets A, C–H: approved words only, readable size, inside the Instagram safe zone."""
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import subtitle_presets as sp  # noqa: E402
import video_toolkit as vt  # noqa: E402

SEGMENTS = [
    {"start": 0.0, "end": 4.4, "text": "Ви можете роками відвідувати групові заняття або займатися в дуолінгу,",
     "parts": [{"text": "Ви можете ", "style": "normal"}, {"text": "роками", "style": "gold"},
               {"text": " відвідувати групові заняття або займатися в дуолінгу,", "style": "normal"}]},
    {"start": 4.7, "end": 7.4, "text": "але не бути готовим до співбесіди англійською."},
    {"start": 19.3, "end": 24.2, "text": "Саме тому я створила курс The Offer, де за два місяці я підготую вас до реальних"},
]


def drawn_words(ass: str) -> list[str]:
    words = []
    for line in ass.splitlines():
        if line.startswith("Dialogue: 1,") or line.startswith("Dialogue: 2,"):
            text = re.sub(r"\{[^}]*\}", "", line.split(",,", 1)[1].split(",,", 1)[-1])
            if not text.startswith("m "):
                words.extend(text.split())
    return words


class PresetTests(unittest.TestCase):
    def test_every_preset_renders_inside_safe_zone_at_readable_size(self):
        for key in sp.RENDERERS:
            with self.subTest(preset=key):
                self.assertEqual(sp.preset_check(SEGMENTS, {"preset": key}), [])

    def test_every_screen_sits_in_the_lower_zone_never_on_the_face(self):
        long = [{"start": 0.0, "end": 6.0, "text": "Найважливіше правило підготовки міжнародних співбесід англійською "
                 "мовою полягає в систематичному відпрацюванні відповідей кожного тижня разом"}]
        for key in sp.RENDERERS:
            for segs in (SEGMENTS, long):
                with self.subTest(preset=key, words=len(segs)):
                    doc = sp.Doc("Montserrat")
                    sp.RENDERERS[key](doc, [{"start": x["start"], "end": x["end"], "words": sp.segment_words(x)}
                                            for x in segs], {**sp.PRESETS[key], **sp.brand_of({}), "bottom": sp.BOTTOM})
                    self.assertGreaterEqual(min(b["top"] for b in doc.boxes), sp.LOWER_TOP - 1)
                    self.assertLessEqual(max(b["bottom"] for b in doc.boxes), sp.SAFE_BOTTOM)
                    self.assertEqual(sp.safe_zone_problems(doc.boxes), [])

    def test_size_scale_stays_readable_and_in_zone(self):
        self.assertEqual(sp.size_scale_of({"preset": "a_full", "font_size": 40}), 0.82)   # old tiny size
        self.assertEqual(sp.size_scale_of({"preset": "a_full", "size_scale": 3}), 1.4)
        for key in sp.RENDERERS:
            for scale in (0.82, 1.4):
                with self.subTest(preset=key, scale=scale):
                    self.assertEqual(sp.preset_check(SEGMENTS, {"preset": key, "size_scale": scale}), [])

    def test_look_comes_from_the_persons_design_system(self):
        approved = {"status": "approved", "fonts": {"heading": {"family": "DejaVu Sans"}, "script": {"family": "No Such Font 123"}},
                    "colors": {"accent": "#1e88e5", "accent_text": ""}}
        brand = sp.brand_from_tokens(approved)
        self.assertEqual((brand["font"], brand["accent"], brand["tag_text"]), ("DejaVu Sans", "#1E88E5", "#FFFFFF"))
        self.assertEqual(brand["script_font_missing"], "No Such Font 123")      # not installed: reported, not used
        self.assertNotIn("script_font", brand)
        self.assertEqual(sp.brand_from_tokens({**approved, "status": "draft"}), {})   # only an approved system counts
        self.assertEqual(sp.brand_from_tokens({"status": "approved", "colors": {"accent": "red"}}), {})
        with tempfile.TemporaryDirectory() as tmp:
            tokens = Path(tmp) / "design-tokens.json"
            tokens.write_text(json.dumps(approved), encoding="utf-8")
            found = sp._file_brand(str(tokens), str(Path(tmp) / "no-owner-file.json"))
            self.assertEqual((found["brand_source"], found["font"]), ("design-tokens", "DejaVu Sans"))
            old = os.environ.get("AI_LAB_DESIGN_TOKENS")
            os.environ["AI_LAB_DESIGN_TOKENS"] = str(tokens)
            real_root, sp.REPO_ROOT = sp.REPO_ROOT, Path(tmp)       # no personal video-subtitle-brand.json
            try:
                ass = sp.preset_ass(SEGMENTS, {"preset": "c_word"})
                self.assertIn("\\fnDejaVu Sans", ass)
                self.assertIn(sp.colour("#1E88E5"), ass)
                self.assertNotIn(sp.colour(sp.NEUTRAL_BRAND["accent"]), ass)   # nothing of the neutral look
                self.assertNotIn("Montserrat", ass)
                self.assertEqual(sp.preset_check(SEGMENTS, {"preset": "c_word"})[-1:],
                                 ["font 'No Such Font 123' from the design system is not installed; 'Great Vibes' is used instead"])
            finally:
                sp.REPO_ROOT = real_root
                os.environ.pop("AI_LAB_DESIGN_TOKENS") if old is None else os.environ.update(AI_LAB_DESIGN_TOKENS=old)
        self.assertEqual(sp._file_brand("", ""), {})                 # no files at all: the neutral look
        self.assertEqual(sp.NEUTRAL_BRAND["brand_source"], "neutral")

    def test_no_word_is_invented(self):
        allowed = set()
        for seg in SEGMENTS:
            for w in seg["text"].split():
                bare = sp.PUNCT.sub("", w)
                allowed.update({bare, bare.lower(), bare.upper()})
        for key in sp.RENDERERS:
            ass = sp.preset_ass(SEGMENTS, {"preset": key})
            for w in drawn_words(ass):
                w = w.strip("[]")
                if key == "f_type":   # typed letter by letter: every event is a prefix of approved words
                    continue
                self.assertIn(w, allowed, f"{key}: {w!r}")

    def test_lowercase_no_punctuation_accent_upper(self):
        words = drawn_words(sp.preset_ass(SEGMENTS, {"preset": "a_full"}))
        self.assertIn("РОКАМИ", words)
        self.assertIn("ви", words)           # sentence start lowercased
        self.assertIn("Offer", words)        # proper name keeps its capital
        self.assertFalse(any(re.search(r"[,.?!]", w) for w in words))

    def test_a_full_two_words_two_lines(self):
        ass = sp.preset_ass(SEGMENTS, {"preset": "a_full"})
        for line in ass.splitlines():
            if line.startswith("Dialogue: 1,"):
                text = re.sub(r"\{[^}]*\}", "", line.split(",,", 2)[-1])
                self.assertLessEqual(len(text.split()), 2)

    def test_toolkit_uses_preset_and_maps_words_through_cuts(self):
        data = {"segments": [
            {"start": 0.0, "end": 0.5, "text": "один", "words": [{"start": 0.0, "end": 0.5, "text": " один"}]},
            {"start": 1.5, "end": 2.0, "text": "два", "words": [{"start": 1.5, "end": 2.0, "text": " два"}]}]}
        ass = vt.subtitle_ass(data, {"subtitles": {"preset": "c_word"}}, [{"start": 0.6, "end": 1.4}])
        starts = [l.split(",")[1] for l in ass.splitlines() if l.startswith("Dialogue: 2,")]
        self.assertEqual(starts, ["0:00:00.00", "0:00:00.70"])

    def test_default_style_without_preset_is_unchanged(self):
        ass = vt.subtitle_ass({"segments": [{"start": 0, "end": 1, "text": "Привіт"}]}, {"subtitles": {}}, [])
        self.assertIn("Style: Default,DejaVu Sans", ass)


if __name__ == "__main__":
    unittest.main()
