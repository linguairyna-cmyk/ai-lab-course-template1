"""Tests for glossary/uncertain marking, draft cuts, Graphic Plan check and contact sheet.

Synthetic data and generated media only; no private user footage.
"""
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "video_toolkit.py"
spec = importlib.util.spec_from_file_location("video_toolkit", SCRIPT)
vt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vt)

HEADER = "| # | Час | Субтитри (золотим = виділено голосом, курсивом = Great Vibes) | Камера / ефект |\n|---|---|---|---|\n"


def transcript(words_by_segment):
    segments = []
    for start, end, words in words_by_segment:
        segments.append({"start": start, "end": end, "text": "".join(w[0] for w in words).strip(),
                         "words": [{"text": t, "start": s, "end": e, "probability": p} for t, s, e, p in words]})
    return {"segments": segments}


class GlossaryTests(unittest.TestCase):
    def write(self, text):
        handle = tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8")
        handle.write(text)
        handle.close()
        self.addCleanup(Path(handle.name).unlink)
        return Path(handle.name)

    def test_load_glossary_terms_replacements_comments(self):
        g = vt.load_glossary(self.write("# коментар\nCanva\nканва -> Canva\nКлуб планування  # клуб\n"))
        self.assertEqual(g["terms"], ["Canva", "Клуб планування"])
        self.assertEqual(g["replacements"], [("канва", "Canva")])
        self.assertEqual(vt.glossary_prompt(g), "Canva, Клуб планування")

    def test_bad_glossary_line_rejected(self):
        with self.assertRaises(vt.ToolkitError):
            vt.load_glossary(self.write("-> Something\n"))

    def test_low_probability_words_are_bracketed_and_listed(self):
        data = transcript([(0.0, 2.0, [(" Привіт", 0.0, 0.5, 0.95), (" світе", 0.5, 1.0, 0.31)])])
        review = vt.build_review(data, {"terms": [], "replacements": []}, 0.6)
        self.assertEqual(review["rows"][0]["text"], "Привіт [світе]")
        self.assertEqual(review["uncertain"][0]["word"], "світе")

    def test_glossary_term_is_not_marked_and_replacement_is_reported(self):
        data = transcript([(0.0, 3.0, [(" Це", 0.0, 0.3, 0.9), (" Клуб", 0.3, 0.8, 0.4),
                                        (" планування", 0.8, 1.2, 0.4), (" і", 1.2, 1.3, 0.9),
                                        (" канва", 1.3, 2.3, 0.9)])])
        glossary = {"terms": ["Клуб планування", "Canva"], "replacements": [("канва", "Canva")]}
        review = vt.build_review(data, glossary, 0.6)
        self.assertEqual(review["rows"][0]["text"], "Це Клуб планування і Canva")
        self.assertEqual(review["uncertain"], [])
        self.assertEqual(review["glossary_fixes"], [{"segment": 1, "from": "канва", "to": "Canva"}])
        md = vt.review_markdown(review)
        self.assertIn("| 1 | 0:00.0–0:03.0 | Це Клуб планування і Canva |", md)
        self.assertIn("«канва» → «Canva»", md)


class DraftCutTests(unittest.TestCase):
    def test_parse_silencedetect(self):
        stderr = "[silencedetect @ 0x1] silence_start: 1.02\n[silencedetect @ 0x1] silence_end: 2.5 | silence_duration: 1.48\n[silencedetect @ 0x1] silence_start: 5.9\n"
        self.assertEqual(vt.parse_silencedetect(stderr), [(1.02, 2.5), (5.9, float("inf"))])

    def test_silence_is_padded(self):
        cuts = vt.silences_to_cuts([(2.0, 3.0)], 10.0, padding=0.15)
        self.assertEqual(cuts, [{"start": 2.15, "end": 2.85, "reason": "pause"}])

    def test_cuts_never_touch_subtitle_segments(self):
        # Silence 2–5 s, but a subtitle segment sits at 3.0–3.5 s (quiet word).
        cuts = vt.silences_to_cuts([(2.0, 5.0)], 10.0, padding=0.15, protect=[(3.0, 3.5)])
        for cut in cuts:
            self.assertFalse(cut["start"] < 3.5 and cut["end"] > 3.0)
        data = {"segments": [{"start": 3.0, "end": 3.5, "text": "так"}]}
        vt.map_subtitles(data, cuts)  # the renderer accepts the plan

    def test_short_pauses_are_ignored_and_tail_kept(self):
        self.assertEqual(vt.silences_to_cuts([(1.0, 1.4)], 10.0, padding=0.15, min_cut=0.4), [])
        cuts = vt.silences_to_cuts([(8.0, float("inf"))], 10.0, padding=0.15)
        self.assertLessEqual(cuts[-1]["end"], 9.7)

    def test_phrases_hug_the_voice_and_split_at_inner_pauses(self):
        segs = [{"start": 0.0, "end": 4.0, "text": "Я видалила CapCut",
                 "words": [{"start": 0.4, "end": 0.6, "text": " Я"}, {"start": 0.7, "end": 1.3, "text": " видалила"},
                           {"start": 2.1, "end": 2.8, "text": " CapCut"}]}]
        out = vt.tighten_segments(segs, split_gap=0.35)
        self.assertEqual([(s["start"], s["end"], s["text"]) for s in out],
                         [(0.4, 1.3, "Я видалила"), (2.1, 2.8, "CapCut")])
        self.assertEqual(len(vt.tighten_segments(segs, split_gap=0)), 1)

    def test_filler_is_own_phrase_and_cut_only_when_deleted(self):
        segs = [{"start": 0.0, "end": 3.0, "text": "Я еее думаю",
                 "words": [{"start": 0.0, "end": 0.3, "text": " Я"}, {"start": 0.4, "end": 0.9, "text": " еее"},
                           {"start": 1.0, "end": 1.6, "text": " думаю"}]}]
        out = vt.tighten_segments(segs, split_gap=0.35)
        self.assertEqual([s["text"] for s in out], ["Я", "еее", "думаю"])
        transcript = {"segments": out}
        kept_all = {"segments": out}
        self.assertEqual(vt.removed_filler_spans(transcript, kept_all), [])
        approved = {"segments": [out[0], out[2]]}
        spans = vt.removed_filler_spans(transcript, approved)
        self.assertEqual(spans, [(0.4, 0.9)])
        gaps = vt.union_spans(spans + vt.word_gap_silences(transcript, 0.05))
        cuts = vt.silences_to_cuts(gaps, 10.0, padding=0.15, min_cut=0.1, protect=vt.speech_segments(approved))
        self.assertEqual(cuts, [{"start": 0.45, "end": 0.85, "reason": "pause"}])
        vt.map_subtitles(approved, cuts)

    def test_word_gaps_find_pauses_hidden_by_noise(self):
        data = {"segments": [{"start": 0.0, "end": 1.0, "words": [{"start": 0.0, "end": 1.0, "text": " так"}]},
                             {"start": 1.5, "end": 2.0, "words": [{"start": 1.5, "end": 2.0, "text": " ні"}]}]}
        gaps = vt.word_gap_silences(data, 0.3)
        self.assertEqual(gaps, [(1.0, 1.5)])
        cuts = vt.silences_to_cuts(gaps, 10.0, padding=0.15, min_cut=0.1, protect=vt.speech_segments(data))
        self.assertEqual(cuts, [{"start": 1.15, "end": 1.35, "reason": "pause"}])
        vt.map_subtitles(data, cuts)

    def test_filler_and_repeat_candidates(self):
        data = transcript([(0.0, 3.0, [(" Ну", 0.0, 0.2, 0.9), (" еее", 0.3, 0.8, 0.9), (" я", 0.9, 1.0, 0.9),
                                        (" я", 1.1, 1.2, 0.9), (" um", 1.4, 1.6, 0.9)])])
        kinds = [(c["word"], c["kind"]) for c in vt.find_word_candidates(data)]
        self.assertEqual(kinds, [("еее", "filler"), ("я", "repeat"), ("um", "filler")])


class GraphicPlanTests(unittest.TestCase):
    SUBS = {"version": 1, "segments": [
        {"start": 0.2, "end": 2.8, "parts": [{"text": "Сьогодні про ", "style": "normal"}, {"text": "помилки", "style": "gold"}]},
        {"start": 3.2, "end": 6.5, "text": "і як їх виправити"},
    ]}

    FIRST = "**Перші 3 секунди**\n- Причина додивитися: дізнатися три помилки, які псують рілс\n- Відповідь: 0:06–0:09\n\n"

    def plan(self, rows, header=HEADER, first=FIRST):
        return "# План графіки\n\n" + first + header + "\n".join(rows) + "\n"

    def test_missing_first_seconds_block_is_only_a_warning(self):
        md = self.plan(["| 1 | 0:00–0:03 | Сьогодні про **помилки** | Крупний план, zoom 1.08 |",
                        "| 2 | 0:03–0:06.5 | *і як їх* виправити | Титр зверху |"], first="")
        report = vt.check_graphic_plan(md, duration=6.5, subtitles=self.SUBS)
        self.assertEqual(report["status"], "WARN")
        self.assertIn("Перші 3 секунди", report["results"][0]["message"])
        empty = self.plan(["| 1 | 0:00–0:03 | — | zoom |"], first="- Причина додивитися:\n\n")
        self.assertEqual(vt.check_graphic_plan(empty, duration=3.0)["status"], "WARN")   # empty reason

    def test_valid_plan_passes(self):
        md = self.plan(["| 1 | 0:00–0:03 | Сьогодні про **помилки** | Крупний план, zoom 1.08 |",
                        "| 2 | 0:03–0:06.5 | *і як їх* виправити | Титр зверху |",
                        "| 3 | 0:06.5–0:09 | — | Повернення до загального плану |"])
        report = vt.check_graphic_plan(md, duration=9.0, subtitles=self.SUBS)
        self.assertEqual(report["status"], "PASS", report["results"])

    def test_wrong_column_count_fails(self):
        md = self.plan(["| 1 | 0:00–0:03 | текст | ефект | зайве |"],
                       header="| # | Час | Субтитри | Камера | Звук |\n|---|---|---|---|---|\n")
        report = vt.check_graphic_plan(md)
        self.assertEqual(report["status"], "FAIL")
        self.assertIn("рівно 4", report["results"][0]["message"])

    def test_gap_overlap_long_static_and_end_fail(self):
        md = self.plan(["| 1 | 0:00–0:03 | Сьогодні про помилки | zoom |",
                        "| 2 | 0:03.5–0:05 | і як | титр |",
                        "| 3 | 0:04.5–0:12 | їх виправити | загальний план |"])
        messages = " ".join(r["message"] for r in vt.check_graphic_plan(md, duration=15.0)["results"])
        self.assertIn("Розрив", messages)
        self.assertIn("перекриваються", messages)
        self.assertIn("без візуальної зміни", messages)
        self.assertIn("закінчується", messages)

    def test_five_second_row_is_warning(self):
        md = self.plan(["| 1 | 0:00–0:05 | — | статичний план |"])
        report = vt.check_graphic_plan(md, duration=5.0)
        self.assertEqual(report["status"], "WARN")

    def test_changed_subtitle_text_fails(self):
        md = self.plan(["| 1 | 0:00–0:03 | Сьогодні про помилку | zoom |",
                        "| 2 | 0:03–0:06.5 | і як їх виправити | титр |"])
        report = vt.check_graphic_plan(md, duration=6.5, subtitles=self.SUBS)
        self.assertEqual(report["status"], "FAIL")
        self.assertIn("не збігається", report["results"][-1]["message"])

    def test_missing_effect_and_bad_numbering_fail(self):
        md = self.plan(["| 1 | 0:00–0:03 | — | — |", "| 3 | 0:03–0:06 | — | zoom |"])
        messages = " ".join(r["message"] for r in vt.check_graphic_plan(md)["results"])
        self.assertIn("камеру / ефект", messages)
        self.assertIn("очікувався 2", messages)

    def test_contact_sheet_times(self):
        self.assertEqual(vt.contact_sheet_times(9.0, [(0, 3), (3, 6.5), (6.5, 9)]), [1.5, 4.75, 7.75])
        self.assertEqual(vt.contact_sheet_times(7.0, None, 3.0), [1.5, 4.5, 6.95])


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg is not installed")
class MediaIntegrationTests(unittest.TestCase):
    """Generated tone-silence-tone video: suggest-cuts finds the pause, contact-sheet builds a PNG."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="vt-test-"))
        cls.video = cls.tmp / "source.mp4"
        subprocess.run([
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", "color=c=teal:s=360x640:r=30:d=6",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
            "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono:d=2",
            "-f", "lavfi", "-i", "sine=frequency=660:duration=2",
            "-filter_complex", "[1:a][2:a][3:a]concat=n=3:v=0:a=1[a]",
            "-map", "0:v", "-map", "[a]", "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
            str(cls.video)], check=True)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def cli(self, *args):
        return subprocess.run([sys.executable, str(SCRIPT), *args], text=True, capture_output=True)

    def test_suggest_cuts_finds_the_pause(self):
        plan_path = self.tmp / "draft.json"
        result = self.cli("suggest-cuts", "--input", str(self.video), "--output", str(plan_path))
        self.assertEqual(result.returncode, 0, result.stderr)
        plan = vt.load_json(plan_path)
        self.assertEqual(len(plan["cuts"]), 1)
        cut = plan["cuts"][0]
        self.assertGreater(cut["start"], 2.0)
        self.assertLess(cut["end"], 4.0)
        self.assertIn("Чернетка плану склейок", (self.tmp / "draft.report.md").read_text(encoding="utf-8"))

    def test_suggest_cuts_respects_subtitles(self):
        subs = self.tmp / "subs.json"
        vt.write_json(subs, {"version": 1, "segments": [{"start": 2.6, "end": 3.2, "text": "тихо"}]})
        plan_path = self.tmp / "draft-subs.json"
        result = self.cli("suggest-cuts", "--input", str(self.video), "--output", str(plan_path), "--subtitles", str(subs))
        self.assertEqual(result.returncode, 0, result.stderr)
        cuts = vt.load_json(plan_path)["cuts"]
        vt.map_subtitles(vt.load_json(subs), cuts)

    def test_contact_sheet_and_graphic_plan_cli(self):
        plan_md = self.tmp / "graphic-plan.md"
        plan_md.write_text(HEADER + "| 1 | 0:00–0:02 | — | загальний |\n| 2 | 0:02–0:04 | — | zoom |\n| 3 | 0:04–0:06 | — | титр |\n", encoding="utf-8")
        check = self.cli("check-graphic-plan", "--plan-md", str(plan_md), "--video", str(self.video))
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)
        sheet = self.tmp / "sheet.png"
        result = self.cli("contact-sheet", "--input", str(self.video), "--graphic-plan", str(plan_md), "--output", str(sheet))
        self.assertEqual(result.returncode, 0, result.stderr)
        probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=width,height", "-of", "csv=p=0", str(sheet)],
                               text=True, capture_output=True, check=True).stdout.strip()
        width, height = map(int, probe.split(","))
        self.assertEqual(width, 3 * 270 + 4 * 6)
        self.assertEqual(height, 480 + 2 * 6)

    def test_graphic_plan_cli_fails_with_exit_1(self):
        plan_md = self.tmp / "bad-plan.md"
        plan_md.write_text(HEADER + "| 1 | 0:00–0:02 | — | загальний |\n", encoding="utf-8")
        check = self.cli("check-graphic-plan", "--plan-md", str(plan_md), "--video", str(self.video))
        self.assertEqual(check.returncode, 1)
        self.assertIn("FAIL", check.stdout)


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg is required")
class PaceAndNoiseTests(unittest.TestCase):
    """Noisy room (-40 dB hiss) between tone 'phrases': auto threshold finds the pauses, check-pace lists them."""

    @classmethod
    def setUpClass(cls):
        cls.tmp_dir = tempfile.TemporaryDirectory()
        cls.tmp = Path(cls.tmp_dir.name)

    @classmethod
    def tearDownClass(cls):
        cls.tmp_dir.cleanup()

    def make(self, name, tone):
        path = self.tmp / name
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                        "-f", "lavfi", "-i", "color=c=gray:s=180x320:r=30:d=6",
                        "-f", "lavfi", "-i", f"aevalsrc=0.5*sin(2*PI*440*t)*({tone})+0.02*(random(0)-0.5):s=16000:d=6",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(path)], check=True)
        return path

    def cli(self, *args):
        return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True)

    def test_auto_threshold_sits_above_room_noise(self):
        video = self.make("noisy.mp4", r"between(t\,0\,2.5)+between(t\,3.3\,6)")
        m = vt.measure_noise_floor(video)
        self.assertLess(m["noise_db"], m["threshold_db"])
        self.assertLess(m["threshold_db"], m["voice_db"])
        self.assertEqual(len(vt.find_pauses(video, -60.0, 0.3)), 0)  # fixed low threshold: noise hides the pause
        self.assertEqual(len(vt.find_pauses(video, m["threshold_db"], 0.3)), 1)

    def test_check_pace_fails_on_long_pause_and_passes_on_tight_reel(self):
        slow = self.make("slow.mp4", r"between(t\,0\,2.5)+between(t\,3.3\,6)")
        res = self.cli("check-pace", "--video", str(slow), "--json", str(self.tmp / "pace.json"))
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertIn("FAIL", res.stdout)
        pauses = json.loads((self.tmp / "pace.json").read_text())["pauses"]
        self.assertEqual(len(pauses), 1)
        self.assertAlmostEqual(pauses[0]["length"], 0.8, delta=0.15)
        tight = self.make("tight.mp4", r"between(t\,0\,2.9)+between(t\,3.1\,6)")
        res = self.cli("check-pace", "--video", str(tight))
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("PASS", res.stdout)
