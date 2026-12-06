"""Tests for Mistake Finder, the saved video language, font coverage and the speech-model fallback.

Synthetic transcripts only; no private user footage and no model download.
"""
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
spec = importlib.util.spec_from_file_location("video_toolkit", SCRIPTS / "video_toolkit.py")
vt = importlib.util.module_from_spec(spec)
sys.modules["video_toolkit"] = vt
spec.loader.exec_module(vt)
import mistake_finder as mf  # noqa: E402
import video_language as vl  # noqa: E402


def transcript(*words, sha="abc"):
    """words: (text, start, end) tuples in one segment."""
    return {"source_sha256": sha, "segments": [{"start": words[0][1], "end": words[-1][2],
            "text": "".join(w[0] for w in words), "words": [{"text": t, "start": s, "end": e, "probability": 0.9}
                                                             for t, s, e in words]}]}


class MistakeFinderTests(unittest.TestCase):
    def kinds(self, data):
        return [(c["type"], c["removes"]) for c in mf.analyse(data)["candidates"]]

    def test_word_and_phrase_stutters_in_ukrainian(self):
        data = transcript((" як", 0.0, 0.3), (" я", 0.3, 0.4), (" я", 0.45, 0.55), (" записую", 0.55, 1.0),
                          (" я", 1.5, 1.6), (" хочу", 1.6, 1.9), (" я", 2.0, 2.1), (" хочу", 2.1, 2.4),
                          (" сказати.", 2.4, 2.9))
        self.assertEqual(self.kinds(data), [("stutter", "я"), ("stutter", "я хочу")])
        phrase = mf.analyse(data)["candidates"][1]
        self.assertEqual(phrase["cut"], {"start": 1.5, "end": 2.0})   # ends where the kept copy starts
        self.assertEqual(phrase["recommend"], "cut")

    def test_emphatic_repeat_is_not_recommended_for_cutting(self):
        data = transcript((" Ніколи,", 0.0, 0.4), (" ніколи", 0.5, 0.9), (" не", 0.9, 1.0), (" здавайся.", 1.0, 1.6))
        c = mf.analyse(data)["candidates"][0]
        self.assertEqual(c["type"], "stutter")
        self.assertEqual(c["recommend"], "review")

    def test_false_start_and_cut_off_word(self):
        data = transcript((" Сьогодні", 0.0, 0.5), (" я", 0.5, 0.7), (" Сьогодні", 1.5, 2.0), (" я", 2.0, 2.1),
                          (" покажу", 2.1, 2.6), (" при-", 3.0, 3.2), (" прийом.", 3.3, 3.9))
        self.assertEqual(self.kinds(data), [("false_start", "Сьогодні я"), ("cut_off_word", "при-")])

    def test_filler_inside_a_phrase_stays(self):
        data = transcript((" Перше,", 0.0, 0.4), (" еее", 0.4, 0.7), (" це", 0.7, 0.9),
                          (" мм", 1.5, 1.8), (" друге.", 2.0, 2.5))
        cands = mf.analyse(data)["candidates"]
        self.assertEqual([(c["removes"], c["join"], c["recommend"]) for c in cands],
                         [("еее", "inside_phrase", "keep"), ("мм", "between_phrases", "cut")])

    def test_clean_speech_has_no_candidates(self):
        data = transcript((" Це", 0.0, 0.3), (" чисте", 0.35, 0.8), (" мовлення.", 0.85, 1.5))
        result = mf.analyse(data)
        self.assertEqual(result["candidates"], [])
        self.assertFalse(result["edit_decisions"]["approved"])
        self.assertIn("Нічого не знайдено", mf.report_markdown(result))

    def test_draft_cut_only_outside_approved_subtitles(self):
        data = transcript((" як", 0.0, 0.3), (" я", 0.3, 0.4), (" я", 0.45, 0.55), (" записую.", 0.55, 1.0))
        analysis = mf.analyse(data)
        cuts, rows = mf.mistake_cut_proposals(analysis, None)
        self.assertEqual((cuts, rows[0]["status"]), ([], "candidate"))
        inside = {"segments": [{"start": 0.0, "end": 1.0, "text": "як я записую"}]}
        cuts, rows = mf.mistake_cut_proposals(analysis, inside)
        self.assertEqual((cuts, rows[0]["status"]), ([], "in_subtitles"))
        resegmented = {"segments": [{"start": 0.0, "end": 0.3, "text": "як"}, {"start": 0.45, "end": 1.0, "text": "я записую"}]}
        cuts, rows = mf.mistake_cut_proposals(analysis, resegmented)
        self.assertEqual(rows[0]["status"], "draft_cut")
        self.assertEqual(cuts, [{"start": 0.3, "end": 0.45, "reason": "mistake"}])
        vt.map_subtitles(resegmented, cuts)   # the renderer accepts the plan

    def test_cli_writes_json_and_report(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        src = tmp / "t.json"
        src.write_text(json.dumps(transcript((" я", 0.0, 0.1), (" я", 0.15, 0.3), (" тут.", 0.3, 0.6))), encoding="utf-8")
        self.assertEqual(mf.main(["--transcript", str(src), "--output", str(tmp / "m.json")]), 0)
        self.assertEqual(json.loads((tmp / "m.json").read_text())["analysis_type"], mf.ANALYSIS_TYPE)
        self.assertIn("пришвидшується", (tmp / "m.report.md").read_text(encoding="utf-8"))


class VideoLanguageTests(unittest.TestCase):
    def profile(self, data):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        path = tmp / "profile.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def test_resolution_order(self):
        path = self.profile({"video_language": "uk"})
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("VIDEO_LANGUAGE", None)
            self.assertEqual(vl.resolve("", path), ("uk", "profile"))
            self.assertEqual(vl.resolve("pl", path), ("pl", "--language"))
            os.environ["VIDEO_LANGUAGE"] = "en"
            self.assertEqual(vl.resolve("", path), ("en", "VIDEO_LANGUAGE"))
            os.environ.pop("VIDEO_LANGUAGE")
            self.assertEqual(vl.resolve("", self.profile({})), ("", "auto-detect"))
            self.assertEqual(vl.resolve("", Path("/nonexistent/profile.json")), ("", "auto-detect"))

    def test_auto_and_invalid(self):
        self.assertIsNone(vl.whisper_language("auto"))
        self.assertIsNone(vl.whisper_language(""))
        self.assertEqual(vl.whisper_language("uk"), "uk")
        with self.assertRaises(vl.VideoLanguageError):
            vl.normalize("ukrainian")

    def test_required_chars_cover_both_cases(self):
        chars = vl.required_chars("uk")
        for ch in "ҐґЇїЄєІі":
            self.assertIn(ch, chars)
        self.assertEqual(vl.sample_for("uk"), "Ґанок, їжак і єнот")
        self.assertEqual(vl.sample_for("xx"), vl.SAMPLES["en"])

    def test_coverage_from_charset(self):
        latin = vl.parse_charset("20-7e a0-17f")
        self.assertEqual(vl.missing_chars("abc", latin), "")
        self.assertEqual(vl.missing_chars("aґ", latin), "ґ")
        with mock.patch.object(vl, "font_charset", return_value=latin):
            report = vl.check_font("Latin Only", "uk")
        self.assertEqual(report["status"], "FAIL")
        self.assertIn("ї", report["missing"])
        with mock.patch.object(vl, "font_charset", return_value=None):
            self.assertFalse(vl.check_font("Nope", "uk")["installed"])
        with self.assertRaises(vl.VideoLanguageError):
            vl.check_font("Any", "auto")

    @unittest.skipUnless(shutil.which("fc-list"), "fontconfig not installed")
    def test_real_fontconfig_lookup(self):
        self.assertIsNone(vl.font_charset("Surely Not An Installed Font 123"))


class TranscribeModelTests(unittest.TestCase):
    def test_default_model_and_choices(self):
        args = vt.build_parser().parse_args(["transcribe", "--input", "a.mp4", "--output", "a.json"])
        self.assertEqual(args.model, "large-v3-turbo")
        self.assertIn("small", vt.TRANSCRIBE_MODELS)

    def test_falls_back_to_small_when_turbo_cannot_load(self):
        loaded = []

        class FakeModel:
            def __init__(self, name, **kwargs):
                if name == "large-v3-turbo":
                    raise RuntimeError("download blocked")
                loaded.append(name)

            def transcribe(self, path, **options):
                word = types.SimpleNamespace(start=0.0, end=0.4, word=" Привіт", probability=0.95)
                seg = types.SimpleNamespace(start=0.0, end=0.4, text=" Привіт", words=[word])
                return [seg], types.SimpleNamespace(language=options["language"] or "uk", language_probability=1.0)

        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        media = tmp / "a.wav"
        media.write_bytes(b"x")
        fake = types.ModuleType("faster_whisper")
        fake.WhisperModel = FakeModel
        args = vt.build_parser().parse_args(["transcribe", "--input", str(media), "--output", str(tmp / "t.json"),
                                             "--language", "uk"])
        with mock.patch.dict(sys.modules, {"faster_whisper": fake}), \
                mock.patch.object(vt, "probe_video", return_value={"has_audio": True, "duration_seconds": 0.4}):
            vt.command_transcribe(args)
        data = json.loads((tmp / "t.json").read_text(encoding="utf-8"))
        self.assertEqual(loaded, ["small"])
        self.assertEqual(data["model"], "small")
        self.assertEqual((data["requested_language"], data["requested_language_source"]), ("uk", "--language"))


if __name__ == "__main__":
    unittest.main()
