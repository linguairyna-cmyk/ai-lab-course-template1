"""Tests for Take Selector V1 and its cooperation with suggest-cuts.

Synthetic transcripts and generated media only; no private user footage.
"""
import contextlib
import hashlib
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
sys.path.insert(0, str(SCRIPTS))
import video_toolkit as vt  # noqa: E402

spec = importlib.util.spec_from_file_location("take_selector", SCRIPTS / "take_selector.py")
ts = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ts)


def make_transcript(phrases, language="en", start=0.0, gap=1.8):
    """phrases: (text, probability). Each phrase becomes one segment with word timestamps."""
    segments = []
    cursor = start
    for phrase, probability in phrases:
        words = []
        for raw in phrase.split():
            words.append({"start": round(cursor, 3), "end": round(cursor + 0.25, 3), "text": " " + raw,
                          "probability": probability})
            cursor += 0.3
        if not words[-1]["text"].rstrip().endswith((".", "!", "?")):
            words[-1]["text"] += "."
        segments.append({"start": words[0]["start"], "end": words[-1]["end"], "text": phrase, "words": words})
        cursor += gap
    return {"language": language, "source_sha256": "abc123", "source_file": "sample.mp4",
            "duration_seconds": cursor, "segments": segments}


class TakeDetectionTests(unittest.TestCase):
    def test_detects_repeated_sentence_as_one_group(self):
        result = ts.analyse_transcript(make_transcript([
            ("Today I want to talk about learning English", 0.62),
            ("Today I want to talk about learning English", 0.94),
        ]))
        self.assertEqual(result["summary"]["repeated_take_groups"], 1)
        group = result["groups"][0]
        self.assertEqual(group["selection_status"], "SUGGESTED_WINNER")
        self.assertEqual(group["recommended_take_id"], "G1-T2")
        actions = {t["take_id"]: t["proposed_action"] for t in group["takes"]}
        self.assertEqual(actions, {"G1-T1": "remove_candidate", "G1-T2": "keep_candidate"})

    def test_near_duplicate_with_small_word_change_is_detected(self):
        result = ts.analyse_transcript(make_transcript([
            ("Today I want to talk about learning English", 0.85),
            ("Today I want to talk about learning languages", 0.91),
        ]), min_similarity=0.75)
        self.assertEqual(result["summary"]["repeated_take_groups"], 1)

    def test_three_takes_form_one_group(self):
        result = ts.analyse_transcript(make_transcript([
            ("Сьогодні я розкажу про три помилки", 0.7),
            ("Сьогодні я розкажу про три помилки", 0.8),
            ("Сьогодні я розкажу про три помилки", 0.97),
        ], language="uk"))
        self.assertEqual(result["summary"]["repeated_take_groups"], 1)
        self.assertEqual(len(result["groups"][0]["takes"]), 3)
        self.assertEqual(result["groups"][0]["recommended_take_id"], "G1-T3")

    def test_no_word_timestamps_fails_safely(self):
        with self.assertRaises(ts.TakeSelectorError):
            ts.analyse_transcript({"segments": [{"start": 0, "end": 2, "text": "No word times"}]})
        self.assertTrue(issubclass(ts.TakeSelectorError, vt.ToolkitError))

    def test_close_scores_propose_the_last_take(self):
        result = ts.analyse_transcript(make_transcript([
            ("This is a complete sentence for the video", 0.90),
            ("This is a complete sentence for the video", 0.90),
        ]))
        group = result["groups"][0]
        self.assertEqual(group["selection_status"], "SUGGESTED_WINNER")
        self.assertEqual(group["selection_basis"], "last_take")
        self.assertEqual(group["recommended_take_id"], "G1-T2")

    def test_last_take_wins_even_when_slightly_weaker(self):
        group = ts.analyse_transcript(make_transcript([
            ("This is a complete sentence for the video", 0.95),
            ("This is a complete sentence for the video", 0.85),
        ]))["groups"][0]
        self.assertEqual(group["recommended_take_id"], "G1-T2")
        self.assertEqual(group["selection_basis"], "last_take")

    def test_clearly_weaker_last_take_falls_back_to_score(self):
        group = ts.analyse_transcript(make_transcript([
            ("This is a complete sentence for the video", 0.95),
            ("This is a complete sentence for the video", 0.55),
        ]))["groups"][0]
        self.assertEqual(group["recommended_take_id"], "G1-T1")
        self.assertEqual(group["selection_basis"], "score")
        report = ts.report_markdown(ts.analyse_transcript(make_transcript([
            ("This is a complete sentence for the video", 0.95),
            ("This is a complete sentence for the video", 0.55),
        ])))
        self.assertIn("останній дубль помітно слабший", report)

    def test_analysis_never_creates_approved_cuts(self):
        result = ts.analyse_transcript(make_transcript([
            ("This is the sentence that I want to record", 0.7),
            ("This is the sentence that I want to record", 0.95),
        ]))
        self.assertFalse(result["edit_decisions"]["approved"])
        self.assertEqual(result["edit_decisions"]["cuts"], [])
        self.assertEqual(result["edit_decisions"]["status"], "AWAITING_HUMAN_REVIEW")

    def test_unrelated_sentences_are_not_grouped(self):
        result = ts.analyse_transcript(make_transcript([
            ("Today we are discussing learning English", 0.9),
            ("Tomorrow the weather will be much warmer", 0.9),
        ]))
        self.assertEqual(result["summary"]["repeated_take_groups"], 0)

    def test_takes_beyond_max_gap_are_not_grouped(self):
        result = ts.analyse_transcript(make_transcript([
            ("Today I want to talk about learning English", 0.8),
            ("Today I want to talk about learning English", 0.9),
        ], gap=90.0), max_gap_seconds=60.0)
        self.assertEqual(result["summary"]["repeated_take_groups"], 0)


class ScoringTests(unittest.TestCase):
    def utterance(self, text, probability=0.9, language="en"):
        return ts.build_utterances(make_transcript([(text, probability)], language=language))[0]

    def test_filler_and_repeat_reuse_suggest_cuts_detector(self):
        result = ts.score_take(self.utterance("So um I I want to say this"), "en")
        self.assertEqual(result["metrics"]["possible_filler_count"], 1)
        self.assertEqual(result["metrics"]["consecutive_repeated_word_count"], 1)
        self.assertIn("possible_filler_words", result["flags"])
        self.assertIn("consecutive_repeated_word", result["flags"])

    def test_self_correction_markers_match_whole_words_only(self):
        # "ні" must not match inside "сьогодні" or "ніколи".
        clean = ts.score_take(self.utterance("Сьогодні я ніколи не поспішаю", language="uk"), "uk")
        self.assertEqual(clean["metrics"]["possible_self_correction_markers"], 0)
        repair = ts.score_take(self.utterance("Я скажу, тобто покажу вам", language="uk"), "uk")
        self.assertEqual(repair["metrics"]["possible_self_correction_markers"], 1)
        phrase = ts.score_take(self.utterance("Okay let me start again from here"), "en")
        self.assertGreaterEqual(phrase["metrics"]["possible_self_correction_markers"], 1)

    def test_report_is_ukrainian_and_says_nothing_was_cut(self):
        analysis = ts.analyse_transcript(make_transcript([
            ("Today I want to talk about learning English", 0.6),
            ("Today I want to talk about learning English", 0.95),
        ]))
        md = ts.report_markdown(analysis)
        self.assertIn("Повторні дублі", md)
        self.assertIn("Нічого не вирізано", md)
        self.assertIn("кандидат на вилучення", md)


class TakeCutProposalTests(unittest.TestCase):
    def setUp(self):
        self.analysis = ts.analyse_transcript(make_transcript([
            ("Today I want to talk about learning English", 0.6),
            ("Today I want to talk about learning English", 0.95),
        ], start=0.5))
        self.t1, self.t2 = self.analysis["groups"][0]["takes"]

    def subs(self, *takes):
        return {"version": 1, "segments": [{"start": t["source_start"], "end": t["source_end"], "text": t["transcript"]}
                                           for t in takes]}

    def test_take_removed_from_approved_subtitles_becomes_draft_cut(self):
        cuts, rows = vt.take_cut_proposals(self.analysis, self.subs(self.t2), 20.0)
        self.assertEqual(len(cuts), 1)
        self.assertEqual(cuts[0]["reason"], "take")
        self.assertAlmostEqual(cuts[0]["start"], self.t1["source_start"], places=2)
        self.assertLess(cuts[0]["end"], self.t2["source_start"])
        self.assertEqual({r["take_id"]: r["status"] for r in rows}, {"G1-T1": "draft_cut", "G1-T2": "in_subtitles"})
        vt.map_subtitles(self.subs(self.t2), cuts)  # raises if a cut intersects approved subtitles

    def test_take_still_in_subtitles_is_never_cut(self):
        cuts, rows = vt.take_cut_proposals(self.analysis, self.subs(self.t1, self.t2), 20.0)
        self.assertEqual(cuts, [])
        self.assertEqual({r["status"] for r in rows}, {"in_subtitles"})

    def test_without_approved_subtitles_takes_are_only_candidates(self):
        cuts, rows = vt.take_cut_proposals(self.analysis, None, 20.0)
        self.assertEqual(cuts, [])
        self.assertEqual({r["status"] for r in rows}, {"candidate"})

    def test_group_with_no_subtitled_take_is_not_cut(self):
        other = {"version": 1, "segments": [{"start": 15.0, "end": 16.0, "text": "Інше"}]}
        cuts, _ = vt.take_cut_proposals(self.analysis, other, 20.0)
        self.assertEqual(cuts, [])

    def test_merge_cuts_joins_reasons(self):
        merged = vt.merge_cuts([{"start": 1.0, "end": 2.0, "reason": "pause"},
                                {"start": 1.5, "end": 3.0, "reason": "take"}])
        self.assertEqual(merged, [{"start": 1.0, "end": 3.0, "reason": "pause+take"}])


class CliSafetyTests(unittest.TestCase):
    """End-to-end on a synthetic transcript with a repeated phrase: proposal only, nothing else changes."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="take-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_cli_writes_report_and_leaves_subtitles_and_approval_untouched(self):
        transcript = self.tmp / "transcript.json"
        vt.write_json(transcript, make_transcript([
            ("Hello and welcome to my channel", 0.9),
            ("Today I want to talk about learning English", 0.55),
            ("Today I want to talk about learning English", 0.96),
            ("Thanks for watching and see you soon", 0.9),
        ]))
        subtitles = self.tmp / "approved_subtitles.json"
        approval = self.tmp / "subtitle-approval.json"
        vt.write_json(subtitles, {"version": 1, "segments": [{"start": 0, "end": 1, "text": "Hello"}]})
        vt.write_json(approval, {"status": "SUBTITLES_APPROVED", "source_sha256": "x", "subtitle_sha256": "y"})
        before = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in (transcript, subtitles, approval)}

        out = self.tmp / "take-analysis.json"
        result = subprocess.run([sys.executable, str(SCRIPTS / "take_selector.py"), "--transcript", str(transcript),
                                 "--output", str(out)], text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Proposal only", result.stdout)
        analysis = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(analysis["summary"]["repeated_take_groups"], 1)
        self.assertEqual(analysis["groups"][0]["recommended_take_id"], "G1-T2")
        self.assertEqual(analysis["edit_decisions"]["cuts"], [])
        self.assertTrue((self.tmp / "take-analysis.report.md").is_file())
        after = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in before}
        self.assertEqual(before, after)

    def test_cli_rejects_transcript_without_word_timestamps(self):
        transcript = self.tmp / "bad.json"
        vt.write_json(transcript, {"segments": [{"start": 0, "end": 1, "text": "No words"}]})
        result = subprocess.run([sys.executable, str(SCRIPTS / "take_selector.py"), "--transcript", str(transcript),
                                 "--output", str(self.tmp / "out.json")], text=True, capture_output=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn("word-level timestamps", result.stderr)
        self.assertFalse((self.tmp / "out.json").exists())


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg is not installed")
class SuggestCutsCooperationTests(unittest.TestCase):
    """Generated video + synthetic transcript: dropped take becomes a draft cut; render lock unaffected."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="take-media-"))
        cls.video = cls.tmp / "source.mp4"
        subprocess.run([
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", "color=c=teal:s=360x640:r=30:d=10",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=10",
            "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(cls.video)], check=True)
        transcript = make_transcript([
            ("Today I want to talk about learning English", 0.55),
            ("Today I want to talk about learning English", 0.96),
        ], start=0.5)
        transcript["source_sha256"] = vt.sha256(cls.video)
        cls.transcript = cls.tmp / "transcript.json"
        vt.write_json(cls.transcript, transcript)
        cls.analysis = cls.tmp / "take-analysis.json"
        with contextlib.redirect_stdout(io.StringIO()):
            assert ts.main(["--transcript", str(cls.transcript), "--output", str(cls.analysis)]) == 0
        takes = vt.load_json(cls.analysis)["groups"][0]["takes"]
        cls.t1, cls.t2 = takes
        cls.subs = cls.tmp / "approved_subtitles.json"  # the user dropped take 1 and approved this version
        vt.write_json(cls.subs, {"version": 1, "segments": [
            {"start": cls.t2["source_start"], "end": cls.t2["source_end"], "text": cls.t2["transcript"]}]})

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def cli(self, *args):
        return subprocess.run([sys.executable, str(SCRIPTS / "video_toolkit.py"), *args], text=True, capture_output=True)

    def test_dropped_take_becomes_draft_cut_outside_subtitles(self):
        plan_path = self.tmp / "draft.json"
        result = self.cli("suggest-cuts", "--input", str(self.video), "--output", str(plan_path),
                          "--subtitles", str(self.subs), "--transcript", str(self.transcript),
                          "--take-analysis", str(self.analysis))
        self.assertEqual(result.returncode, 0, result.stderr)
        cuts = vt.load_json(plan_path)["cuts"]
        self.assertTrue(any(c["start"] <= self.t1["source_start"] + 0.01 and c["end"] >= self.t1["source_end"] - 0.01
                            for c in cuts), cuts)
        vt.map_subtitles(vt.load_json(self.subs), cuts)
        report = (self.tmp / "draft.report.md").read_text(encoding="utf-8")
        self.assertIn("Take Selector, лише пропозиція", report)
        self.assertIn("дубль, прибраний із погоджених субтитрів", report)

    def test_take_analysis_for_other_video_is_rejected(self):
        other = self.tmp / "other-analysis.json"
        data = vt.load_json(self.analysis)
        data["source_sha256"] = "0" * 64
        vt.write_json(other, data)
        result = self.cli("suggest-cuts", "--input", str(self.video), "--output", str(self.tmp / "x.json"),
                          "--subtitles", str(self.subs), "--take-analysis", str(other))
        self.assertEqual(result.returncode, 2)
        self.assertIn("different source video", result.stderr)

    def test_take_analysis_is_not_a_render_approval(self):
        with self.assertRaises(vt.ToolkitError):
            vt.check_render_lock(self.video, self.analysis, self.subs)
        with self.assertRaises(vt.ToolkitError):
            vt.check_render_lock(self.video, self.tmp / "subtitle-approval.json", self.subs)


if __name__ == "__main__":
    unittest.main()
