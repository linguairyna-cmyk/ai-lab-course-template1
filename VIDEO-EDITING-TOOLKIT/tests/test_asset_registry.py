"""Tests for the central asset registry (scripts/asset_registry.py). No media files are created in the repository."""
import hashlib
import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
spec = importlib.util.spec_from_file_location("asset_registry", SCRIPTS / "asset_registry.py")
ar = importlib.util.module_from_spec(spec)
sys.modules["asset_registry"] = ar
spec.loader.exec_module(ar)


def entry(**over):
    base = {"id": "font:x", "name": "X", "category": "font", "licence": "OFL-1.1", "source": "https://example.org",
            "files": [], "licence_file": None}
    base.update(over)
    return base


class RealRegistry(unittest.TestCase):
    def test_repository_registry_has_no_fail(self):
        entries = ar.build()
        result = ar.check(entries)
        self.assertEqual(result["fail"], [])
        ids = {e["id"] for e in entries}
        for expected in ("font:montserrat", "sfx:whoosh-fast", "v2-transition:whip", "toolkit-motion:digital-zoom",
                         "v2-transition:slide", "camera:push", "sfx:cc0-click"):
            self.assertIn(expected, ids)

    def test_every_entry_has_the_required_fields(self):
        for e in ar.build():
            for field in ("id", "name", "category", "licence", "source", "availability", "implementation", "files",
                          "dependencies"):
                self.assertIn(field, e, e.get("id"))

    def test_toolkit_motion_counts_match_the_engine(self):
        motion = [e for e in ar.build() if e["id"].startswith("toolkit-motion:")]
        done = [e for e in motion if e["implementation"] == "implemented"]
        self.assertEqual((len(motion), len(done)), (18, 12))


class Checks(unittest.TestCase):
    def test_missing_licence_and_source_fail(self):
        fails = ar.check([entry(licence="", source="")], media=[])["fail"]
        self.assertTrue(any("no licence" in f for f in fails))
        self.assertTrue(any("no source" in f for f in fails))

    def test_repeated_id_fails(self):
        fails = ar.check([entry(), entry()], media=[])["fail"]
        self.assertTrue(any("id repeats" in f for f in fails))

    def test_unknown_category_fails(self):
        self.assertTrue(ar.check([entry(category="music")], media=[])["fail"])

    def test_unregistered_committed_media_fails(self):
        fails = ar.check([entry()], media=["08-VIDEO-STUDIO/new.wav"])["fail"]
        self.assertEqual(fails, ["08-VIDEO-STUDIO/new.wav: committed media file is not in assets/external-assets.json"])

    def test_missing_licence_file_fails(self):
        fails = ar.check([entry(licence_file="/".join(("THIRD-PARTY-NOTICES", "absent-notice.txt")))], media=[])["fail"]
        self.assertTrue(any("licence file" in f for f in fails))

    def test_committed_file_hash_is_checked(self):
        with tempfile.TemporaryDirectory(dir=ar.REPO) as tmp:
            f = Path(tmp) / "a.bin"
            f.write_bytes(b"abc")
            rel = f.relative_to(ar.REPO).as_posix()
            good = hashlib.sha256(b"abc").hexdigest()
            ok = entry(delivery="committed", files=[{"path": rel, "sha256": good}])
            self.assertEqual(ar.check([ok], media=[rel])["fail"], [])
            bad = entry(delivery="committed", files=[{"path": rel, "sha256": "0" * 64}])
            self.assertTrue(any("SHA-256 differs" in x for x in ar.check([bad], media=[rel])["fail"]))
            nohash = entry(delivery="committed", files=[{"path": rel}])
            self.assertTrue(any("no SHA-256" in x for x in ar.check([nohash], media=[rel])["fail"]))
        gone = entry(delivery="committed", files=[{"path": "VIDEO-EDITING-TOOLKIT/nope.woff2", "sha256": "0" * 64}])
        self.assertTrue(any("is missing" in x for x in ar.check([gone], media=[])["fail"]))

    def test_licence_note_is_a_warning(self):
        result = ar.check([entry(licence_note="model card not checked")], media=[])
        self.assertEqual(result["fail"], [])
        self.assertEqual(len(result["warn"]), 1)

    def test_cli_check_exit_code(self):
        self.assertEqual(ar.main(["check"]), 0)
        self.assertEqual(ar.main(["list", "--category", "transition", "--json"]), 0)


    def test_graphics_camera_and_audio_presets_are_registered(self):
        ids = {e["id"] for e in ar.build()}
        for kind in ("words", "glass", "orbit", "phone"):
            self.assertIn(f"graphic:{kind}", ids)
        self.assertIn("camera:push", ids)
        self.assertIn("audio:clean-voice", ids)


if __name__ == "__main__":
    unittest.main()
