import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import design_presets  # noqa: E402


class DesignPresetsTest(unittest.TestCase):
    def test_presets_valid(self):
        self.assertEqual(design_presets.check(), [])

    def test_enough_variety(self):
        presets, _ = design_presets.load()
        self.assertGreaterEqual(len(presets), 10)
        self.assertGreaterEqual(len({p["heading"] for p in presets}), 10)

    def test_doc_is_up_to_date(self):
        doc = (ROOT / "03-CAROUSEL-STUDIO" / "DESIGN-PRESETS_UA.md").read_text(encoding="utf-8")
        self.assertEqual(doc.strip(), design_presets.markdown().strip())

    def test_bad_contrast_is_caught(self):
        self.assertLess(design_presets.contrast("#777777", "#808080"), 4.5)


if __name__ == "__main__":
    unittest.main()
