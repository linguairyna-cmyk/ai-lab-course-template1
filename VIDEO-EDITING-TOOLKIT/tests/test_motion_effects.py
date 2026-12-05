"""Tests for Motion Effects V1 (motion_effects.py).

Synthetic media generated at runtime (FFmpeg lavfi testsrc + sine) in a temp dir only;
no private user footage and no committed media files.
"""
import contextlib
import importlib.util
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
SCRIPT = SCRIPTS / "motion_effects.py"
spec = importlib.util.spec_from_file_location("motion_effects", SCRIPT)
me = importlib.util.module_from_spec(spec)
spec.loader.exec_module(me)
vt = me.vt

HAVE_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def make_transcript(source_sha=None):
    words = [("Today", 0.40, 0.70), ("we", 0.75, 0.85), ("plan", 0.90, 1.20), ("the", 1.25, 1.35),
             ("Key", 1.40, 1.70), ("idea,", 1.75, 2.10), ("then", 2.30, 2.50), ("the", 2.55, 2.65),
             ("key", 2.70, 2.90), ("idea", 2.95, 3.20)]
    data = {"segments": [{"start": 0.4, "end": 3.2, "text": " ".join(w[0] for w in words),
                          "words": [{"text": " " + t, "start": s, "end": e, "probability": 0.9} for t, s, e in words]}]}
    if source_sha:
        data["source_sha256"] = source_sha
    return data


class RegistryTests(unittest.TestCase):
    def test_list_has_all_effects_with_statuses(self):
        # 17 upstream scene templates + text-behind-head.
        self.assertEqual(len(me.EFFECTS), 18)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            me.main(["list", "--json"])
        rows = json.loads(out.getvalue())
        self.assertEqual(len(rows), 18)
        status = {r["id"]: r["status"] for r in rows}
        v1 = {e for e, s in status.items() if s.startswith("implemented (V1")}
        matte = {e for e, s in status.items() if s == "implemented (person matte)"}
        self.assertEqual(v1, {"digital-zoom", "zoom-through-cut", "checklist"})
        self.assertEqual(matte, {"text-behind-head", "headline-wall", "couch-wall", "green-screen", "chart-grow",
                                 "frame-break", "cover-story", "doodle-boil", "paper-cut"})
        self.assertEqual({e for e, s in status.items() if s == "not implemented"},
                         {"orbit", "vertigo", "glass-type", "ui-world", "phone-mockup", "pull-back-reveal"})
        rows_by_id = {r["id"]: r for r in rows}
        self.assertFalse(any(rows_by_id[e]["matte_required"] for e in v1))
        self.assertTrue(all(rows_by_id[e]["matte_required"] for e in matte))

    def test_not_implemented_effect_is_refused(self):
        for effect in ("orbit", "vertigo", "glass-type", "ui-world"):
            with self.assertRaisesRegex(vt.ToolkitError, "not implemented"):
                me.require_implemented(effect)
        with self.assertRaisesRegex(vt.ToolkitError, "Unknown effect"):
            me.require_implemented("sparkles")
        with self.assertRaisesRegex(vt.ToolkitError, "not implemented"):
            me.parse_effect_list("digital-zoom,glass-type")


class PhraseTests(unittest.TestCase):
    def test_phrase_matches_ignore_case_and_punctuation(self):
        matches = me.find_phrase(make_transcript(), "key idea")
        self.assertEqual(matches, [(1.40, 2.10), (2.70, 3.20)])
        self.assertEqual(me.find_phrase(make_transcript(), "missing words"), [])

    def test_resolve_time_applies_lead_and_occurrence(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "fake.bin"
            source.write_bytes(b"not a video, only hashed")
            tr = Path(tmp) / "transcript.json"
            tr.write_text(json.dumps(make_transcript(vt.sha256(source))), encoding="utf-8")
            with contextlib.redirect_stderr(io.StringIO()):
                first = me.resolve_time(source=source, at="Key idea", start=None, transcript_path=str(tr), occurrence=None, lead=0.08)
            self.assertAlmostEqual(first["word_time"], 1.40)
            self.assertAlmostEqual(first["trigger"], 1.32)
            second = me.resolve_time(source=source, at="key idea", start=None, transcript_path=str(tr), occurrence=2, lead=0.08)
            self.assertAlmostEqual(second["word_time"], 2.70)
            with self.assertRaises(vt.ToolkitError):
                me.resolve_time(source=source, at="key idea", start=None, transcript_path=str(tr), occurrence=3, lead=0.08)
            with self.assertRaises(vt.ToolkitError):
                me.resolve_time(source=source, at="nowhere", start=None, transcript_path=str(tr), occurrence=None, lead=0.08)
            plain = me.resolve_time(source=source, at=None, start=2.0, transcript_path=None, occurrence=None, lead=0.08)
            self.assertEqual(plain["trigger"], 2.0)

    def test_transcript_for_other_video_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "fake.bin"
            source.write_bytes(b"one")
            tr = Path(tmp) / "transcript.json"
            tr.write_text(json.dumps(make_transcript("0" * 64)), encoding="utf-8")
            with self.assertRaisesRegex(vt.ToolkitError, "different source"):
                me.resolve_time(source=source, at="plan", start=None, transcript_path=str(tr), occurrence=None, lead=0.08)


class FilterTests(unittest.TestCase):
    def test_zoom_expression_is_frame_driven(self):
        expr = me.digital_zoom_expr(1.0, 3.0, 1.15)
        self.assertIn("on/30", expr)
        self.assertNotIn("time(", expr)  # no wall-clock

    def test_overlays_respect_safe_zones(self):
        with tempfile.TemporaryDirectory() as tmp:
            filters = me.build_effect_filters("checklist", t0=0.5, t_end=3.5,
                                              params={"items": ["a", "b", "c", "d", "e"], "step": 0.4}, temp=Path(tmp))
        panel = filters[0]
        values = dict(kv.split("=", 1) for kv in panel.split("=", 1)[1].split(":") if "=" in kv)
        x, y, w, h = (int(values[k]) for k in ("x", "y", "w", "h"))
        self.assertGreaterEqual(y, me.SAFE_TOP)
        self.assertLessEqual(x + w, me.WIDTH - me.SAFE_RIGHT)
        self.assertLessEqual(y + h, me.HEIGHT - me.SAFE_BOTTOM)

    def test_long_text_is_refused(self):
        with self.assertRaises(vt.ToolkitError):
            me.check_text("x" * 40, "--text", 24)


@unittest.skipUnless(HAVE_FFMPEG, "ffmpeg/ffprobe not installed")
class RenderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="motion-test-")
        cls.dir = Path(cls.tmp.name)
        cls.source = cls.dir / "source.mp4"
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                        "-f", "lavfi", "-i", "testsrc=s=720x1280:r=30:d=4",
                        "-f", "lavfi", "-i", "sine=frequency=440:duration=4",
                        "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(cls.source)], check=True)
        cls.transcript = cls.dir / "transcript.json"
        cls.transcript.write_text(json.dumps(make_transcript(vt.sha256(cls.source))), encoding="utf-8")
        cls.no_subs = cls.dir / "approval-no-subs.json"
        cls.cli("video_toolkit.py", "approve", "--source", cls.source, "--no-subtitles",
                "--approval", cls.no_subs, "--confirm-user-approval", check=True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    @staticmethod
    def cli(script, *args, check=False):
        result = subprocess.run([sys.executable, str(SCRIPTS / script), *map(str, args)], capture_output=True, text=True)
        if check and result.returncode != 0:
            raise AssertionError(result.stderr)
        return result

    def probe(self, path):
        info = vt.probe_video(path)
        return info, int(info["video"]["width"]), int(info["video"]["height"])

    def test_gate_refuses_without_approval(self):
        out = self.dir / "refused.mp4"
        result = self.cli("motion_effects.py", "preview", "--input", self.source, "--effect", "digital-zoom",
                          "--start", "1", "--approval", self.dir / "missing.json", "--output", out)
        self.assertEqual(result.returncode, 2)
        self.assertIn("Hard Render Lock", result.stderr)
        self.assertFalse(out.exists())

    def test_gate_refuses_changed_subtitles_and_other_source(self):
        subs = self.dir / "subs.json"
        subs.write_text(json.dumps({"version": 1, "segments": [{"start": 0.4, "end": 2.0, "text": "Today we plan"}]}), encoding="utf-8")
        approval = self.dir / "approval-subs.json"
        self.cli("video_toolkit.py", "approve", "--source", self.source, "--subtitles", subs,
                 "--approval", approval, "--confirm-user-approval", check=True)
        subs.write_text(json.dumps({"version": 1, "segments": [{"start": 0.4, "end": 2.0, "text": "Changed text"}]}), encoding="utf-8")
        result = self.cli("motion_effects.py", "preview", "--input", self.source, "--effect", "digital-zoom", "--start", "1",
                          "--approval", approval, "--subtitles", subs, "--output", self.dir / "x.mp4")
        self.assertEqual(result.returncode, 2)
        self.assertIn("changed", result.stderr)
        other = self.dir / "other.mp4"
        shutil.copy(self.source, other)
        with other.open("ab") as handle:
            handle.write(b"\0")
        result = self.cli("motion_effects.py", "preview", "--input", other, "--effect", "digital-zoom", "--start", "1",
                          "--approval", self.no_subs, "--output", self.dir / "y.mp4")
        self.assertEqual(result.returncode, 2)
        self.assertIn("different source", result.stderr)

    def test_not_implemented_effect_cli_fails(self):
        result = self.cli("motion_effects.py", "preview", "--input", self.source, "--effect", "glass-type",
                          "--start", "1", "--approval", self.no_subs, "--output", self.dir / "z.mp4")
        self.assertEqual(result.returncode, 2)
        self.assertIn("not implemented", result.stderr)
        self.assertFalse((self.dir / "z.mp4").exists())

    def test_preview_each_effect_renders_valid_mp4(self):
        cases = {
            "digital-zoom": ["--at", "key idea", "--occurrence", "1", "--transcript", self.transcript, "--duration", "1.5", "--text", "Key idea"],
            "zoom-through-cut": ["--start", "2.0"],
            "checklist": ["--start", "0.5", "--duration", "2.5", "--items", "Plan|Shoot|Edit"],
        }
        for effect, extra in cases.items():
            with self.subTest(effect=effect):
                out = self.dir / f"preview-{effect}.mp4"
                result = self.cli("motion_effects.py", "preview", "--input", self.source, "--effect", effect,
                                  "--approval", self.no_subs, "--output", out, *extra)
                self.assertEqual(result.returncode, 0, result.stderr)
                info, w, h = self.probe(out)
                self.assertEqual((w, h), (1080, 1920))
                self.assertTrue(info["has_audio"])
                self.assertGreater(info["duration_seconds"], 0.4)
                self.assertLessEqual(info["duration_seconds"], 4.2)
                record = json.loads(out.with_suffix(".json").read_text(encoding="utf-8"))
                self.assertEqual(record["scene"]["effect"], effect)
                self.assertIn("manual_qa", record)
        record = json.loads((self.dir / "preview-digital-zoom.json").read_text(encoding="utf-8"))
        self.assertAlmostEqual(record["timing"]["word_time"], 1.40)
        self.assertAlmostEqual(record["scene"]["start"], 1.32)

    def test_apply_full_length_with_approved_subtitles(self):
        subs = self.dir / "apply-subs.json"
        subs.write_text(json.dumps({"version": 1, "segments": [{"start": 0.4, "end": 2.0, "text": "Today we plan"}]}), encoding="utf-8")
        approval = self.dir / "apply-approval.json"
        self.cli("video_toolkit.py", "approve", "--source", self.source, "--subtitles", subs,
                 "--approval", approval, "--confirm-user-approval", check=True)
        out = self.dir / "applied.mp4"
        base = ["apply", "--input", self.source, "--effect", "digital-zoom", "--start", "1", "--duration", "2",
                "--approval", approval, "--subtitles", subs, "--output", out]
        refused = self.cli("motion_effects.py", *base)
        self.assertEqual(refused.returncode, 2)
        self.assertIn("--confirm-effect-approval", refused.stderr)
        result = self.cli("motion_effects.py", *base, "--confirm-effect-approval")
        self.assertEqual(result.returncode, 0, result.stderr)
        info, w, h = self.probe(out)
        self.assertEqual((w, h), (1080, 1920))
        self.assertTrue(info["has_audio"])
        self.assertAlmostEqual(info["duration_seconds"], 4.0, delta=0.15)
        validate = self.cli("video_toolkit.py", "validate", "--input", out)
        self.assertEqual(validate.returncode, 0, validate.stderr)

    def test_compare_concatenates_previews(self):
        out = self.dir / "compare.mp4"
        result = self.cli("motion_effects.py", "compare", "--input", self.source, "--effects", "digital-zoom,zoom-through-cut",
                          "--start", "1.5", "--duration", "1", "--approval", self.no_subs, "--output", out)
        self.assertEqual(result.returncode, 0, result.stderr)
        info, w, h = self.probe(out)
        self.assertEqual((w, h), (1080, 1920))
        self.assertTrue(info["has_audio"])
        # digital-zoom preview 0.5-3.5 (3 s) + zoom-through-cut preview 0.25-2.75 (2.5 s)
        self.assertAlmostEqual(info["duration_seconds"], 5.5, delta=0.3)

    def test_output_into_tracked_repo_path_is_refused(self):
        target = me.REPO_ROOT / "VIDEO-EDITING-TOOLKIT" / "scripts" / "should-not-exist.mp4"
        # *.mp4 is git-ignored, so use a tracked-looking name without an ignored extension.
        target = target.with_suffix(".mpeg4")
        if subprocess.run(["git", "-C", str(me.REPO_ROOT), "rev-parse"], capture_output=True).returncode != 0:
            self.skipTest("not a git checkout")
        with self.assertRaisesRegex(vt.ToolkitError, "Git-tracked"):
            me.ensure_private_output(target, self.source)
        me.ensure_private_output(me.TOOLKIT_ROOT / "job" / "motion-effects" / "p.mp4", self.source)


if __name__ == "__main__":
    unittest.main()
