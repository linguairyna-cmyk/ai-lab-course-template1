"""AI LAB font library: catalog shape, weight mapping, and the same list on the «Перегляд ролика» page.
No network: downloads are not tested here (setup scripts run them)."""
import importlib.util
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("font_library", ROOT / "VIDEO-EDITING-TOOLKIT/fonts/font_library.py")
fl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fl)
PAGE = ROOT / ".claude/skills/video-studio-v2/assets/reel-ai-studio.html"


class CatalogTests(unittest.TestCase):
    def test_catalog_shape(self):
        cat = fl.catalog()
        keys = [f["key"] for f in cat["fonts"]]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertFalse({"sans", "serif", "script"} & set(keys))       # built-in keys stay free
        for f in cat["fonts"]:
            self.assertIn(f["group"], cat["groups"])
            self.assertEqual(f["licence"], "OFL-1.1")
            self.assertTrue(f["files"] and any(not x["italic"] for x in f["files"]))
            for x in f["files"]:
                self.assertRegex(x["sha256"], r"^[0-9a-f]{64}$")
                self.assertTrue(x["url"].startswith("https://raw.githubusercontent.com/google/fonts/main/ofl/"))
            self.assertTrue(f["instances"])
            for w, name in f["instances"].items():
                self.assertTrue(100 <= int(w) <= 900 and name.startswith(f["family"]))
            self.assertTrue(1.0 <= f.get("size_scale", 1.0) <= 1.4)

    def test_nearest_weight(self):
        caveat = fl.get("caveat")                  # has 400 and 700
        self.assertEqual(fl.nearest_weight(caveat, 300), 400)
        self.assertEqual(fl.nearest_weight(caveat, 600), 700)
        self.assertEqual(fl.instance_name("montserrat", 900), "Montserrat Black")
        self.assertEqual(fl.instance_name("marck", 900), "Marck Script")
        with self.assertRaises(fl.FontLibraryError):
            fl.get("comic-sans")

    def test_tokens_entry_has_local_file(self):
        entry = fl.tokens_entry("lora", 900)
        self.assertEqual((entry["family"], entry["weight"]), ("Lora", 700))
        self.assertTrue(entry["file"].endswith("Lora[wght].ttf"))
        self.assertTrue(str(fl.font_file("lora", italic=True)).endswith("Lora-Italic[wght].ttf"))

    def test_page_matches_catalog(self):
        html = PAGE.read_text(encoding="utf-8")
        page = json.loads(re.search(r"const FONT_LIB = (\{.*?\});\n", html).group(1))
        for f in fl.catalog()["fonts"]:
            self.assertEqual(page[f["key"]], {"family": f["family"], "group": f["group"],
                                              "weights": sorted(int(w) for w in f["instances"]),
                                              "scale": f.get("size_scale", 1)}, f["key"])
            self.assertEqual(html.count(f'<option value="{f["key"]}">'), 2, f["key"])   # style + single word
            self.assertIn("family=" + f["family"].replace(" ", "+"), html)               # preview loads it
            if [int(w) for w in f["instances"]] != [400]:                                 # and the right weights
                self.assertIn("family=" + f["family"].replace(" ", "+") + ":wght@", html, f["key"])
        self.assertEqual(set(page), set(fl.fonts()))


if __name__ == "__main__":
    unittest.main()


class DownloadRetryTests(unittest.TestCase):
    """A damaged transfer is retried; a file that stays wrong is refused. Fake network, no real download."""

    def _run(self, payloads):
        import hashlib
        import io
        import tempfile
        from unittest import mock
        good = b"good font bytes"
        calls = iter(payloads)
        fake = lambda *a, **k: io.BytesIO(next(calls))  # noqa: E731
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(fl.urllib.request, "urlopen", fake), mock.patch.object(fl.time, "sleep"):
            target = Path(d) / "F.ttf"
            try:
                fl._download("https://example.invalid/F.ttf", hashlib.sha256(good).hexdigest(), target)
                return target.read_bytes(), sorted(p.name for p in Path(d).iterdir())
            except fl.FontLibraryError as exc:
                return str(exc), sorted(p.name for p in Path(d).iterdir())

    def test_damaged_then_good_is_installed(self):
        data, files = self._run([b"cut off", b"good font bytes"])
        self.assertEqual(data, b"good font bytes")
        self.assertEqual(files, ["F.ttf"])

    def test_always_wrong_is_refused_and_leaves_nothing(self):
        msg, files = self._run([b"x", b"y", b"z"])
        self.assertIn("SHA-256 does not match", msg)
        self.assertEqual(files, [])
