"""Tests for extra-sfx without the network: licences, names, uisfx, the job catalog.

Run: python3 -m unittest discover -s .claude/skills/extra-sfx/tests -v
"""
import importlib.util
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("extra_sfx", HERE / "extra_sfx.py")
xs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(xs)
HAS_FFMPEG = shutil.which("ffmpeg") is not None


def tone(path: Path, seconds: float = 1.0) -> None:
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    f"sine=frequency=900:duration={seconds}:sample_rate=44100", str(path)], check=True)


class NameAndLicenceTests(unittest.TestCase):
    def test_names(self):
        self.assertEqual(xs.sound_id("Deep Whoosh"), "x-deep-whoosh")
        self.assertEqual(xs.sound_id("x-pop"), "x-pop")
        for bad in ["", "вжух", "a" * 60]:
            with self.assertRaises(xs.ExtraError):
                xs.sound_id(bad)

    def test_only_free_licences_and_by_on_request(self):
        self.assertEqual(xs.allowed(False), {"cc0", "pdm"})
        self.assertEqual(xs.allowed(True), {"cc0", "pdm", "by"})
        for lic in ["by-nc", "by-nd", "by-sa", "by-nc-sa", "sampling+"]:
            self.assertNotIn(lic, xs.allowed(True))

    def test_openverse_add_refuses_licences_before_downloading(self):
        meta = {"license": "by-nc", "url": "https://example.org/a.mp3"}
        with mock.patch.object(xs, "_json", return_value=meta), mock.patch.object(xs, "_get") as get:
            with self.assertRaisesRegex(xs.ExtraError, "not taken"):
                xs.openverse_add("x-a", "eab8a6e2-0ac8-4615-9e0d-ebde30523783", True, 0, 1, "normal", False)
            meta["license"] = "by"
            with self.assertRaisesRegex(xs.ExtraError, "--allow-by"):
                xs.openverse_add("x-a", "eab8a6e2-0ac8-4615-9e0d-ebde30523783", False, 0, 1, "normal", False)
            get.assert_not_called()
        with self.assertRaisesRegex(xs.ExtraError, "id looks like"):
            xs.openverse_add("x-a", "../../etc", False, 0, 1, "normal", False)

    def test_search_filters_licence_and_length(self):
        results = {"results": [
            {"id": "1", "license": "cc0", "url": "u", "duration": 800},
            {"id": "2", "license": "by-nc", "url": "u", "duration": 800},
            {"id": "3", "license": "cc0", "url": "u", "duration": 60000},
            {"id": "4", "license": "by", "url": "u", "duration": 500}]}
        with mock.patch.object(xs, "_json", return_value=results) as get:
            self.assertEqual([r["id"] for r in xs.openverse_search("whoosh", False, 10, 10)], ["1"])
            self.assertIn("license=cc0%2Cpdm", get.call_args[0][0])
            self.assertIn("page_size=20", get.call_args[0][0])  # the anonymous limit
            self.assertEqual([r["id"] for r in xs.openverse_search("whoosh", True, 10, 10)], ["1", "4"])


@unittest.skipUnless(HAS_FFMPEG, "ffmpeg is required")
class JobCatalogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.t = Path(self.tmp.name)
        self.env = mock.patch.dict(os.environ, {"REEL_SFX_EXTRA": str(self.t / "extra")})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_openverse_by_records_credit_and_library_resolves_it(self):
        meta = {"license": "by", "license_version": "4.0", "title": "Swoosh", "creator": "Ann",
                "url": "https://example.org/a.wav", "filetype": "wav",
                "foreign_landing_url": "https://freesound.org/people/Ann/sounds/1"}
        tone(self.t / "a.wav", 3)
        with mock.patch.object(xs, "_json", return_value=meta), \
                mock.patch.object(xs, "_get", return_value=(self.t / "a.wav").read_bytes()):
            entry = xs.openverse_add("x-swoosh", "eab8a6e2-0ac8-4615-9e0d-ebde30523783", True, 0, 1.5, "quiet", False)
            with self.assertRaisesRegex(xs.ExtraError, "already"):
                xs.openverse_add("x-swoosh", "eab8a6e2-0ac8-4615-9e0d-ebde30523783", True, 0, 1.5, "quiet", False)
        self.assertTrue(entry["attribution_required"])
        self.assertIn("Ann", entry["attribution"])
        self.assertIn("CC BY 4.0", entry["attribution"])
        self.assertAlmostEqual(entry["seconds"], 1.5, delta=0.03)
        ev = xs.sfxlib.resolve_events([{"sound": "x-swoosh", "at": 1}], 10, extra=self.t / "extra")
        self.assertEqual((ev[0]["db"], ev[0]["credit"]), (-25, entry["attribution"]))

    def test_uisfx_add_and_remove(self):
        ui = self.t / "uisfx"
        (ui / "sounds" / "soft").mkdir(parents=True)
        tone(ui / "sounds" / "soft" / "check.mp3", 0.4)
        with mock.patch.object(xs, "UISFX_DIR", ui):
            self.assertEqual(xs.uisfx_list(None), ["soft/check"])
            entry = xs.uisfx_add("x-check", "soft/check", 0, 1, "normal", False)
            for bad in ["soft/none", "../x", "soft"]:
                with self.assertRaises(xs.ExtraError):
                    xs.uisfx_add("x-other", bad, 0, 1, "normal", False)
        self.assertEqual((entry["license"], entry["attribution_required"]), ("CC0-1.0", False))
        self.assertTrue((self.t / "extra" / "x-check.wav").is_file())
        data = json.loads((self.t / "extra" / "catalog.json").read_text(encoding="utf-8"))
        self.assertEqual([s["id"] for s in data["sounds"]], ["x-check"])

    def test_limits(self):
        tone(self.t / "a.wav")
        for kwargs, expect in [({"max_seconds": 9}, "max-seconds"), ({"level": "loud"}, "level")]:
            entry = {"id": "x-a", "source": "t", "license": "cc0", "level": kwargs.get("level", "normal")}
            with self.assertRaisesRegex(xs.ExtraError, expect):
                xs.record(self.t / "extra", self.t / "a.wav", entry, 0, kwargs.get("max_seconds", 1), False)


if __name__ == "__main__":
    unittest.main()
