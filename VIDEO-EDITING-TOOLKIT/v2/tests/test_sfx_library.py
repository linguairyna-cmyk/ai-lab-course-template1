"""Tests for the AI LAB sound library and its rules. Synthetic sounds only; the real archive is not needed."""
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("sfx_library", HERE / "sfx_library.py")
sfx = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sfx)
V2 = HERE / "v2_toolkit.py"
V1 = HERE.parent / "scripts" / "video_toolkit.py"
HAS_FFMPEG = shutil.which("ffmpeg") is not None
CAT = sfx.load_catalog(include_cc0=False)  # the owner's library; the CC0 one is tested below


def stand_in_library(folder: Path, data: bytes = b"x") -> None:
    for s in CAT["sounds"]:
        (folder / f"{s['id']}.wav").write_bytes(data)


class CatalogTests(unittest.TestCase):
    def test_groups_and_sounds_are_consistent(self):
        groups = {g["id"]: g for g in CAT["groups"]}
        self.assertEqual(len(groups), 21)
        ids = [s["id"] for s in CAT["sounds"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(len({s["sha256"] for s in CAT["sounds"]}), len(ids))  # no duplicate files
        for s in CAT["sounds"]:
            self.assertIn(s["group"], groups)
            self.assertRegex(s["id"], r"^[a-z-]+-\d{2}$")
            self.assertRegex(s["sha256"], r"^[0-9a-f]{64}$")
            self.assertGreaterEqual(s["start"], 0)
            self.assertNotIn("..", s["original"])
        for g in CAT["groups"]:
            self.assertIn(g["level"], CAT["levels"])
            self.assertEqual(g["count"], sum(s["group"] == g["id"] for s in CAT["sounds"]))
            self.assertGreater(g["count"], 0)
            self.assertTrue(g["name"] and g["when"])
        self.assertTrue(CAT["source"]["url"].startswith("https://drive.google.com/file/d/"))
        self.assertTrue(all(g["library"] == "own" for g in CAT["groups"]))
        self.assertFalse(CAT["rules"]["background_music"])

    def test_library_is_recorded_in_asset_licences(self):
        text = (HERE.parent / "ASSET-LICENSES.md").read_text(encoding="utf-8")
        self.assertIn("sfx-catalog.json", text)
        for g in CAT["groups"]:
            self.assertIn(f"`{g['id']}`", text)


class CC0CatalogTests(unittest.TestCase):
    """The real CC0 catalog (Kenney packs): pinned, prefixed, recorded in ASSET-LICENSES.md."""

    def setUp(self):
        self.cc0 = sfx.load_cc0_catalog()
        if self.cc0 is None:
            self.skipTest("no v2/sfx-catalog-cc0.json")

    def test_packs_groups_sounds(self):
        cc0, own = self.cc0, CAT
        self.assertEqual(cc0["licence"], "CC0-1.0")
        packs = {p["id"]: p for p in cc0["packs"]}
        self.assertRegex(cc0["archive"]["sha256"], r"^[0-9a-f]{64}$")
        for p in packs.values():
            self.assertTrue(p["page"].startswith("https://kenney.nl/assets/"))
        groups = {g["id"]: g for g in cc0["groups"]}
        self.assertFalse(set(groups) & {g["id"] for g in own["groups"]})
        ids = [s["id"] for s in cc0["sounds"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(len({s["sha256"] for s in cc0["sounds"]}), len(ids))
        for g in groups.values():
            self.assertTrue(g["id"].startswith("cc0-"))
            self.assertIn(g["level"], own["levels"])
            self.assertEqual(g["count"], sum(s["group"] == g["id"] for s in cc0["sounds"]))
            self.assertGreater(g["count"], 0)
            self.assertTrue(g["name"] and g["when"])
        for s in cc0["sounds"]:
            self.assertIn(s["group"], groups)
            self.assertIn(s["pack"], packs)
            self.assertRegex(s["id"], r"^cc0-[a-z-]+-\d{2}$")
            self.assertRegex(s["sha256"], r"^[0-9a-f]{64}$")
            self.assertNotIn("..", s["original"])
            self.assertTrue(s["original"].startswith(f"kenney_{s['pack']}/Audio/"))
        merged = sfx.load_catalog()
        self.assertEqual(len(merged["sounds"]), len(own["sounds"]) + len(ids))
        text = (HERE.parent / "ASSET-LICENSES.md").read_text(encoding="utf-8")
        self.assertIn("sfx-catalog-cc0.json", text)
        for g in groups:
            self.assertIn(f"`{g}`", text)


@unittest.skipUnless(HAS_FFMPEG, "ffmpeg is required")
class CC0SetupTests(unittest.TestCase):
    """A synthetic «Kenney» archive: setup takes it from the packs folder only if its SHA-256 is the pinned one."""

    def setUp(self):
        import hashlib
        import zipfile
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.packs, self.lib, self.cache = root / "packs", root / "lib", root / "cache"
        self.packs.mkdir()
        tone = root / "tone.ogg"
        subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=880:duration=0.4",
                        "-af", "adelay=200,volume=0.3", "-c:a", "libvorbis", str(tone)], check=True)
        data = tone.read_bytes()
        zpath = self.packs / "kenney-cc0.zip"
        with zipfile.ZipFile(zpath, "w") as zf:
            zf.writestr("kenney_test-pack/Audio/tick_001.ogg", data)
            zf.writestr("kenney_test-pack/License.txt", "CC0")
        self.catalog = root / "cc0.json"
        self.catalog.write_text(json.dumps({
            "version": 1, "licence": "CC0-1.0", "author": "test",
            "archive": {"file": zpath.name, "sha256": hashlib.sha256(zpath.read_bytes()).hexdigest()},
            "packs": [{"id": "test-pack", "name": "Test", "page": "https://kenney.nl/assets/test"}],
            "groups": [{"id": "cc0-tick", "name": "тік", "when": "тест", "level": "quiet", "max_seconds": 1.0, "count": 1}],
            "sounds": [{"id": "cc0-tick-01", "group": "cc0-tick", "pack": "test-pack", "original": "kenney_test-pack/Audio/tick_001.ogg",
                        "sha256": hashlib.sha256(data).hexdigest(), "start": 0.2}]}), encoding="utf-8")
        self.old = sfx.CC0_CATALOG
        sfx.CC0_CATALOG = self.catalog

    def tearDown(self):
        sfx.CC0_CATALOG = self.old
        self.tmp.cleanup()

    def test_merge_install_and_resolve(self):
        cat = sfx.load_catalog()
        self.assertEqual(sfx.groups_by_id(cat)["cc0-tick"]["library"], "cc0")
        result = sfx.setup(self.lib, self.cache, only="cc0", packs=self.packs)
        self.assertEqual((result["installed"], result["failed"]), (["cc0-tick-01"], []))
        wav = self.lib / "cc0-tick-01.wav"
        self.assertLess(sfx._media(wav, "x"), 0.6)  # silence before the sound cut
        self.assertAlmostEqual(sfx._peak_db(wav), -1.0, delta=0.3)
        ev = sfx.resolve_events([{"sound": "cc0-tick", "at": 1}], 10, self.lib)
        self.assertEqual((ev[0]["sound"], ev[0]["db"]), ("cc0-tick-01", -25))
        again = sfx.setup(self.lib, self.cache, only="cc0", packs=self.packs)
        self.assertEqual(again["skipped"], ["cc0-tick-01"])

    def test_downloads_by_link_when_not_in_project_files(self):
        zpath = self.packs / "kenney-cc0.zip"
        data = json.loads(self.catalog.read_text(encoding="utf-8"))
        data["archive"]["url"] = "https://drive.google.com/file/d/TEST/view"
        self.catalog.write_text(json.dumps(data), encoding="utf-8")
        moved = self.cache / "orig.zip"
        self.cache.mkdir()
        zpath.rename(moved)
        calls = []
        old = sfx.download_archive
        sfx.download_archive = lambda url, target: (calls.append(url), shutil.copy(moved, target))
        try:
            result = sfx.setup(self.lib, self.cache, only="cc0", packs=self.packs)
            self.assertEqual((result["installed"], calls), (["cc0-tick-01"], ["https://drive.google.com/file/d/TEST/view"]))
            (self.lib / "cc0-tick-01.wav").unlink()
            (self.cache / "kenney-cc0.zip").write_bytes(b"changed on Drive")
            sfx.download_archive = lambda url, target: target.write_bytes(b"changed on Drive")
            self.assertEqual(sfx.setup(self.lib, self.cache, only="cc0", packs=self.packs)["failed"], ["cc0-tick-01"])
        finally:
            sfx.download_archive = old

    def test_changed_pack_or_bad_group_is_refused(self):
        (self.packs / "kenney-cc0.zip").write_bytes(b"not the original")
        result = sfx.setup(self.lib, self.cache, only="cc0", packs=self.packs)
        self.assertEqual(result["failed"], ["cc0-tick-01"])
        self.assertFalse((self.lib / "cc0-tick-01.wav").exists())
        data = json.loads(self.catalog.read_text(encoding="utf-8"))
        data["groups"][0]["id"] = "whoosh-fast"
        self.catalog.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaises(sfx.SfxError):
            sfx.load_catalog()


class ResolveAndRulesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.lib = Path(self.tmp.name)
        stand_in_library(self.lib)

    def tearDown(self):
        self.tmp.cleanup()

    def resolve(self, raw, duration=60):
        return sfx.resolve_events(raw, duration, self.lib)

    def test_group_rotates_variants_and_levels(self):
        ev = self.resolve([{"sound": "whoosh-fast", "at": 9}, {"sound": "whoosh-fast", "at": 3},
                           {"sound": "whoosh-fast", "at": 6, "level": "accent"}])
        self.assertEqual([e["sound"] for e in ev], ["whoosh-fast-01", "whoosh-fast-02", "whoosh-fast-03"])
        self.assertEqual([e["db"] for e in ev], [-20, -14, -20])
        self.assertAlmostEqual(ev[0]["volume"], 0.1, places=3)
        one = self.resolve([{"sound": "chime-02", "at": 1, "db": -26}, {"sound": "keyboard", "at": 5, "length": 1.4}])
        self.assertEqual((one[0]["sound"], one[0]["db"]), ("chime-02", -26))
        self.assertEqual((one[1]["db"], one[1]["length"]), (-30, 1.4))  # keyboard is very quiet by default

    def test_refusals(self):
        bad = [[{"sound": "nope", "at": 1}], [{"sound": "chime", "at": 60}], [{"sound": "chime", "at": -1}],
               [{"sound": "chime", "at": 1, "db": 0}], [{"sound": "chime", "at": 1, "level": "loud"}],
               [{"sound": "chime", "at": "x"}], [{"path": "/tmp/a.wav", "at": 1}], [{"sound": "chime", "at": 1, "vol": 1}],
               [{"sound": "keyboard", "at": 1, "length": 30}], {"sound": "chime"},
               [{"sound": "chime", "at": 0.1 * i} for i in range(81)]]
        for raw in bad:
            with self.assertRaises(sfx.SfxError, msg=str(raw)[:80]):
                self.resolve(raw)
        (self.lib / "glass-01.wav").unlink()
        with self.assertRaisesRegex(sfx.SfxError, "setup"):
            self.resolve([{"sound": "glass", "at": 1}])

    def test_rules(self):
        ok = self.resolve([{"sound": "bass-drop", "at": 0.5}, {"sound": "whoosh-fast", "at": 3.0}, {"sound": "glitch", "at": 6}])
        self.assertEqual(sfx.check_rules(ok), [])
        too_close = sfx.check_rules(self.resolve([{"sound": "chime", "at": 1}, {"sound": "click", "at": 2}]))
        self.assertTrue(any("ближче" in p for p in too_close))
        two_drops = sfx.check_rules(self.resolve([{"sound": "bass-drop", "at": 1}, {"sound": "bass-drop", "at": 10}]))
        self.assertTrue(any("bass-drop" in p for p in two_drops))
        three = sfx.check_rules(self.resolve([{"sound": "glitch", "at": 1}, {"sound": "glass", "at": 5}, {"sound": "glitch", "at": 9}]))
        self.assertTrue(any("glass + glitch" in p for p in three))
        with_fail = sfx.check_rules(self.resolve([{"sound": "glitch", "at": 1}, {"sound": "fail", "at": 5}, {"sound": "glass", "at": 9}]))
        self.assertTrue(any("fail + glass + glitch" in p for p in with_fail))
        same = sfx.check_rules(self.resolve([{"sound": "chime-01", "at": 1}, {"sound": "chime-01", "at": 5}]))
        self.assertTrue(any("двічі підряд" in p for p in same))
        self.assertEqual(sfx.check_rules(self.resolve([{"sound": "clock", "at": 1}, {"sound": "clock", "at": 5}])), [])  # one file
        word = sfx.check_rules(self.resolve([{"sound": "chime", "at": 2.3}]), [(2.0, 2.6, "результат")])
        self.assertTrue(any("результат" in p for p in word))
        self.assertEqual(sfx.check_rules(self.resolve([{"sound": "chime", "at": 2.0}]), [(2.0, 2.6, "результат")]), [])
        approved = self.resolve([{"sound": "chime", "at": 1}, {"sound": "click", "at": 2, "rule_ok": True}])
        self.assertEqual(sfx.check_rules(approved), [])

    def extras(self, sounds, files=True):
        folder = self.lib / "extra"
        folder.mkdir(exist_ok=True)
        (folder / "catalog.json").write_text(json.dumps({"version": 1, "sounds": sounds}), encoding="utf-8")
        if files:
            for s in sounds:
                (folder / f"{s['id']}.wav").write_bytes(b"x")
        return folder

    def test_extra_sounds_by_name_with_licence(self):
        folder = self.extras([
            {"id": "x-swoosh", "source": "openverse", "license": "by", "title": "Swoosh", "creator": "Ann",
             "attribution_required": True, "attribution": "«Swoosh» — Ann, CC BY 4.0", "max_seconds": 1.5},
            {"id": "x-pop", "source": "earshot", "license": "earshot render", "level": "quiet"}])
        ev = sfx.resolve_events([{"sound": "x-swoosh", "at": 5}, {"sound": "x-pop", "at": 1},
                                 {"sound": "chime", "at": 9}], 60, self.lib, folder)
        self.assertEqual([e["sound"] for e in ev], ["x-pop", "x-swoosh", "chime-01"])
        self.assertEqual([e["db"] for e in ev], [-25, -20, -20])
        self.assertEqual(ev[0]["path"], folder / "x-pop.wav")
        self.assertEqual((ev[0]["credit"], ev[1]["credit"]), (None, "«Swoosh» — Ann, CC BY 4.0"))
        self.assertEqual(sfx.check_rules(ev), [])
        self.assertTrue(any("ближче" in p for p in sfx.check_rules(
            sfx.resolve_events([{"sound": "x-pop", "at": 1}, {"sound": "chime", "at": 2}], 60, self.lib, folder))))
        for raw, expect in [([{"sound": "x-none", "at": 1}], "not in"),
                            ([{"sound": "x-swoosh", "at": 1, "length": 3}], "length"),
                            ([{"sound": "x-swoosh", "at": 1, "path": "a.wav"}], "file paths")]:
            with self.assertRaisesRegex(sfx.SfxError, expect):
                sfx.resolve_events(raw, 60, self.lib, folder)
        (folder / "x-pop.wav").unlink()
        with self.assertRaisesRegex(sfx.SfxError, "missing"):
            sfx.resolve_events([{"sound": "x-pop", "at": 1}], 60, self.lib, folder)
        # no catalog, or one without a licence: extras are refused; library sounds never read the catalog
        with self.assertRaisesRegex(sfx.SfxError, "not in"):
            sfx.resolve_events([{"sound": "x-pop", "at": 1}], 60, self.lib, self.lib / "nowhere")
        bad = self.extras([{"id": "x-anon", "source": "web"}])
        with self.assertRaisesRegex(sfx.SfxError, "licence"):
            sfx.resolve_events([{"sound": "x-anon", "at": 1}], 60, self.lib, bad)
        self.assertEqual(len(sfx.resolve_events([{"sound": "chime", "at": 1}], 60, self.lib, bad)), 1)

    def test_suggest_follows_priority_and_gap(self):
        plan = {"inserts": [{"start": 1.2, "end": 2, "mode": "card"}, {"start": 5.0, "end": 6, "mode": "full"},
                            {"start": 12.0, "end": 13, "mode": "card"}],
                "titles": [{"start": 5.5, "end": 7, "text": "Головне"}, {"start": 9.0, "end": 10, "text": "Крок 2"}]}
        draft = sfx.suggest(plan, 20, first_subtitle_at=0.4, spans=[(8.9, 9.4, "крок")])
        self.assertEqual([(d["sound"], d["at"]) for d in draft],
                         [("bass-drop", 0.4), ("whoosh-fast", 4.75), ("frame-click", 8.9), ("click-cyber", 12.0)])
        self.assertEqual(sfx.check_rules(self.resolve(draft)), [])
        self.assertNotIn("bass-drop", [d["sound"] for d in sfx.suggest(plan, 20, first_subtitle_at=4.0)])


@unittest.skipUnless(HAS_FFMPEG, "ffmpeg is required")
class PrepareAndRenderTests(unittest.TestCase):
    def peak(self, path, start=None, length=None):
        cmd = ["ffmpeg", "-hide_banner", "-nostats"] + (["-ss", str(start), "-t", str(length)] if start is not None else [])
        out = subprocess.run(cmd + ["-i", str(path), "-af", "volumedetect", "-f", "null", "-"],
                             capture_output=True, text=True).stderr
        return float(re.search(r"max_volume:\s*(-?[\d.]+) dB", out).group(1))

    def test_prepare_trims_and_normalises(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            # 0.5 s of silence, then a quiet 4 s tone: the silence is cut and the result trimmed to 1.5 s
            subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                            "aevalsrc='if(lt(t,0.5),0,0.2*sin(2*PI*660*t))':d=4.5:s=44100", str(t / "in.wav")], check=True)
            sfx.prepare(t / "in.wav", t / "out.wav", 0.5, 1.5)
            probe = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=sample_rate,channels,codec_name"
                                               ":format=duration", "-of", "json", str(t / "out.wav")],
                                              capture_output=True, text=True, check=True).stdout)
            st = probe["streams"][0]
            self.assertEqual((st["codec_name"], st["sample_rate"], st["channels"]), ("pcm_s16le", "48000", 2))
            self.assertAlmostEqual(float(probe["format"]["duration"]), 1.5, delta=0.02)
            self.assertAlmostEqual(self.peak(t / "out.wav", 0, 0.5), -1.0, delta=0.3)  # sound from the very start
            self.assertLess(self.peak(t / "out.wav", 1.47, 0.03), -12)  # soft fade-out

    def test_v2_render_mixes_library_sounds_and_keeps_voice(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            lib = t / "lib"
            lib.mkdir()
            run = lambda *a: subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *a], check=True)
            run("-f", "lavfi", "-i", "color=c=navy:s=720x1280:r=30:d=8", "-f", "lavfi",
                "-i", "sine=frequency=220:duration=8:sample_rate=48000", "-af", "volume=-20dB",
                "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(t / "source.mp4"))
            run("-f", "lavfi", "-i", "sine=frequency=1500:duration=1:sample_rate=48000", "-ac", "2", "-c:a", "pcm_s16le",
                str(t / "tone.wav"))
            stand_in_library(lib, (t / "tone.wav").read_bytes())
            subs = {"version": 1, "language": "uk", "segments": [
                {"start": 4.0, "end": 5.0, "parts": [{"text": "дуже", "style": "normal"}, {"text": "важливо", "style": "gold"}]}]}
            (t / "subs.json").write_text(json.dumps(subs, ensure_ascii=False), encoding="utf-8")
            subprocess.run([sys.executable, str(V1), "approve", "--source", str(t / "source.mp4"), "--subtitles",
                            str(t / "subs.json"), "--approval", str(t / "approval.json"), "--confirm-user-approval"],
                           check=True, capture_output=True)
            plan = {"version": 1, "fps": 30, "cuts": [], "zoom_events": [], "titles": [], "inserts": [],
                    "look": {"subtitle_preset": "karaoke"},
                    "sfx": [{"sound": "chime", "at": 2.0, "db": -6}, {"sound": "keyboard", "at": 6.0, "length": 0.3, "db": -6}]}
            env = {**os.environ, "REEL_SFX_LIBRARY": str(lib)}
            args = [sys.executable, str(V2), "render", "--input", str(t / "source.mp4"), "--plan", str(t / "plan.json"),
                    "--approval", str(t / "approval.json"), "--subtitles", str(t / "subs.json"), "--output", str(t / "out.mp4")]

            def render(p):
                (t / "plan.json").write_text(json.dumps(p))
                return subprocess.run(args, capture_output=True, text=True, env=env)

            result = render(plan)
            self.assertEqual(result.returncode, 0, result.stderr[-2000:])
            self.assertIn("Sound: 2.00s chime-01 -6 dB", result.stdout)
            self.assertIn("Sound: 6.00s keyboard-01 -6 dB 0.30s", result.stdout)
            voice_before = self.peak(t / "out.mp4", 0.5, 1.0)
            self.assertGreater(self.peak(t / "out.mp4", 2.0, 0.4), voice_before + 6)       # the sound is audible
            self.assertAlmostEqual(self.peak(t / "out.mp4", 3.2, 0.6), voice_before, delta=0.5)  # voice not ducked
            self.assertAlmostEqual(self.peak(t / "out.mp4", 6.5, 0.5), voice_before, delta=0.5)  # length=0.3 cut it
            self.assertAlmostEqual(voice_before, self.peak(t / "source.mp4", 0.5, 1.0), delta=0.6)

            extra = t / "extra"  # an extra sound recorded with a CC BY licence: mixed, and its credit printed
            extra.mkdir()
            shutil.copy(t / "tone.wav", extra / "x-tone.wav")
            (extra / "catalog.json").write_text(json.dumps({"version": 1, "sounds": [
                {"id": "x-tone", "source": "openverse", "license": "by", "attribution_required": True,
                 "attribution": "«Tone» — Ann, CC BY 4.0"}]}), encoding="utf-8")
            env["REEL_SFX_EXTRA"] = str(extra)
            result = render({**plan, "sfx": [{"sound": "x-tone", "at": 2.0, "db": -6}]})
            self.assertEqual(result.returncode, 0, result.stderr[-2000:])
            self.assertIn("Sound: 2.00s x-tone -6 dB", result.stdout)
            self.assertIn("Credit: x-tone: «Tone» — Ann, CC BY 4.0", result.stdout)
            self.assertGreater(self.peak(t / "out.mp4", 2.0, 0.4), voice_before + 6)

            for bad, expect in [
                ({**plan, "sfx": [{"sound": "chime", "at": 2.0}, {"sound": "click", "at": 3.0}]}, "ближче"),
                ({**plan, "sfx": [{"sound": "chime", "at": 4.8}]}, "важливо"),        # inside the emphasised word
                ({**plan, "look": {"subtitle_preset": "karaoke", "sfx": True}}, "not both"),
            ]:
                result = render(bad)
                self.assertNotEqual(result.returncode, 0, expect)
                self.assertIn(expect, result.stderr + result.stdout)


if __name__ == "__main__":
    unittest.main()
