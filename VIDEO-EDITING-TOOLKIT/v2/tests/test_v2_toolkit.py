"""Tests for REEL AI STUDIO V2 inserts. Synthetic media only; no private footage."""
import argparse
import importlib.util
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "v2_toolkit.py"
spec = importlib.util.spec_from_file_location("v2_toolkit", SCRIPT)
v2 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(v2)
HAS_FFMPEG = shutil.which("ffmpeg") is not None
look = v2.look


def eval_zoom(expr, t):
    return eval(expr.replace("clip", "C"), {"C": lambda v, a, b: min(max(v, a), b), "t": t})


class ProgressTests(unittest.TestCase):
    def test_percent_follows_step_weights(self):
        self.assertEqual(sum(w for _, _, w in v2.PROGRESS_STEPS), 100)
        out = v2.progress_doc("inserts", 87, eta_min=4, version=1, skipped=["hook"])
        self.assertEqual((out["doc"]["percent"], out["doc"]["skipped"], out["doc"]["eta_min"]), (58, ["hook"], 4))
        self.assertEqual(out["chat"], "Монтаж 58 % · перебивки й ефекти · ~4 хв")
        self.assertEqual(v2.progress_doc("prep", 0)["doc"]["percent"], 0)

    def test_hundred_only_when_done(self):
        self.assertEqual(v2.progress_doc("build", 100)["doc"]["percent"], 99)
        done = v2.progress_doc("build", 100, status="done", version=2, eta_min=3)
        self.assertEqual(done["doc"]["percent"], 100)
        self.assertNotIn("eta_min", done["doc"])
        self.assertIn("Версія 2 готова", done["chat"])
        wait = v2.progress_doc("prep", 100, status="waiting", now="чекаю на твоє погодження субтитрів")
        self.assertEqual(wait["chat"], "Монтаж 20 % · чекаю на твоє погодження субтитрів")

    def test_bad_input_is_refused(self):
        for kwargs in ({"step": "music"}, {"step": "sound", "step_percent": 120}, {"step": "sound", "status": "ready"},
                       {"step": "sound", "skipped": ["sound"]}, {"step": "sound", "frames": ["hook=https://example.com/a.png"]}):
            with self.assertRaises(v2.ToolkitError):
                v2.progress_doc(**kwargs)
        ok = v2.progress_doc("sound", 10, frames=["hook=/_blob/" + "a" * 32])
        self.assertEqual(ok["doc"]["frames"], [{"step": "hook", "url": "/_blob/" + "a" * 32}])

    def test_page_has_the_same_steps(self):
        html = (Path(v2.__file__).resolve().parents[2] / ".claude/skills/video-studio-v2/assets/reel-ai-studio.html").read_text(encoding="utf-8")
        self.assertIn('db.doc("state/progress").onSnapshot', html)
        for key, name, weight in v2.PROGRESS_STEPS:
            self.assertRegex(html, r'\["%s","%s",%d,[012]\]' % (key, name, weight))


class PageMediaTests(unittest.TestCase):
    def test_prefers_video_over_image(self):
        page = ('<meta property="og:image" content="/a.jpg">'
                '<meta property="og:video" content="https://cdn.example/v.mp4">')
        self.assertEqual(v2.page_media(page, "https://example.com/post"), ("video", "https://cdn.example/v.mp4"))

    def test_relative_image_is_resolved(self):
        page = '<meta name="twitter:image" content="/img/x.png">'
        self.assertEqual(v2.page_media(page, "https://example.com/a/b"), ("image", "https://example.com/img/x.png"))

    def test_no_media(self):
        self.assertIsNone(v2.page_media("<html><title>x</title></html>", "https://example.com"))

    def test_social_hosts(self):
        self.assertTrue(v2.is_social("https://www.instagram.com/reel/abc/"))
        self.assertTrue(v2.is_social("https://youtu.be/xyz"))
        self.assertFalse(v2.is_social("https://notinstagram.com.example.org/x"))

    def test_safe_name(self):
        self.assertEqual(v2.safe_name("мем 1 / cat!"), "1-cat")
        with self.assertRaises(v2.ToolkitError):
            v2.safe_name("///")


class InsertValidationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.pic = Path(self.tmp.name) / "p.png"
        self.pic.write_bytes(b"x")

    def tearDown(self):
        self.tmp.cleanup()

    def item(self, **kw):
        return {"start": 1.0, "end": 2.0, "path": str(self.pic), **kw}

    def test_defaults_to_card(self):
        [checked] = v2.validate_inserts([self.item()], 10.0)
        self.assertEqual(checked["mode"], "card")
        self.assertEqual(checked["kind"], "image")

    def test_rejects_overlap(self):
        with self.assertRaises(v2.ToolkitError):
            v2.validate_inserts([self.item(), self.item(start=1.5, end=3.0)], 10.0)

    def test_box_is_validated(self):
        [ok] = v2.validate_inserts([self.item(box={"x": 0.1, "y": 0.5, "w": 0.4, "h": 0.2})], 10.0)
        self.assertAlmostEqual(ok["box"]["w"], 0.4)
        for bad in (self.item(box={"x": 0.8, "y": 0.1, "w": 0.4, "h": 0.2}), self.item(box={"x": 0.1}),
                    self.item(mode="full", box={"x": 0, "y": 0, "w": 0.5, "h": 0.5})):
            with self.assertRaises(v2.ToolkitError):
                v2.validate_inserts([bad], 10.0)

    def test_rejects_bad_mode_and_times(self):
        for bad in (self.item(mode="corner"), self.item(end=12.0), self.item(end=1.2), self.item(path="/missing.png")):
            with self.assertRaises(v2.ToolkitError):
                v2.validate_inserts([bad], 10.0)


class LookTests(unittest.TestCase):
    def test_smooth_zoom_glides_between_adjacent_events(self):
        expr = look.smooth_zoom_expr([(0.0, 2.0, 1.1), (3.0, 4.0, 1.12), (4.0, 6.0, 1.05)])
        self.assertAlmostEqual(eval_zoom(expr, 0.0), 1.1, places=3)   # starts already zoomed
        self.assertAlmostEqual(eval_zoom(expr, 2.5), 1.0, places=3)
        self.assertAlmostEqual(eval_zoom(expr, 3.5), 1.12, places=3)
        self.assertGreater(eval_zoom(expr, 4.0), 1.05)                 # no dip back to 1.0
        self.assertAlmostEqual(eval_zoom(expr, 5.0), 1.05, places=3)
        values = [eval_zoom(expr, i / 100) for i in range(0, 700)]
        self.assertLess(max(abs(a - b) for a, b in zip(values, values[1:])), 0.01)  # no jumps
        self.assertEqual(look.smooth_zoom_expr([]), "1")

    def test_colour_filter(self):
        self.assertIsNone(look.color_filter(1.0, 1.0))
        self.assertIn("lutrgb", look.color_filter(1.1, 0.9))
        with self.assertRaises(ValueError):
            look.color_filter(2.0, 1.0)

    def test_word_timings_keep_text_and_order(self):
        subs = {"segments": [{"start": 1.0, "end": 2.0, "parts": [{"text": "Привіт усім", "style": "normal"},
                                                                    {"text": "друзі", "style": "gold"}]}]}
        transcript = {"segments": [{"words": [{"start": 1.0, "end": 1.3, "text": " Привіт"},
                                              {"start": 1.3, "end": 1.6, "text": " усім"},
                                              {"start": 1.6, "end": 1.95, "text": " друзі."}]}]}
        [seg] = look.word_timings(subs, transcript)
        self.assertEqual(seg["timing"], "transcript")
        self.assertEqual([t["text"] for t in seg["tokens"]], ["Привіт", "усім", "друзі"])
        self.assertEqual(seg["tokens"][2]["style"], "gold")
        [est] = look.word_timings(subs, None)
        self.assertEqual(est["timing"], "estimated")
        self.assertAlmostEqual(est["tokens"][-1]["end"], 2.0)

    def test_every_preset_builds_ass(self):
        subs = {"segments": [{"start": 0.5, "end": 1.5, "parts": [{"text": "Один два три чотири", "style": "normal"}]}]}
        self.assertEqual(set(look.PRESETS), {"editorial", "karaoke", "label", "custom", *look.LIBRARY})
        self.assertEqual(look.LIBRARY, {"case", "type_script", "stack", "label_explain", "poster"})
        for preset in set(look.PRESETS) - look.LIBRARY:   # library styles place every line with \\pos (LibraryStyleTests)
            ass = look.subtitle_preset_ass(preset, subs, None, {}, lambda t: t, v2.vt.ass_time, v2.vt.ass_escape)
            self.assertIn("Dialogue:", ass, preset)
            for style in [l for l in ass.splitlines() if l.startswith("Style:")]:
                margin_l, margin_r = (int(x) for x in style.split(",")[13:15])
                self.assertGreaterEqual(min(margin_l, margin_r), look.SIDE, (preset, style))

    def test_typographic_presets_use_emphasis_and_accent(self):
        subs = {"segments": [{"start": 0.5, "end": 2.0, "parts": [{"text": "пишіть ", "style": "normal"},
                                                                    {"text": "«знаю»", "style": "gold"},
                                                                    {"text": " у коментарях", "style": "normal"}]}]}
        args = (subs, None, {}, lambda t: t, v2.vt.ass_time, v2.vt.ass_escape)
        editorial = look.subtitle_preset_ass("editorial", *args, accent="red")
        self.assertIn("«ЗНАЮ»", editorial)                       # strong words in capitals
        self.assertIn("пишіть", editorial)                        # plain words untouched
        self.assertIn(look.ass_color("#E0313F"), editorial)
        label = look.subtitle_preset_ass("label", *args, accent="gold")
        self.assertEqual(label.count("Dialogue:"), 3)              # bar, heading, bar
        custom = look.subtitle_preset_ass("label", *args, accent="#1E88E5")
        self.assertIn(look.ass_color("#1E88E5"), custom)            # own colour on the bar
        self.assertEqual(look.accent_colors("#FFF59D")["bar_text"], "#141414")   # dark text on a light bar
        self.assertEqual(look.accent_colors("#1A237E")["bar_text"], "#FFFFFF")
        with self.assertRaises(ValueError):
            look.subtitle_preset_ass("karaoke", *args, accent="pink")
        self.assertEqual(look.ass_color("#FFC95C"), "&H005CC9FF")

    def test_subtitle_scale(self):
        ass = ("Style: S,Inter,50,&H0,&H0,&H0,&H0,0,0,1,1,1,2,140,140,500,1\n"
               "Dialogue: 0,0:00:00.00,0:00:01.00,S,,0,0,0,,{\\fs104\\fscx88}А {\\fs80}б\n")
        big = look.scale_ass(ass, 1.2)
        self.assertIn("Style: S,Inter,60,", big)
        self.assertIn("\\fs125\\fscx88", big)   # \fscx is untouched
        self.assertIn("\\fs96}", big)
        self.assertEqual(look.scale_ass(ass, 1.0), ass)
        with self.assertRaises(ValueError):
            look.scale_ass(ass, 2.0)
        with self.assertRaises(v2.ToolkitError):
            v2.read_look({"look": {"subtitle_scale": 0.3}})
        self.assertGreater(look.subtitle_area("karaoke", {}, 1.4)[3], look.subtitle_area("karaoke", {}, 1.0)[3])

    def test_lower_case_rule_keeps_emphasis_as_written(self):
        subs = {"segments": [{"start": 0.5, "end": 2.0, "parts": [{"text": "Пишіть ", "style": "normal"},
                                                                    {"text": "«Знаю»", "style": "gold"},
                                                                    {"text": " У Коментарях", "style": "normal"},
                                                                    {"text": "Love", "style": "script"}]}]}
        low = look.apply_case(subs, "lower")
        self.assertEqual([p["text"] for p in low["segments"][0]["parts"]], ["пишіть ", "«Знаю»", " у коментарях", "Love"])
        self.assertEqual(subs["segments"][0]["parts"][0]["text"], "Пишіть ")      # the approved data is untouched
        self.assertIs(look.apply_case(subs, "as_approved"), subs)
        ass = look.subtitle_preset_ass("editorial", low, None, {}, lambda t: t, v2.vt.ass_time, v2.vt.ass_escape,
                                       auto_caps=False)
        self.assertIn("«Знаю»", ass)
        self.assertNotIn("«ЗНАЮ»", ass)
        with self.assertRaises(v2.ToolkitError):
            v2.read_look({"look": {"text_case": "upper"}})

    def test_shade(self):
        self.assertIsNone(look.shade_alpha_expr("none", 0.5))
        self.assertNotIn("max(", look.shade_alpha_expr("bottom", 0.5))
        self.assertIn("max(", look.shade_alpha_expr("both", 0.5))
        for bad in (("top", 0.5), ("bottom", 1.2)):
            with self.assertRaises(ValueError):
                look.shade_alpha_expr(*bad)
        with self.assertRaises(v2.ToolkitError):
            v2.read_look({"look": {"shade": "bottom", "shade_strength": 2}})

    def test_custom_look(self):
        subs = {"segments": [{"start": 0.5, "end": 2.0, "parts": [{"text": "пишіть ", "style": "normal"},
                                                                {"text": "знаю", "style": "gold"},
                                                                {"text": " завжди", "style": "script"}]}]}
        c = {"font": "serif", "weight": 900, "color": "#101010", "accent_mode": "caps", "plate": "line",
             "plate_color": "#FFFFFF", "plate_opacity": 0.8, "position": "high", "align": "left"}
        ass = look.subtitle_preset_ass("custom", subs, None, {}, lambda t: t, v2.vt.ass_time, v2.vt.ass_escape,
                                       accent="#E0313F", custom=c)
        style = [l for l in ass.splitlines() if l.startswith("Style:")][0].split(",")
        self.assertEqual(style[1], "PT Serif")
        self.assertEqual(style[3], "&H00101010")          # text colour
        self.assertEqual(style[9], "3")                   # plate = opaque box
        self.assertEqual(style[12], "7")                  # high + left
        self.assertIn("ЗНАЮ", ass)                        # accent words in capitals
        self.assertIn("\\c&H003F31E0", ass)               # accent colour
        self.assertIn("\\fnGreat Vibes", ass)             # script words stay handwritten
        self.assertEqual(len([l for l in ass.splitlines() if l.startswith("Dialogue:")]), 1)
        lit = look.subtitle_preset_ass("custom", subs, None, {}, lambda t: t, v2.vt.ass_time, v2.vt.ass_escape,
                                       custom={"highlight": True})
        self.assertEqual(len([l for l in lit.splitlines() if l.startswith("Dialogue:")]), 3)   # one per word
        with self.assertRaises(ValueError):
            look.custom_style({"font": "comic"})
        with self.assertRaises(ValueError):
            look.custom_style({"color": "red"})
        self.assertEqual(look.subtitle_area("custom", {}, 1.0, {"position": "high"})[1], 300 / look.H)

    def test_word_styles_change_look_not_text(self):
        subs = {"segments": [{"start": 0.0, "end": 0.4, "parts": [{"text": "", "style": "normal"}]},
                             {"start": 0.5, "end": 2.0, "parts": [{"text": "раз два три", "style": "normal"}]}]}
        words = look.word_styles({"1:1": {"color": "#00FF00", "size": 1.6, "upper": True, "font": "script"}})
        self.assertEqual(list(words), [(1, 1)])           # key = index in the approved file (empty segment skipped)
        for preset in set(look.PRESETS) - look.LIBRARY:   # library styles do not draw word styles (the render warns)
            ass = look.subtitle_preset_ass(preset, subs, None, {}, lambda t: t, v2.vt.ass_time, v2.vt.ass_escape,
                                           words=words)
            self.assertIn("ДВА", ass, preset)
            self.assertIn("\\c&H0000FF00", ass, preset)
            self.assertIn("\\fnGreat Vibes", ass, preset)
            plain = re.sub(r"\{[^}]*\}", "", ass.split("[Events]")[1]).lower()
            self.assertIn("раз два три", " ".join(plain.split()), preset)   # same words, same order
        for bad in ({"x:1": {"upper": True}}, {"0:0": {"color": "pink"}}, {"0:0": {"size": 9}}):
            with self.assertRaises(ValueError):
                look.word_styles(bad)
        segs = look.preview_segments(subs, None, lambda t: t)
        self.assertEqual(segs[0]["n"], 1)

    def test_library_fonts(self):
        subs = {"segments": [{"start": 0.0, "end": 2.0, "parts": [{"text": "їжак ґудзик", "style": "normal"}]}]}
        ass = look.subtitle_preset_ass("custom", subs, None, {}, lambda t: t, v2.vt.ass_time, v2.vt.ass_escape,
                                       custom={"font": "montserrat", "weight": 900})
        style = [l for l in ass.splitlines() if l.startswith("Style:")][0].split(",")
        self.assertEqual((style[1], style[2]), ("Montserrat Black", "58"))
        ass = look.subtitle_preset_ass("custom", subs, None, {}, lambda t: t, v2.vt.ass_time, v2.vt.ass_escape,
                                       custom={"font": "caveat", "weight": 300})
        style = [l for l in ass.splitlines() if l.startswith("Style:")][0].split(",")
        self.assertEqual((style[1], style[2]), ("Caveat Regular", str(round(58 * 1.25))))   # size_scale
        words = look.word_styles({"0:1": {"font": "playfair", "bold": True}})
        self.assertIn("Playfair Display Black", look.required_fonts("editorial", None, words))
        self.assertIn("\\fnPlayfair Display Black", look.subtitle_preset_ass("karaoke", subs, None, {}, lambda t: t,
                      v2.vt.ass_time, v2.vt.ass_escape, words=words))
        texts = v2.cover.page_texts([{"id": "title", "text": "Ґрунт", "font": "lora", "weight": 900}])
        self.assertTrue(texts[0]["font"].endswith("Lora[wght].ttf"))
        self.assertEqual(texts[0]["weight"], 700)

    def test_font_check(self):
        self.assertEqual(look.required_fonts("karaoke"), [])
        self.assertIn("PT Serif", look.required_fonts("editorial"))
        self.assertEqual(look.missing_fonts(["Surely Not An Installed Font 123"]), ["Surely Not An Installed Font 123"])

    def test_preview_segments(self):
        subs = {"segments": [{"start": 1.0, "end": 2.0, "parts": [{"text": "раз два", "style": "normal"}]},
                             {"start": 3.0, "end": 4.0, "parts": [{"text": "три", "style": "gold"}]}]}
        segs = look.preview_segments(subs, None, lambda t: t - 0.5 if t > 2.5 else t)
        self.assertEqual([w["t"] for w in segs[0]["words"]], ["раз", "два"])
        self.assertEqual(segs[1]["start"], 2.5)
        self.assertEqual(segs[1]["words"][0]["s"], "gold")

    def test_safe_zones(self):
        clean = look.safe_zone_report("editorial", {}, [{"start": 1.0, "end": 2.0, "mode": "card"}],
                                      [{"start": 0, "end": 1, "text": "Титр", "position": "top"}])
        self.assertEqual(clean, [])
        right = look.safe_zone_report("editorial", {}, [{"start": 1.0, "end": 2.0, "mode": "card",
                                                       "box": {"x": 0.6, "y": 0.5, "w": 0.38, "h": 0.2}}], [])
        self.assertEqual(len(right), 1)
        self.assertIn("кнопки справа", right[0])
        low = look.safe_zone_report("editorial", {"subtitles": {"margin_v": 150}}, [], [])
        self.assertTrue(any("внизу" in i for i in low))

    def test_sfx_events(self):
        events = look.sfx_events([{"start": 2.0, "mode": "full"}, {"start": 5.0, "mode": "card"}],
                                 [{"start": 5.1}, {"start": 8.0}])
        self.assertEqual(events, [("whoosh", 1.75), ("pop", 5.0), ("pop", 8.0)])

    def test_bad_look_is_refused(self):
        with self.assertRaises(v2.ToolkitError):
            v2.read_look({"look": {"subtitle_preset": "neon"}})
        with self.assertRaises(v2.ToolkitError):
            v2.read_look({"look": {"brightness": 3}})
        self.assertEqual(v2.read_look({})["subtitle_preset"], "editorial")
        self.assertEqual(v2.read_look({"look": {"accent": "#3366ff"}})["accent"], "#3366ff")
        with self.assertRaises(v2.ToolkitError):
            v2.read_look({"look": {"subtitle_preset": "pop"}})   # removed styles are refused
        got = v2.read_look({"look": {"subtitle_preset": "custom", "custom": {"position": "middle"},
                                     "word_styles": {"0:2": {"color": "accent"}}}})
        self.assertEqual(got["custom"]["position"], "middle")
        self.assertEqual(got["word_styles"], {(0, 2): {"color": "accent"}})
        with self.assertRaises(v2.ToolkitError):
            v2.read_look({"look": {"word_styles": {"0:2": {"size": 5}}}})


LIB_SUBS = {"version": 1, "language": "uk", "segments": [
    {"start": 0.2, "end": 2.8, "parts": [{"text": "коли ти", "style": "normal"}, {"text": "вчиш роками", "style": "gold"},
                                         {"text": "а говорити страшно", "style": "normal"},
                                         {"text": "без результату", "style": "script"}]},
    {"start": 3.0, "end": 5.8, "parts": [{"text": "ти просто", "style": "normal"}, {"text": "втомилася", "style": "gold"},
                                         {"text": "і це нормально", "style": "normal"}]}]}


class RefCopyTests(unittest.TestCase):
    """Exact copy of a reference subtitle: measured look, keyframe motion and the comparison."""

    SUBS = {"segments": [{"start": 0.5, "end": 2.0, "parts": [{"text": "Вчись щодня", "style": "normal"}]}]}

    def ass(self, custom, subs=None):
        return look.subtitle_preset_ass("custom", subs or self.SUBS, None, {}, lambda t: t, v2.vt.ass_time,
                                        v2.vt.ass_escape, custom=custom, fps=30)

    def test_exact_look_values_reach_the_style(self):
        c = {"family": "DejaVu Sans Bold", "weight": 700, "color": "#FFD400", "size_px": 96, "outline_px": 6,
             "outline_color": "#000000", "shadow_x": 4, "shadow_y": 4, "shadow_alpha": 0.5, "spacing": 2,
             "center": [0.5, 0.7]}
        ass = self.ass(c)
        style = [l for l in ass.splitlines() if l.startswith("Style:")][0].split(",")
        self.assertEqual(style[1], "DejaVu Sans Bold")    # the full name picks the weight
        self.assertEqual(style[2], "96")
        self.assertEqual(style[7], "0")                   # Bold field off with a full name
        self.assertEqual(style[10], "6.0")                # outline px
        self.assertIn("\\xshad4", ass)
        self.assertIn("\\yshad4", ass)
        self.assertIn("\\fsp2", ass)
        self.assertIn("\\pos(540", ass)                    # centre of the reference block
        for bad in ({"family": "Rubik; drop"}, {"family": "Rubik", "weight": 850}, {"size_px": 5},
                    {"outline_px": 31}, {"center": [1.2, 0.5]}, {"outline_color": "black"}):
            with self.assertRaises(ValueError, msg=bad):
                look.custom_style(bad)

    def test_motion_validation(self):
        self.assertIsNone(look.motion.motion_style(None))
        m = look.motion.motion_style({"unit": "word", "enter": "pop"})
        self.assertEqual(m["enter"], "pop")
        for bad in ({"unit": "line"}, {"unit": "word", "enter": "slide_up"}, {"enter_ms": 5000},
                    {"curve": {"unit": "letter"}}, {"curve": {"enter": [{"t": 50}, {"t": 10}]}},
                    {"curve": {"enter": [{"t": 0, "o": 2}]}}, {"curve": {"text_height": 2}}):
            with self.assertRaises(ValueError, msg=bad):
                look.motion.motion_style(bad)
        cv = look.motion.motion_style({"curve": {"enter": [{"t": 0, "o": 0, "dy": 0.5}, {"t": 100, "o": 1}]}})["curve"]
        self.assertEqual(cv["enter"][0]["s"], 1.0)        # missing keys take their defaults
        mid = look.motion.at(cv["enter"], 50)
        self.assertAlmostEqual(mid["o"], 0.5)
        self.assertAlmostEqual(mid["dy"], 0.25)

    def test_frame_steps_cover_every_frame_once(self):
        steps = look.motion.frame_steps(0.5, 0.7, 30)
        self.assertEqual([round(ft * 30) for _, _, ft in steps], [15, 16, 17, 18, 19, 20])
        self.assertAlmostEqual(steps[0][0], 0.5)
        self.assertAlmostEqual(steps[-1][1], 0.7)
        for (_, b, _), (a, _, _) in zip(steps, steps[1:]):
            self.assertAlmostEqual(a, b)                  # no gaps, no overlaps
        self.assertEqual(look.motion.frame_steps(1.0, 1.0, 30), [])

    def test_group_curve_draws_one_event_per_frame(self):
        curve = {"unit": "group", "enter": [{"t": 0, "o": 0, "s": 0.6, "dy": 0.8}, {"t": 200, "o": 1, "s": 1, "dy": 0}],
                 "exit": [{"t": 0, "o": 1}, {"t": 100, "o": 0}], "text_height": 70}
        ass = self.ass({"family": "DejaVu Sans Bold", "center": [0.5, 0.7], "motion": {"curve": curve}})
        lines = [l for l in ass.splitlines() if l.startswith("Dialogue:")]
        self.assertGreaterEqual(len(lines), 6 + 1 + 3)   # 6 enter frames, the still text, ~3 exit frames
        self.assertIn("\\fscx60.0", lines[0])             # starts small
        self.assertIn("\\alpha&HFF&", lines[0])           # and invisible
        self.assertTrue(any("\\fscx100.0" in l for l in lines[1:8]))
        self.assertEqual(sum(l.count("Вчись") for l in lines), len(lines))   # the approved words, unchanged

    def test_word_curve_hides_the_other_words(self):
        curve = {"unit": "word", "timing": "fixed", "stagger_ms": [0, 300],
                 "word_enter": [{"t": 0, "o": 0}, {"t": 100, "o": 1}], "text_height": 70}
        ass = self.ass({"family": "DejaVu Sans Bold", "center": [0.5, 0.7], "motion": {"curve": curve}})
        lines = [l for l in ass.splitlines() if l.startswith("Dialogue:")]
        self.assertTrue(any("\\alpha&HFF&\\t(" in l for l in lines))   # the still text waits for each word
        self.assertGreaterEqual(len(lines), 1 + 2 * 3)

    @unittest.skipUnless(HAS_FFMPEG, "ffmpeg not installed")
    def test_measure_look_finds_colour_outline_and_shadow(self):
        np = v2.reftext.np
        ass = ("[Script Info]\nScriptType: v4.00+\nPlayResX: 900\nPlayResY: 300\n\n[V4+ Styles]\n"
               "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, "
               "Italic, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
               "Style: T,DejaVu Sans,110,&H0000D4FF,&H0000D4FF,&H00000000,&H80000000,1,0,1,5,0,5,0,0,0,1\n\n"
               "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
               "Dialogue: 0,0:00:00.00,0:00:01.00,T,,0,0,0,,{\\xshad4\\yshad4}ВЧИСЬ\n")
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "t.ass").write_text(ass, encoding="utf-8")
            for name, vf in (("empty.png", "null"), ("text.png", "ass=t.ass")):
                subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "color=c=0x285AA0:s=900x300:d=1",
                                "-vf", vf, "-frames:v", "1", name], cwd=tmp, check=True)
            img, empty = (np.asarray(v2.reftext.Image.open(Path(tmp, n)).convert("RGB")) for n in ("text.png", "empty.png"))
        m = v2.reftext.measure_look(img, empty)
        r, g, b = (int(m["text_color"][i:i + 2], 16) for i in (1, 3, 5))
        self.assertLess(max(abs(r - 255), abs(g - 212), abs(b - 0)), 24, m["text_color"])
        self.assertLessEqual(abs(m["outline_px"] - 5), 1, m)
        self.assertTrue(all(abs(v - 4) <= 1 for v in m["shadow_offset_px"]), m["shadow_offset_px"])   # ±1 px
        self.assertFalse(m["plate"])
        self.assertEqual(m["lines"], 1)

    def test_compare_tracks_finds_the_time_shift(self):
        a = [{"o": 0.0}] * 3 + [{"o": o, "dx": 0, "dy": 0.5 - o / 2, "s": 0.6 + 0.4 * o, "r": 0}
                                 for o in (0.25, 0.5, 0.75, 1, 1, 1)]
        b = [{"o": 0.0}] + a                               # the same motion, one frame later
        res = v2.reftext.compare_tracks(a, b, 30)
        self.assertEqual(res["time_shift_ms"], 33)
        self.assertLess(res["o"], 0.01)
        self.assertEqual(res["dy"], 0.0)

    def test_ref_commands_are_offered(self):
        parser = v2.build_parser()
        cmds = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction)).choices
        self.assertIn("--custom", cmds["style-samples"].format_help())
        for name in ("ref-look", "ref-motion", "ref-compare"):
            self.assertIn(name, cmds)




class RefEditTests(unittest.TestCase):
    """Editing of a reference: cuts, transitions, zooms, cutaways, effects; and the plan for the person's video.
    Synthetic frames only (coloured textures with discs), built in memory at the analysis size."""

    W, H, FPS = 108, 192, 30

    @classmethod
    def setUpClass(cls):
        try:
            import numpy as np
            from PIL import Image, ImageFilter
        except ImportError:
            raise unittest.SkipTest("numpy/Pillow not installed")
        cls.np, cls.Image, cls.ImageFilter = np, Image, ImageFilter
        cls.re = v2.refedit
        cls.rng = np.random.default_rng(1)

    def scene(self, seed, tint):
        np, Image = self.np, self.Image
        r = np.random.default_rng(seed)
        a = np.asarray(Image.fromarray((r.random((12, 7, 3)) * 255).astype(np.uint8))
                       .resize((self.W * 2, self.H * 2), Image.BICUBIC)).astype(np.float32) * 0.6 + np.array(tint) * 0.4
        yy, xx = np.mgrid[0:self.H * 2, 0:self.W * 2]
        for _ in range(6):
            cx, cy, rr = r.integers(0, self.W * 2), r.integers(0, self.H * 2), r.integers(10, 40)
            a[(xx - cx) ** 2 + (yy - cy) ** 2 < rr * rr] = r.random(3) * 255
        return a.clip(0, 255)

    def view(self, img, s=1.0, cx=0.5, cy=0.5):
        np = self.np
        if s != 1.0:
            img = np.stack([self.re.zoom_crop(img[..., c], s, cx, cy) for c in range(3)], -1)
        return np.asarray(self.Image.fromarray(img.clip(0, 255).astype(np.uint8)).resize((self.W, self.H), self.Image.BILINEAR)).astype(np.float32)

    def hold(self, frames, img, sec, s=1.0, cx=0.5, cy=0.5):
        v = self.view(img, s, cx, cy)
        for _ in range(int(sec * self.FPS)):
            frames.append((v + self.rng.normal(0, 0.7, v.shape)).clip(0, 255))

    def analyse(self, frames):
        return self.re.analyse_frames(self.np.stack(frames).astype(self.np.uint8), self.FPS)

    def test_cuts_jump_zoom_dissolve_dip_flash_push_and_circle(self):
        np = self.np
        A, B, C, D, E = (self.scene(i, t) for i, t in enumerate(
            [(200, 60, 40), (30, 90, 200), (40, 180, 60), (220, 200, 40), (120, 40, 160)], start=1))
        f: list = []
        self.hold(f, A, 2.0)
        self.hold(f, B, 1.5)                               # hard cut at 2.0
        self.hold(f, B, 1.5, 1.2, 0.5, 0.4)                # punch-in by a cut at 3.5
        b, c = self.view(B, 1.2, 0.5, 0.4), self.view(C)
        for i in range(15):                                 # dissolve 0.5 s
            al = 1 - (i + 1) / 16
            f.append(al * b + (1 - al) * c)
        self.hold(f, C, 1.5)
        d = self.view(D)
        for i in range(8):
            f.append(c * (1 - (i + 1) / 8))                 # dip to black
        for i in range(8):
            f.append(d * ((i + 1) / 8))
        self.hold(f, D, 1.0)
        f.append(np.full((self.H, self.W, 3), 250.0))      # one white flash frame inside the shot
        self.hold(f, D, 1.0)
        n = int(2.5 * self.FPS)
        for i in range(n):                                  # eased smooth push 1.0 → 1.25
            p = i / (n - 1)
            f.append(self.view(E, 1 + 0.25 * p * p * (3 - 2 * p)))
        yy, xx = np.mgrid[0:self.H, 0:self.W]
        mask = (xx - self.W / 2) ** 2 + (yy - self.H * 0.4) ** 2 < (self.W * 0.38) ** 2
        for _ in range(45):                                 # the speaker in a circle on a pink background
            fr = np.ones((self.H, self.W, 3)) * np.array([242, 100, 140.0])
            fr[mask] = self.view(A)[mask]
            f.append(fr)
        self.hold(f, C, 1.5)
        an = self.analyse(f)
        types = [(round(t["at"], 1), t["type"]) for t in an["transitions"]]
        self.assertEqual([t for _, t in types], ["cut", "cut", "dissolve", "dip", "cut", "cut", "cut"], types)
        self.assertEqual(an["transitions"][1].get("same_scene"), "jump_zoom_in")
        [jz] = an["zooms"]["at_cuts"]
        self.assertAlmostEqual(jz["factor"], 1.2, delta=0.03)
        dis = an["transitions"][2]
        self.assertAlmostEqual(dis["length_s"], 0.5, delta=0.1)
        self.assertAlmostEqual(an["transitions"][3]["length_s"], 0.53, delta=0.1)
        self.assertEqual([round(x["at"], 2) for x in an["effects"]["found"] if x["effect"] == "flash_frame"], [8.53])
        [push] = an["zooms"]["inside_shots"]                # the flash frame is not a zoom
        self.assertEqual(push["kind"], "push_in")
        self.assertAlmostEqual(push["factor"], 1.25, delta=0.03)
        self.assertEqual(push["easing"], "eased")
        framed = [c for c in an["cutaways"] if c["role"] == "framed"]
        self.assertEqual(len(framed), 1)
        self.assertEqual(framed[0]["frame"]["kind"], "circle")
        self.assertEqual(framed[0]["frame"]["background"], "#F2648C")
        self.assertFalse([x for x in an["effects"]["found"] if x["effect"] == "freeze_or_still"])  # still shots are not freezes
        rc = self.re.recipe(an)
        self.assertEqual(rc["zooms"]["style"], "step")
        self.assertEqual(rc["zooms"]["levels"], [1.2])
        self.assertEqual(rc["transitions"]["studio"], {"dissolve": "dissolve", "dip": "dip"})
        self.assertEqual(rc["look"]["flash_frames"], 1)
        self.assertTrue(any(line.startswith("Transitions: dissolve") for line in self.re.describe(rc)))
        json.dumps(an, default=float)

    def test_whip_iris_zoom_and_wipe(self):
        np, IF = self.np, self.ImageFilter
        A, B, C, D, E = (self.scene(i, t) for i, t in enumerate(
            [(200, 60, 40), (30, 90, 200), (40, 180, 60), (220, 200, 40), (120, 40, 160)], start=1))
        blur = lambda a: np.asarray(self.Image.fromarray(a.clip(0, 255).astype(np.uint8)).filter(IF.BoxBlur(2))).astype(np.float32)
        f: list = []
        self.hold(f, A, 1.5)
        strip = np.concatenate([self.view(A), self.view(B)], 1)
        for i in range(8):                                  # whip: eased slide with horizontal motion blur
            x = int(self.W * (0.5 - 0.5 * np.cos(np.pi * (i + 1) / 9)))
            fr = strip[:, x:x + self.W]
            f.append(np.mean([np.roll(fr, j, 1) for j in range(-6, 6)], 0))
        self.hold(f, B, 1.5)
        b, c = self.view(B), self.view(C)
        yy, xx = np.mgrid[0:self.H, 0:self.W]
        for i in range(12):                                 # iris from the centre
            fr = b.copy()
            m = np.hypot(xx - self.W / 2, yy - self.H / 2) < np.hypot(self.W / 2, self.H / 2) * (i + 1) / 13
            fr[m] = c[m]
            f.append(fr)
        self.hold(f, C, 1.5)
        for i in range(5):                                  # zoom transition: blurred punch through the cut
            f.append(blur(self.view(C, 1 + 0.4 * (i + 1) / 5)))
        for i in range(5):
            f.append(blur(self.view(D, max(1.0, 1.4 - 0.4 * (i + 1) / 5))))
        self.hold(f, D, 1.5)
        d, e = self.view(D), self.view(E)
        for i in range(10):                                 # wipe from the left
            fr = d.copy()
            x = int(self.W * (i + 1) / 11)
            fr[:, :x] = e[:, :x]
            f.append(fr)
        self.hold(f, E, 1.5)
        an = self.analyse(f)
        self.assertEqual([t["type"] for t in an["transitions"]], ["whip", "iris", "zoom", "wipe"])
        self.assertEqual(an["transitions"][0]["detail"]["direction"], "left")
        self.assertEqual(an["zooms"]["inside_shots"], [])  # the zoom transition's frames are not a zoom in a shot
        rc = self.re.recipe(an)
        self.assertEqual(rc["transitions"]["studio"]["wipe"], "whip")
        self.assertTrue(any("wipe" in n for n in rc["not_reproduced"]))

    RECIPE = {"from": {"name": "ref.mp4", "duration": 15.0},
              "rhythm": {"avg_shot_s": 2.0, "median_shot_s": 2.0, "cuts_per_10s": 5, "pace": "medium", "shots_in_first_3s": 2},
              "transitions": {"share": {"cut": 0.5, "dissolve": 0.5}, "hard_cut_share": 0.5, "length_s": {"dissolve": 0.5},
                              "studio": {"dissolve": "dissolve"}},
              "zooms": {"style": "step", "jump_zooms_per_10s": 2.0, "jump_cuts_per_10s": 0, "levels": [1.18, 1.4],
                        "smooth_moves_per_10s": 0, "smooth_factor": None, "smooth_length_s": None, "smooth_easing": {},
                        "drift": False, "drift_factor": None},
              "cutaways": {"insert_share_of_time": 0.2, "inserts_per_10s": 1.0, "insert_length_s": 1.5,
                           "framed": [{"kind": "circle", "background": "#112233", "length": 2.0}]},
              "look": {"brightness": 0.45, "contrast": 0.2, "saturation": 0.0, "warmth": 0.1, "black_white": True,
                       "vignette": 0.3, "grain": 0.0, "flash_frames": 0},
              "not_reproduced": []}

    def test_plan_from_recipe_uses_only_real_cuts_and_studio_ranges(self):
        cuts = [4.0, 8.2, 12.5]
        phrases = [1.9, 6.1, 10.2, 14.4, 16.3]
        gaps = [x / 4 for x in range(4, 76)]
        prop = self.re.plan_from_recipe(self.RECIPE, output_duration=19.0, cut_points=cuts, phrase_ends=phrases,
                                        to_source=lambda t: t + 1.0, own_look={"brightness": 0.5, "contrast": 0.2,
                                                                                "saturation": 0.4, "warmth": 0.0},
                                        interrupts_allowed=lambda a, b: True, word_gaps=gaps)
        self.assertTrue(prop["moments"])
        gapsm = [b - a for a, b in zip(prop["moments"], prop["moments"][1:])]
        self.assertTrue(all(1.0 <= g <= 3.3 for g in gapsm), gapsm)
        for tr in prop["transitions"]:
            self.assertIn(tr["at"], cuts)                  # transitions only on real cuts
            self.assertEqual((tr["type"], tr["duration"]), ("dissolve", 0.5))
        self.assertTrue(prop["zoom_events"])
        for z in prop["zoom_events"]:
            self.assertLessEqual(z["zoom"], 1.25)          # the studio's zoom range
            self.assertNotIn("ramp", z)                    # step style
        self.assertIn({"type": "circle", "start": prop["effects"][0]["start"], "end": prop["effects"][0]["end"],
                       "color": "#112233"}, prop["effects"])
        self.assertTrue(all(s["mode"] == "full" for s in prop["insert_slots"]))
        lk = prop["look"]
        self.assertFalse(lk["smooth_zoom"])
        self.assertEqual(lk["saturation"], 0.0)            # black & white
        self.assertEqual(lk["vignette"], 0.6)
        self.assertNotIn("contrast", lk)                   # same contrast: no change
        self.assertTrue(0.8 <= lk["brightness"] <= 1.2)    # gentle: half-way, clamped

    def test_studio_additions_flash_duration_grade_and_ramp(self):
        tl = [{"start": 0.0, "end": 3.0, "zoom": 1}, {"start": 5.0, "end": 9.0, "zoom": 1}]
        [tr] = v2.transitions.validate([{"type": "flash", "at": 3.0, "duration": 0.3}], tl, 10.0, 7.0, v2.ToolkitError)
        self.assertEqual(tr["half"], 0.15)
        self.assertTrue(any("eq=brightness='0.9" in f for f in v2.transitions.main_filters([tr])))
        for bad in (0.05, 3.0, "x"):
            with self.assertRaises(v2.ToolkitError):
                v2.transitions.validate([{"type": "dissolve", "at": 3.0, "duration": bad}], tl, 10.0, 7.0, v2.ToolkitError)
        self.assertIsNone(look.color_filter(1.0, 1.0))
        cf = look.color_filter(1.0, 1.0, 0.0, 0.4)
        self.assertIn("eq=saturation=0.000", cf)
        self.assertIn("colorbalance=rm=0.100", cf)
        self.assertEqual(look.finish_filter(0.5, 0.0), "vignette=angle=0.650")
        self.assertIn("noise=alls=", look.finish_filter(0.0, 1.0))
        for bad in ((3.0, 0.0), (1.0, 2.0)):
            with self.assertRaises(ValueError):
                look.color_filter(1.0, 1.0, *bad)
        with self.assertRaises(v2.ToolkitError):
            v2.read_look({"look": {"vignette": 2}})
        # a measured ramp: the push starts at the event start and lasts the ramp
        expr = look.smooth_zoom_expr([(1.0, 3.0, 1.2, 2.0)])
        self.assertAlmostEqual(eval_zoom(expr, 1.0), 1.0, places=3)
        self.assertAlmostEqual(eval_zoom(expr, 2.0), 1.1, places=3)
        self.assertAlmostEqual(eval_zoom(expr, 2.95), 1.2, delta=0.01)
        self.assertAlmostEqual(eval_zoom(expr, 3.1), 1.0, places=3)
        # the default (no ramp) is unchanged
        self.assertEqual(look.smooth_zoom_expr([(1.0, 3.0, 1.2)]), look.smooth_zoom_expr([(1.0, 3.0, 1.2, None)]))

    @unittest.skipUnless(HAS_FFMPEG, "ffmpeg not installed")
    def test_ref_edit_and_plan_commands(self):
        np = self.np
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            A, B = self.scene(1, (200, 60, 40)), self.scene(2, (30, 90, 200))
            f: list = []
            self.hold(f, A, 1.5)
            self.hold(f, B, 1.5)
            self.hold(f, B, 1.5, 1.2)
            self.hold(f, A, 1.5)
            proc = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s",
                                     f"{self.W}x{self.H}", "-r", str(self.FPS), "-i", "-", "-c:v", "libx264", "-pix_fmt",
                                     "yuv420p", "-crf", "18", str(t / "ref.mp4")], stdin=subprocess.PIPE)
            proc.communicate(np.stack(f).clip(0, 255).astype(np.uint8).tobytes())
            r = subprocess.run([sys.executable, str(SCRIPT), "ref-edit", "--input", str(t / "ref.mp4"), "--out-dir", str(t / "o")],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr[-1500:])
            self.assertIn("Rhythm:", r.stdout)
            for name in ("edit.json", "recipe.json", "events.png"):
                self.assertTrue((t / "o" / name).is_file(), name)
            subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                            "testsrc2=s=360x640:r=30:d=8", "-f", "lavfi", "-i", "sine=duration=8", "-shortest", "-c:v",
                            "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(t / "src.mp4")], check=True)
            (t / "plan.json").write_text(json.dumps({"version": 1, "fps": 30, "cuts": [{"start": 3.0, "end": 3.4}],
                                                     "zoom_events": [], "titles": []}))
            r = subprocess.run([sys.executable, str(SCRIPT), "ref-edit-plan", "--recipe", str(t / "o" / "recipe.json"),
                                "--input", str(t / "src.mp4"), "--plan", str(t / "plan.json"), "--output", str(t / "p.json")],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr[-1500:])
            plan = json.loads((t / "p.json").read_text())
            self.assertEqual(plan["cuts"], [{"start": 3.0, "end": 3.4}])    # the person's cuts are kept
            self.assertIn("insert_slots", plan["ref_edit"])
            self.assertTrue(plan["zoom_events"])


class LibraryStyleTests(unittest.TestCase):
    lib = look.library_styles

    def blocks(self, style, subs=LIB_SUBS, to_out=lambda t: t):
        return self.lib.layout(style, look.word_timings(subs, None), to_out)

    def ass(self, style, accent="gold"):
        return look.subtitle_preset_ass(style, LIB_SUBS, None, {}, lambda t: t, v2.vt.ass_time, v2.vt.ass_escape,
                                        accent=accent)

    def test_roles_follow_approved_marks(self):
        [b1, b2] = self.blocks("case")
        self.assertEqual([(l["role"], l["text"], l["colour"]) for l in b1["lines"]],
                         [("thin", "коли ти", "text"), ("bold", "ВЧИШ РОКАМИ", "accent"),
                          ("thin", "а говорити страшно", "text"), ("plate", "без результату", "bar_text")])
        self.assertEqual((b1["start"], b1["end"]), (0.2, 2.8))
        self.assertEqual(b1["lines"][0]["t"], 0.2)
        times = [l["t"] for l in b1["lines"]]
        self.assertEqual(times, sorted(times))           # each line appears on its first word and stays
        stack = self.blocks("stack")[0]["lines"]
        self.assertEqual({l["colour"] for l in stack}, {"text"})   # «Стос» has no accent colour
        self.assertEqual(self.blocks("type_script")[0]["lines"][-1]["role"], "script")

    def test_block_is_left_aligned_above_the_caption_zone(self):
        for style in set(self.lib.STYLES) - {"poster"}:      # «Афіша» has its own layout (test_poster_layout)
            for b in self.blocks(style):
                self.assertLessEqual(len(b["lines"]), self.lib.MAX_LINES)
                self.assertEqual({l["x"] for l in b["lines"]}, {self.lib.SIDE}, style)
                last = b["lines"][-1]
                self.assertAlmostEqual(last["y"] + last["h"], self.lib.BOTTOM, delta=0.5)
                for l in b["lines"]:
                    self.assertLessEqual(l["w"], self.lib.USABLE)

    def test_poster_layout(self):
        [b1, b2] = self.blocks("poster")
        lines = b1["lines"]
        self.assertEqual([(l["role"], l["text"]) for l in lines],
                         [("thin", "коли"), ("thin", "ти"), ("bold", "ВЧИШ РОКАМИ"), ("thin", "а говорити"),
                          ("thin", "страшно"), ("script", "без результату")])
        self.assertEqual(lines[0]["y"], self.lib.POSTER_TOP)          # the block hangs from the top of the frame
        self.assertEqual(lines[0]["x"], self.lib.SIDE)                # a thin line is split to both edges
        self.assertAlmostEqual(lines[1]["x"] + lines[1]["w"], self.lib.W - self.lib.SIDE, delta=0.5)
        bold = lines[2]
        self.assertAlmostEqual(bold["x"] + bold["w"] / 2, self.lib.W / 2, delta=0.5)
        self.assertEqual(bold["colour"], "accent")
        self.assertEqual((bold["family"], lines[-1]["family"]), ("Oswald", "Marck Script"))
        for b in (b1, b2):
            for l in b["lines"]:
                self.assertGreaterEqual(l["x"], self.lib.SIDE - 0.5)
                self.assertLessEqual(l["x"] + l["w"], self.lib.W - self.lib.SIDE + 0.5)
                self.assertLess(l["y"] + l["h"], self.lib.BOTTOM)    # clear of the caption zone
        self.assertTrue({"Oswald", "Marck Script"} <= set(self.lib.required_fonts()))
        ass = self.ass("poster", accent="red")
        self.assertIn("\\fnOswald", ass)
        self.assertIn("\\fnMarck Script", ass)
        self.assertIn(look.ass_color(look.ACCENTS["red"]["hex"]), ass)

    def test_long_subtitle_starts_a_new_block(self):
        words = " ".join(f"слово{i}" for i in range(30))
        subs = {"segments": [{"start": 0.0, "end": 6.0, "parts": [{"text": words, "style": "normal"}]}]}
        blocks = self.blocks("case", subs)
        self.assertGreater(len(blocks), 1)
        for a, b in zip(blocks, blocks[1:]):
            self.assertEqual(a["end"], b["start"])        # the old block disappears when the new one starts
        self.assertEqual(blocks[-1]["end"], 6.0)

    def test_cut_time_is_applied(self):
        [b1, _] = self.blocks("case", to_out=lambda t: t - 0.1)
        self.assertEqual(b1["start"], 0.1)

    def test_motions_named_in_the_library(self):
        anim = lambda style: [l["anim"]["type"] for l in self.blocks(style)[0]["lines"]]
        self.assertEqual(anim("case"), ["none", "none", "none", "slide_left"])
        self.assertEqual(set(anim("type_script")), {"type", "wipe"})
        self.assertEqual(anim("stack")[0], "slide_fade")
        self.assertEqual(anim("label_explain"), ["shift_up", "rise", "shift_up", "unfold_rtl"])

    def test_ass_holds_the_timed_motions(self):
        case = self.ass("case", accent="red")
        self.assertIn("\\move(", case)
        self.assertIn("ВЧИШ РОКАМИ", case)
        self.assertIn("Style: P,Inter SemiBold", case)            # the plate is an opaque box
        self.assertIn(",3,16,0,7,", case)
        self.assertIn(look.ass_color(look.ACCENTS["red"]["hex"]), case)
        typed = self.ass("type_script")
        self.assertIn("\\alpha&HFF&\\t(0,1,\\alpha&H00&)", typed)   # letters typed one by one
        self.assertIn("\\t(0,380,\\clip(", typed)                       # the handwritten word is wiped in
        self.assertIn("\\fnGreat Vibes", typed)
        label = self.ass("label_explain")
        self.assertIn("\\fad(185,0)", label)
        self.assertIn("\\t(0,367,\\clip(", label)
        self.assertEqual(case.count("Dialogue:"), sum(len(b["lines"]) for b in self.blocks("case")))

    def test_preview_matches_layout(self):
        blocks = self.blocks("stack")
        prev = self.lib.preview(blocks)
        self.assertEqual(len(prev), len(blocks))
        self.assertEqual(set(prev[0]["lines"][0]), {"t", "role", "colour", "text", "x", "y", "size", "w", "h", "anim"})
        self.assertEqual([l["text"] for l in prev[0]["lines"]], [l["text"] for l in blocks[0]["lines"]])

    def test_read_look_accepts_library_styles(self):
        for style in self.lib.STYLES:
            self.assertEqual(v2.read_look({"look": {"subtitle_preset": style}})["subtitle_preset"], style)
        self.assertEqual(set(self.lib.required_fonts()) - set(look.required_fonts("case", LIB_SUBS)), set())

    def test_style_preview_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            (t / "subs.json").write_text(json.dumps(LIB_SUBS, ensure_ascii=False), encoding="utf-8")
            (t / "plan.json").write_text(json.dumps({"version": 1, "fps": 30, "cuts": [{"start": 0.0, "end": 0.1}],
                                                     "zoom_events": [], "titles": []}), encoding="utf-8")
            r = subprocess.run([sys.executable, str(SCRIPT), "style-preview", "--subtitles", str(t / "subs.json"),
                                "--plan", str(t / "plan.json"), "--output", str(t / "styles.json")],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr[-2000:])
            data = json.loads((t / "styles.json").read_text(encoding="utf-8"))
            self.assertEqual(set(data["styles"]), set(self.lib.STYLES))
            self.assertAlmostEqual(data["styles"]["case"][0]["start"], 0.1, places=3)   # on the output timeline

    @unittest.skipUnless(HAS_FFMPEG, "ffmpeg not installed")
    def test_render_every_library_style(self):
        if look.missing_fonts(look.library_styles.required_fonts()):
            self.skipTest("library fonts not installed (v2/setup_fonts.sh)")
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                            "color=c=0x303030:s=720x1280:r=30:d=6", "-f", "lavfi", "-i", "sine=duration=6", "-shortest",
                            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(t / "source.mp4")], check=True)
            (t / "subs.json").write_text(json.dumps(LIB_SUBS, ensure_ascii=False), encoding="utf-8")
            subprocess.run([sys.executable, str(v2.V1_SCRIPT), "approve", "--source", str(t / "source.mp4"),
                            "--subtitles", str(t / "subs.json"), "--approval", str(t / "approval.json"),
                            "--confirm-user-approval"], check=True, capture_output=True)
            luma = lambda f, at, crop="760:420:140:1000": float(subprocess.run(
                ["ffmpeg", "-hide_banner", "-ss", str(at), "-i", str(f), "-frames:v", "1", "-vf",
                 f"crop={crop},signalstats,metadata=print:key=lavfi.signalstats.YMAX", "-f", "null", "-"],
                capture_output=True, text=True).stderr.split("YMAX=")[1].split()[0])
            for style in self.lib.STYLES:
                plan = {"version": 1, "fps": 30, "cuts": [], "zoom_events": [], "titles": [],
                        "look": {"subtitle_preset": style}}
                (t / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
                out = t / f"{style}.mp4"
                r = subprocess.run([sys.executable, str(SCRIPT), "render", "--input", str(t / "source.mp4"),
                                    "--plan", str(t / "plan.json"), "--approval", str(t / "approval.json"),
                                    "--subtitles", str(t / "subs.json"), "--output", str(out)],
                                   capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, (style, r.stderr[-2000:]))
                crop = "540:280:90:260" if style == "poster" else "760:420:140:1000"   # «Афіша» sits near the top
                self.assertGreater(luma(out, 2.5, crop), luma(out, 2.9, crop) + 60, style)   # text in the block, gone after it

    @unittest.skipUnless(HAS_FFMPEG, "ffmpeg not installed")
    def test_style_demo_shows_all_styles_in_motion(self):
        if look.missing_fonts(look.library_styles.required_fonts()):
            self.skipTest("library style fonts not installed (bash VIDEO-EDITING-TOOLKIT/v2/setup_fonts.sh)")
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "demo.mp4"
            subprocess.run([sys.executable, str(Path(v2.__file__)), "style-demo", "--accent", "#7a3e5c", "--output", str(out)],
                           check=True, capture_output=True)
            probe = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=width,height:format=duration",
                                               "-of", "json", str(out)], check=True, capture_output=True, text=True).stdout)
            self.assertGreater(probe["streams"][0]["width"], probe["streams"][0]["height"] / 2)
            self.assertGreater(float(probe["format"]["duration"]), 5)

    def test_style_samples_for_the_chat(self):
        if look.missing_fonts(look.library_styles.required_fonts()):
            self.skipTest("library style fonts not installed (bash VIDEO-EDITING-TOOLKIT/v2/setup_fonts.sh)")
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                            "color=c=0x303030:s=720x1280:r=30:d=6", "-f", "lavfi", "-i", "sine=duration=6", "-shortest",
                            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(t / "source.mp4")], check=True)
            (t / "subs.json").write_text(json.dumps(LIB_SUBS, ensure_ascii=False), encoding="utf-8")
            subprocess.run([sys.executable, str(v2.V1_SCRIPT), "approve", "--source", str(t / "source.mp4"),
                            "--subtitles", str(t / "subs.json"), "--approval", str(t / "approval.json"),
                            "--confirm-user-approval"], check=True, capture_output=True)
            (t / "plan.json").write_text(json.dumps({"version": 1, "fps": 30, "cuts": [], "zoom_events": [], "titles": [],
                                                     "look": {"subtitle_preset": "editorial"}}), encoding="utf-8")
            out = t / "samples"
            r = subprocess.run([sys.executable, str(SCRIPT), "style-samples", "--input", str(t / "source.mp4"),
                                "--plan", str(t / "plan.json"), "--approval", str(t / "approval.json"),
                                "--subtitles", str(t / "subs.json"), "--accent", "#7A3E5C", "--styles", "case,stack",
                                "--at", "0.5", "--length", "3", "--out-dir", str(out)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr[-2000:])
            data = json.loads((out / "samples.json").read_text(encoding="utf-8"))
            self.assertEqual([d["style"] for d in data["samples"]], ["case", "stack"])
            self.assertEqual(data["accent"], "#7A3E5C")
            for st in ("case", "stack"):
                info = v2.vt.probe_video(out / f"{st}.mp4")
                self.assertEqual((info["video"]["width"], info["video"]["height"]), (540, 960))
                self.assertAlmostEqual(float(info["duration_seconds"]), 3.0, delta=0.15)
                self.assertTrue((out / f"{st}.png").exists())
            self.assertTrue((out / "sheet.png").exists())
            self.assertEqual(sorted(p.name for p in out.iterdir() if p.name.startswith(".")), [])
            # a wrong subtitle file is refused by the same render lock
            (t / "other.json").write_text(json.dumps({**LIB_SUBS, "segments": [{**LIB_SUBS["segments"][0], "parts": [{"text": "інший текст", "style": "normal"}]}] + LIB_SUBS["segments"][1:]}, ensure_ascii=False), encoding="utf-8")
            r = subprocess.run([sys.executable, str(SCRIPT), "style-samples", "--input", str(t / "source.mp4"),
                                "--plan", str(t / "plan.json"), "--approval", str(t / "approval.json"),
                                "--subtitles", str(t / "other.json"), "--accent", "#7A3E5C", "--out-dir", str(t / "x")],
                               capture_output=True, text=True)
            self.assertNotEqual(r.returncode, 0)

    @unittest.skipUnless(HAS_FFMPEG, "ffmpeg not installed")
    def test_page_data_gives_the_page_everything(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                            "color=c=0x303030:s=720x1280:r=30:d=6", "-f", "lavfi", "-i", "sine=duration=6", "-shortest",
                            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(t / "source.mp4")], check=True)
            (t / "subs.json").write_text(json.dumps(LIB_SUBS, ensure_ascii=False), encoding="utf-8")
            subprocess.run([sys.executable, str(v2.V1_SCRIPT), "approve", "--source", str(t / "source.mp4"),
                            "--subtitles", str(t / "subs.json"), "--approval", str(t / "approval.json"),
                            "--confirm-user-approval"], check=True, capture_output=True)
            (t / "plan.json").write_text(json.dumps({"version": 1, "fps": 30, "cuts": [{"start": 2.85, "end": 2.95}],
                                                     "zoom_events": [], "titles": []}), encoding="utf-8")
            out = t / "page"
            r = subprocess.run([sys.executable, str(SCRIPT), "page-data", "--input", str(t / "source.mp4"),
                                "--plan", str(t / "plan.json"), "--approval", str(t / "approval.json"),
                                "--subtitles", str(t / "subs.json"), "--version", "2", "--out-dir", str(out)],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr[-2000:])
            for name in ("clean.mp4", "subtitles.json", "styles.json", "cuts.json", "page-data.json"):
                self.assertTrue((out / name).exists(), name)
            self.assertFalse((out / "clean.full.mp4").exists())
            self.assertEqual(set(json.loads((out / "styles.json").read_text(encoding="utf-8"))["styles"]),
                             set(look.library_styles.STYLES))
            self.assertEqual(json.loads((out / "page-data.json").read_text(encoding="utf-8"))["version"], 2)
            dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                                        str(out / "source-audio.m4a")], capture_output=True, text=True).stdout)
            self.assertAlmostEqual(dur, 6.0, delta=0.15)   # the source before the 0.1 s cut, so cut edges can be heard
            info = v2.vt.probe_video(out / "clean.mp4")
            self.assertEqual((info["video"]["width"], info["video"]["height"]), (540, 960))
            self.assertTrue(info["has_audio"])
            self.assertAlmostEqual(float(info["duration_seconds"]), 5.9, delta=0.15)
            # no burned-in subtitles: the subtitle area stays as dark as the background while a subtitle is on
            ymax = float(subprocess.run(
                ["ffmpeg", "-hide_banner", "-ss", "2.5", "-i", str(out / "clean.mp4"), "-frames:v", "1", "-vf",
                 "signalstats,metadata=print:key=lavfi.signalstats.YMAX", "-f", "null", "-"],
                capture_output=True, text=True).stderr.split("YMAX=")[1].split()[0])
            self.assertLess(ymax, 90)


class CoverPageTests(unittest.TestCase):
    TL = [{"start": 0.0, "end": 2.0}, {"start": 3.0, "end": 6.0}]

    def test_output_time_maps_through_cuts(self):
        self.assertAlmostEqual(v2.cover.output_to_source(1.0, self.TL), 1.0)
        self.assertAlmostEqual(v2.cover.output_to_source(2.5, self.TL), 3.5)
        self.assertAlmostEqual(v2.cover.output_to_source(99, self.TL), 6.0)

    def test_frame_spec(self):
        page = {"bg": "frame", "at": 2.5, "darken": 0.3, "gradient": "bottom",
                "texts": [{"id": "title", "text": "Три вирази", "font": "sans", "weight": 850, "size": 999,
                           "color": "#ffcc00", "y": 500, "box": {"on": True, "color": "#000000", "opacity": 0.5}},
                          {"id": "sub", "text": "  ", "font": "script"},
                          {"id": "evil", "text": "x"}]}
        spec = v2.cover.page_to_spec(page, Path("/v.mp4"), self.TL)
        self.assertEqual(spec["background"], {"type": "video_frame", "video": "/v.mp4", "at": 3.5})
        self.assertEqual(spec["grid_crop"], "3:4")
        self.assertEqual(spec["gradient"], "bottom")
        self.assertEqual(len(spec["texts"]), 1)  # empty and unknown blocks are dropped
        t = spec["texts"][0]
        self.assertTrue(t["font"].endswith("Inter-Black.otf"))
        self.assertEqual((t["size"], t["color"], t["x"]), (240, "#FFCC00", 540))
        self.assertEqual(t["box"]["opacity"], 0.5)

    def test_refusals(self):
        with self.assertRaises(v2.cover.CoverPageError):
            v2.cover.page_to_spec({"bg": "frame", "texts": []}, Path("/v.mp4"), self.TL)
        with self.assertRaises(v2.cover.CoverPageError):
            v2.cover.page_to_spec({"bg": "photo", "texts": [{"id": "title", "text": "a"}]}, Path("/v.mp4"), self.TL)
        with self.assertRaises(v2.cover.CoverPageError):
            v2.cover.page_to_spec({"bg": "url", "texts": [{"id": "title", "text": "a"}]}, Path("/v.mp4"), self.TL)
        with self.assertRaises(v2.cover.CoverPageError):
            v2.cover.page_texts([{"id": "title", "text": "a" * 161}])

    def test_reel_cover(self):
        self.assertIsNone(v2.cover.reel_cover({"in_reel": False}, Path("/c.png")))
        self.assertEqual(v2.cover.reel_cover({"in_reel": True, "duration": 9}, Path("/c.png")),
                         {"image": "/c.png", "duration": 3.0})


class EffectTests(unittest.TestCase):
    """Motion Effects on the final timeline (first: checklist)."""

    def setUp(self):
        self.me = v2.motion()

    def eff(self, **kw):
        return {"type": "checklist", "start": 1.0, "end": 4.0, "items": ["Один", "Два", "Три"], **kw}

    def test_valid_checklist(self):
        [scene] = v2.effects.validate_effects([self.eff()], 10.0, [], self.me)
        self.assertEqual(scene["params"]["items"], ["Один", "Два", "Три"])
        self.assertEqual(scene["position"], "auto")
        self.assertAlmostEqual(scene["params"]["step"], 0.733, places=3)

    def test_refusals(self):
        card = {"start": 3.0, "end": 5.0, "mode": "card"}
        cases = [([self.eff(type="orbit")], []), ([self.eff(end=12.0)], []), ([self.eff(items=[])], []),
                 ([self.eff(items=["x"] * 6)], []), ([self.eff(items=["я" * 25])], []), ([self.eff(end=1.5)], []),
                 ([self.eff(position="left")], []), ([self.eff(), self.eff(start=3.5, end=7.0)], []),
                 ([self.eff()], [card])]
        for effects, inserts in cases:
            with self.assertRaises(v2.ToolkitError):
                v2.effects.validate_effects(effects, 10.0, inserts, self.me)
        # a full-screen cutaway may sit under the checklist
        v2.effects.validate_effects([self.eff()], 10.0, [{**card, "mode": "full"}], self.me)

    def test_source_window_follows_cuts(self):
        timeline = [{"start": 0.0, "end": 2.0, "zoom": 1}, {"start": 5.0, "end": 9.0, "zoom": 1}]
        self.assertEqual(v2.effects.source_window(timeline, 1.5, 4.0), (5.0, 7.0))
        self.assertEqual(v2.effects.source_window(timeline, 0.5, 1.0), (0.5, 1.0))
        self.assertIsNone(v2.effects.source_window(timeline, 7.0, 8.0))

    def test_face_moves_panel_down(self):
        [scene] = v2.effects.validate_effects([self.eff()], 10.0, [], self.me)
        face = {"x": 400, "y": 300, "w": 280, "h": 300, "score": 0.9}
        sampler = lambda src, a, b: {"status": "ok", "samples": 4, "frames_with_face": 4, "faces": [face], "model": "test"}
        note = v2.effects.place(scene, Path("/src.mp4"), [{"start": 0.0, "end": 10.0, "zoom": 1}], self.me, sampler)
        self.assertIn("moved below the face", note)
        self.assertGreater(scene["params"]["panel_y"], 700)

    def test_text_and_interrupt_effects(self):
        plan = [{"type": "typewriter", "start": 0.0, "end": 2.0, "text": "Тема ролика"},
                {"type": "circle", "start": 2.5, "end": 4.0},
                {"type": "punch", "start": 4.5, "end": 5.5, "text": "90%"},
                {"type": "word-swap", "start": 6.0, "end": 8.0, "text": "зубрити", "text2": "говорити"},
                {"type": "bg-only", "start": 8.5, "end": 10.5, "text": "Головне — практика", "color": "#111111"}]
        scenes = v2.effects.validate_effects(plan, 12.0, [], self.me, [{"start": 0.0, "end": 12.0, "zoom": 1}])
        self.assertEqual(scenes[1]["params"]["color"], v2.effects.DEFAULT_BG)
        self.assertEqual(scenes[1]["source_start"], 2.5)
        ass = v2.effects.text_ass(scenes, "#FFC95C", v2.vt.ass_time, v2.vt.ass_escape)
        self.assertEqual(ass.count("Dialogue:"), 1 + 1 + 2 + 1)  # typewriter, punch, word-swap x2, bg-only
        self.assertIn("\\c&H005CC9FF", ass)  # accent colour comes from the look
        self.assertIn("{\\alpha&HFF&", ass)  # letters of the typewriter appear one by one
        self.assertEqual(v2.effects.required_fonts(scenes), {"Inter SemiBold", "Inter Display Black"})

    def test_reference_text_effects(self):
        tl = [{"start": 0.0, "end": 12.0, "zoom": 1}]
        plan = [{"type": "number-badge", "start": 0.0, "end": 9.0, "text": "1"},
                {"type": "font-flicker", "start": 0.5, "end": 2.0, "text": "МОНТАЖ"},
                {"type": "double-word", "start": 3.0, "end": 5.0, "text": "Слово", "font2": "Great Vibes"},
                {"type": "negative-text", "start": 6.0, "end": 8.0, "text": "NEGATIVE"}]
        scenes = v2.effects.validate_effects(plan, 12.0, [], self.me, tl)
        self.assertEqual(scenes[0]["params"]["text"], "#1")
        self.assertTrue(all(s["params"].get("under_badge") for s in scenes[1:]))  # text moves off the badge
        self.assertGreater(v2.effects.slot_y(scenes[1], "top"), v2.effects.TEXT_Y["top"])
        ass = v2.effects.text_ass(scenes, "#FFC95C", v2.vt.ass_time, v2.vt.ass_escape)
        self.assertEqual(ass.count("Dialogue:"), 1 + 4 + 2 + 1)  # badge, flicker x4, double x2, negative outline
        self.assertIn("\\fnOswald", ass)
        self.assertIn("\\fnGreat Vibes", ass)
        mask = v2.effects.negative_mask_ass(scenes, v2.vt.ass_time, v2.vt.ass_escape)
        self.assertEqual(mask.count("Dialogue:"), 1)
        chain = ";".join(v2.effects.negative_chain("v", "n", "/m.ass", 1080, 1920, 30, 12.0))
        self.assertIn("negate", chain)
        self.assertIn("alphamerge", chain)
        self.assertEqual(v2.effects.required_fonts(scenes),
                         {"Inter SemiBold", "Inter Display Black", "Oswald", "Great Vibes"})
        note = v2.effects.place(scenes[0], Path("/src.mp4"), tl, self.me)
        self.assertIn("point number", note)
        for bad in ([{"type": "number-badge", "start": 0, "end": 2, "text": "один"}],
                    [{"type": "font-flicker", "start": 0, "end": 2, "text": "a", "font": "Bad{font}"}],
                    [{"type": "number-badge", "start": 0, "end": 3, "text": "1"},
                     {"type": "number-badge", "start": 2, "end": 4, "text": "2"}],
                    [{"type": "number-badge", "start": 0, "end": 3, "text": "1"}, {"type": "circle", "start": 1, "end": 2.5}],
                    [{"type": "font-flicker", "start": 0, "end": 2, "text": "a"}, {"type": "punch", "start": 1, "end": 2, "text": "b"}]):
            with self.assertRaises(v2.ToolkitError, msg=bad):
                v2.effects.validate_effects(bad, 12.0, [], self.me, tl)

    def test_new_effect_refusals(self):
        tl = [{"start": 0.0, "end": 3.0, "zoom": 1}, {"start": 5.0, "end": 12.0, "zoom": 1}]
        bad = [{"type": "punch", "start": 1, "end": 2, "text": "надто довгий текст"},
               {"type": "punch", "start": 1, "end": 2, "text": ""},
               {"type": "circle", "start": 1, "end": 2, "color": "pink"},
               {"type": "circle", "start": 1, "end": 1.5},
               {"type": "word-swap", "start": 1, "end": 3, "text": "a"},
               {"type": "typewriter", "start": 1, "end": 2, "text": "двадцять вісім символів тут"},
               {"type": "square", "start": 2.0, "end": 4.0}]  # runs across the cut at 3.0
        for item in bad:
            with self.assertRaises(v2.ToolkitError, msg=item):
                v2.effects.validate_effects([item], 10.0, [], self.me, tl)
        with self.assertRaises(v2.ToolkitError):  # an interruption may not sit over a full-screen insert
            v2.effects.validate_effects([{"type": "circle", "start": 1, "end": 2.5}], 10.0,
                                        [{"start": 2.0, "end": 3.0, "mode": "full"}], self.me, tl)

    def test_source_piece_joins_zoom_pieces(self):
        tl = [{"start": 0.0, "end": 2.0, "zoom": 1}, {"start": 2.0, "end": 4.0, "zoom": 1.1}, {"start": 6.0, "end": 9.0, "zoom": 1}]
        self.assertEqual(v2.effects.source_piece(tl, 1.0, 3.5), 1.0)
        self.assertEqual(v2.effects.source_piece(tl, 4.5, 6.0), 6.5)
        self.assertIsNone(v2.effects.source_piece(tl, 3.5, 4.5))

    def test_suggestions(self):
        words = [(0.5, "Не"), (0.8, "зубріть"), (1.2, "слова,"), (1.5, "а"), (1.7, "говоріть."),
                 (6.0, "По-перше,"), (6.5, "слухайте"), (7.0, "подкасти"), (7.4, "щодня."),
                 (8.5, "По-друге,"), (9.0, "повторюйте"), (9.5, "вголос."), (14.0, "Це"), (14.4, "дає"), (14.8, "90%")]
        tr = {"segments": [{"words": [{"start": t, "end": t + 0.4, "text": w} for t, w in words]}]}
        found = v2.effects.suggest(tr, lambda t: t, 20.0)
        kinds = [f["type"] for f in found]
        self.assertEqual(kinds, ["word-swap", "checklist", "punch"])
        self.assertEqual(found[1]["items"], ["слухайте подкасти щодня", "повторюйте вголос"])
        self.assertEqual((found[0]["text"], found[0]["text2"]), ("зубріть", "говоріть"))
        # words that were cut out are never proposed
        self.assertEqual([f["type"] for f in v2.effects.suggest(tr, lambda t: None if t > 13 else t, 20.0)],
                         ["word-swap", "checklist"])
        for item in found:  # every proposal is a valid plan entry
            fields = {k: v for k, v in item.items() if k not in ("reason", "priority")}
            v2.effects.validate_effects([fields], 20.0, [], self.me)

    def test_catalog_lists_only_working_effects(self):
        cat = v2.effects.load_catalog()
        page = {e["id"] for e in cat if e["where"] == "page"}
        chat = {e["id"] for e in cat if e["where"] == "chat"}
        self.assertEqual({e["where"] for e in cat}, {"page", "chat"})
        renders = set(v2.effects.SUPPORTED) | set(v2.transitions.TRANSITIONS)
        self.assertTrue(page <= set(v2.effects.INTERRUPTS) | set(v2.transitions.TRANSITIONS))
        self.assertEqual({e["kind"] for e in cat if e["where"] == "page"}, {"interrupt", "transition"})
        self.assertTrue(renders <= page | chat)                      # everything V2 renders is listed somewhere
        self.assertTrue({"split", "strip"} <= chat)                  # Claude decides these in chat
        self.assertTrue(chat <= (set(self.me.IMPLEMENTED) | renders) - page)
        self.assertTrue(set(v2.effects.SUPPORTED) - set(v2.effects.INTERRUPTS) <= chat)
        self.assertFalse(set(self.me.EFFECT_INFO) - set(self.me.IMPLEMENTED) & (page | chat))
        html = (Path(v2.__file__).resolve().parents[2] / ".claude/skills/video-studio-v2/assets/reel-ai-studio.html").read_text(encoding="utf-8")
        embedded = re.search(r'<script type="application/json" id="fxCatalog">(.*?)</script>', html, re.S).group(1)
        self.assertEqual(json.loads(embedded), json.loads(v2.effects.CATALOG.read_text(encoding="utf-8")))

    def test_split_needs_insert_and_side(self):
        with tempfile.TemporaryDirectory() as tmp:
            pic = Path(tmp) / "pic.png"
            pic.write_bytes(b"x")
            tl = [{"start": 0.0, "end": 10.0, "zoom": 1}]
            [scene] = v2.effects.validate_effects([{"type": "split", "start": 1.0, "end": 3.0, "path": str(pic)}], 10.0, [], self.me, tl)
            self.assertEqual((scene["params"]["side"], scene["params"]["media"], scene["source_start"]), ("right", "image", 1.0))
            for bad in ({"path": str(Path(tmp) / "none.png")}, {"path": str(pic), "side": "up"}, {"path": str(pic), "end": 1.5},
                        {"path": __file__}):
                item = {"type": "split", "start": 1.0, "end": 3.0, **bad}
                with self.assertRaises(v2.ToolkitError):
                    v2.effects.validate_effects([item], 10.0, [], self.me, tl)
            chain = ";".join(v2.effects.interrupt_chain(scene, 3, "s0", 30, None))
            self.assertIn("alphamerge", chain)
            self.assertIn("[4:v]", chain)   # the matte
            self.assertIn("[5:v]", chain)   # the insert card
            self.assertEqual(v2.effects.split_inputs(scene, "/m.mkv")[:6], ["-ss", "1.000", "-t", "2.300", "-i", "/m.mkv"])

    def test_imaged_effects_validate(self):
        with tempfile.TemporaryDirectory() as tmp:
            pics = []
            for n in range(3):
                pic = Path(tmp) / f"p{n}.png"
                pic.write_bytes(b"x")
                pics.append(str(pic))
            tl = [{"start": 0.0, "end": 12.0, "zoom": 1}]
            check = lambda items: v2.effects.validate_effects(items, 12.0, [], self.me, tl)
            [flash] = check([{"type": "product-flash", "start": 0.0, "end": 2.0, "text": "як закрити задачі до кінця року",
                              "paths": pics, "caption": "// шаблон"}])
            self.assertEqual((len(flash["params"]["paths"]), flash["params"]["color"], flash["source_start"]), (3, "#F2F2F2", 0.0))
            self.assertEqual(v2.effects.two_lines("як закрити задачі до кінця року"), ["як закрити задачі", "до кінця року"])
            self.assertEqual(v2.effects.image_inputs(flash)[:6], ["-loop", "1", "-t", "2.300", "-i", pics[0]])
            [lst] = check([{"type": "picture-list", "start": 3.0, "end": 6.0, "items": ["один", "два", "три"], "paths": pics}])
            self.assertEqual(lst["params"]["at"], [3.2, 4.067, 4.933])
            [sq] = check([{"type": "square-product", "start": 7.0, "end": 9.0, "path": pics[0], "text": "ЗАДАЧІ"}])
            self.assertIn("gblur", ";".join(v2.effects.interrupt_chain(sq, 2, "q", 30, None)))
            [rem] = check([{"type": "cta-reminder", "start": 9.0, "end": 11.0, "text": "пишіть у коментарях слово ЗАДАЧІ"}])
            v2.effects.place(rem, Path("/src.mp4"), [], self.me, sampler=lambda *a: {"status": "unavailable", "reason": "test"})
            self.assertEqual(rem["params"]["slot"], "lower")      # a reminder sits low by default
            ass = v2.effects.text_ass([flash, lst, sq, rem], "#FF8800", v2.vt.ass_time, v2.vt.ass_escape)
            self.assertIn("як закрити задачі\\Nдо кінця року", ass)
            self.assertIn("[3]", ass)
            self.assertIn("«ЗАДАЧІ»", ass)
            self.assertIn("пишіть у коментарях слово ЗАДАЧІ", ass)
            [inked] = check([{"type": "cta-reminder", "start": 9.0, "end": 11.0, "text": "слово", "color": "#F2F2F2", "ink": "#223344"}])
            self.assertIn("\\c&H00443322&", v2.effects.text_ass([inked], "#FF8800", v2.vt.ass_time, v2.vt.ass_escape))
            with self.assertRaises(v2.ToolkitError):
                check([{"type": "cta-reminder", "start": 9.0, "end": 11.0, "text": "слово", "ink": "purple"}])
            chain = ";".join(v2.effects.interrupt_chain(flash, 4, "f", 30, None))
            self.assertIn("eq(mod(floor(t/0.5),3),2)", chain)   # the third screen in turn
            self.assertIn("[7:v]", chain)
            bad = [
                {"type": "product-flash", "start": 0.0, "end": 2.0, "text": "тема", "paths": []},
                {"type": "product-flash", "start": 0.0, "end": 2.0, "text": "", "paths": pics},
                {"type": "product-flash", "start": 0.0, "end": 2.0, "text": "тема", "paths": [__file__]},
                {"type": "picture-list", "start": 0.0, "end": 3.0, "items": ["один", "два"], "paths": pics},
                {"type": "picture-list", "start": 0.0, "end": 1.5, "items": ["один", "два", "три"], "paths": pics},
                {"type": "picture-list", "start": 0.0, "end": 3.0, "items": ["один", "два"], "paths": pics[:2], "at": [0.0, 0.1]},
                {"type": "square-product", "start": 0.0, "end": 2.0},
                {"type": "cta-reminder", "start": 0.0, "end": 2.0, "text": "x" * 41},
            ]
            for item in bad:
                with self.assertRaises(v2.ToolkitError, msg=item):
                    check([item])
            with self.assertRaises(v2.ToolkitError):   # across a cut
                v2.effects.validate_effects([{"type": "square-product", "start": 1.0, "end": 3.0, "path": pics[0]}], 4.0, [], self.me,
                                            [{"start": 0.0, "end": 2.0, "zoom": 1}, {"start": 3.0, "end": 5.0, "zoom": 1}])

    def test_preview_window_and_plan(self):
        tl = [{"start": 0.0, "end": 2.0, "zoom": 1}, {"start": 3.0, "end": 9.0, "zoom": 1}]
        self.assertEqual(v2.effects.preview_window(tl, 0.5), (2.0, 3.0))   # first take too short: next one
        self.assertEqual(v2.effects.preview_window(tl, 7.5), (4.8, 5.8))   # clamped to the end of the take
        with self.assertRaises(ValueError):
            v2.effects.preview_window([{"start": 0.0, "end": 2.0, "zoom": 1}], 0.0)
        plan = v2.effects.preview_plan({"look": {"accent": "red", "sfx": True}}, "bg-only", 3.0, 9.0)
        self.assertEqual(plan["cuts"], [{"start": 0.0, "end": 3.0}, {"start": 6.2, "end": 9.0}])
        self.assertEqual(plan["look"], {"accent": "red"})
        for kind in v2.effects.SUPPORTED:  # every sample is a valid one-effect plan
            sample = v2.effects.preview_plan({}, kind, 0.0, 3.2)
            if kind == "split" or kind in v2.effects.IMAGED:  # the preview command adds placeholder pictures
                continue
            v2.effects.validate_effects(sample["effects"], 3.2, [], self.me, [{"start": 0.0, "end": 3.2, "zoom": 1}])

    def test_explicit_position_and_layout(self):
        [scene] = v2.effects.validate_effects([self.eff(position="lower")], 10.0, [], self.me)
        v2.effects.place(scene, Path("/src.mp4"), [], self.me)
        self.assertEqual(scene["params"]["panel_y"], self.me.GRAPHICS_BOTTOM - self.me.checklist_height(3))
        self.assertEqual(v2.effects.layout_issues([scene], self.me, look, None), [])
        issues = v2.effects.layout_issues([scene], self.me, look, (0.1, 0.5, 0.8, 0.1))
        self.assertIn("перекриває субтитри", issues[0])


class TransitionTests(unittest.TestCase):
    TL = [{"start": 0.0, "end": 3.0, "zoom": 1}, {"start": 3.0, "end": 4.0, "zoom": 1.1},
          {"start": 6.0, "end": 9.0, "zoom": 1}, {"start": 11.0, "end": 14.0, "zoom": 1}]

    def check(self, items, source=20.0, out=10.0):
        return v2.transitions.validate(items, self.TL, source, out, v2.ToolkitError)

    def test_cut_points_skip_zoom_joins(self):
        self.assertEqual(v2.transitions.cut_points(self.TL),
                         [{"at": 4.0, "a_end": 4.0, "b_start": 6.0}, {"at": 7.0, "a_end": 9.0, "b_start": 11.0}])

    def test_removed_pieces_for_the_page(self):
        cuts = [{"start": 6.0, "end": 7.0, "reason": "take"}, {"start": 2.0, "end": 2.5, "reason": "pause"},
                {"start": 2.4, "end": 2.8, "reason": "mistake"}, {"start": 9.0, "end": 9.2}]
        transcript = {"segments": [{"words": [{"start": 6.1, "end": 6.4, "text": "і"}, {"start": 6.4, "end": 6.9, "text": "от"},
                                              {"start": 7.1, "end": 7.5, "text": "далі"}]}]}
        got = v2.removed_pieces(cuts, transcript)
        self.assertEqual([g["reason"] for g in got], ["pause+mistake", "take", "other"])
        self.assertEqual([g["at"] for g in got], [2.0, 5.2, 7.2])   # on the reel's own timeline
        self.assertEqual([g["length"] for g in got], [0.8, 1.0, 0.2])
        self.assertEqual(got[1]["words"], "і от")
        self.assertNotIn("words", got[0])
        self.assertEqual(v2.removed_pieces([], None), [])

    def test_snaps_to_nearest_cut_and_refuses(self):
        [tr] = self.check([{"type": "dissolve", "at": 4.2}])
        self.assertEqual((tr["at"], tr["a_end"], tr["b_start"]), (4.0, 4.0, 6.0))
        for bad in ([{"type": "spin", "at": 4.0}], [{"type": "dip", "at": 5.5}],
                    [{"type": "dip", "at": 4.0}, {"type": "zoom", "at": 4.1}]):
            with self.assertRaises(v2.ToolkitError):
                self.check(bad)
        with self.assertRaises(v2.ToolkitError):  # no footage after the old shot
            v2.transitions.validate([{"type": "iris", "at": 3.0}], [{"start": 2.0, "end": 5.0}, {"start": 0.0, "end": 2.0}],
                                    5.0, 5.0, v2.ToolkitError)

    def test_every_transition_validates_and_builds(self):
        for kind in v2.transitions.TRANSITIONS:
            [tr] = self.check([{"type": kind, "at": 7.0}])
            inputs = list(range(5, 5 + len(v2.transitions.needs_inputs(tr))))
            if inputs:
                chain = ";".join(v2.transitions.overlay_chain(tr, inputs, "tr1", 30, None))
                self.assertIn("[tr1]", chain)
                a, b = v2.transitions.window(tr)
                self.assertLessEqual(a, tr["at"]); self.assertGreater(b, tr["at"])
        dip = v2.transitions.main_filters(self.check([{"type": "dip", "at": 4.0}]))
        self.assertIn("brightness", dip[0])
        self.assertEqual(len(v2.transitions.zoom_terms(self.check([{"type": "zoom", "at": 4.0}]))), 1)

    def test_conflicts_with_interruptions_and_full_inserts(self):
        checked = self.check([{"type": "dissolve", "at": 4.0}])
        with self.assertRaises(v2.ToolkitError):
            v2.transitions.conflicts(checked, [{"effect": "circle", "start": 3.5, "end": 4.2}], [], v2.effects.INTERRUPTS, v2.ToolkitError)
        with self.assertRaises(v2.ToolkitError):
            v2.transitions.conflicts(checked, [], [{"mode": "full", "start": 4.1, "end": 5.0}], v2.effects.INTERRUPTS, v2.ToolkitError)
        v2.transitions.conflicts(checked, [{"effect": "punch", "start": 3.5, "end": 4.5}], [{"mode": "card", "start": 4.1, "end": 5.0}],
                                 v2.effects.INTERRUPTS, v2.ToolkitError)

    def test_preview_cut_and_plan(self):
        self.assertIsNone(v2.transitions.preview_cut([{"start": 0.0, "end": 9.0}], 3.0))
        cut = v2.transitions.preview_cut(self.TL, 1.0)
        self.assertEqual(cut, {"at": 4.0, "a_end": 4.0, "b_start": 6.0})
        plan = v2.transitions.preview_plan({"look": {"sfx": True, "accent": "red"}}, "whip", cut, 20.0)
        self.assertEqual(plan["cuts"], [{"start": 0.0, "end": 2.5}, {"start": 4.0, "end": 6.0}, {"start": 7.5, "end": 20.0}])
        self.assertEqual(plan["look"], {"accent": "red"})
        tl = [{"start": 2.5, "end": 4.0}, {"start": 6.0, "end": 7.5}]
        v2.transitions.validate(plan["transitions"], tl, 20.0, 3.0, v2.ToolkitError)


fit = v2.subfit
ZONES_PX = fit.zone_boxes(look.SAFE_ZONES)
FIT_HEAD = ("[Script Info]\nPlayResX: 1080\nPlayResY: 1920\nWrapStyle: 0\n\n[V4+ Styles]\n"
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
            "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
            "Style: S,DejaVu Sans,62,&H00FFFFFF,&H00FFFFFF,&H00151515,&H64000000,1,0,1,4,1,2,140,140,500,1\n\n"
            "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n")


class SubtitleFitTests(unittest.TestCase):
    def test_shift_takes_the_shorter_way_off_the_face(self):
        face = [{"x": 300, "y": 900, "w": 480, "h": 400}]
        below = {"x": 140, "y": 1250, "w": 700, "h": 60}      # overlaps the chin: just below is shorter
        dy = fit.choose_shift(below, face, ZONES_PX)
        self.assertEqual(dy, 900 + 400 + fit.FACE_GAP - 1250)
        above = {"x": 140, "y": 880, "w": 700, "h": 60}       # overlaps the forehead: just above is shorter
        self.assertLess(fit.choose_shift(above, face, ZONES_PX), 0)
        clear = {"x": 140, "y": 1400, "w": 700, "h": 60}
        self.assertEqual(fit.choose_shift(clear, face, ZONES_PX), 0.0)

    def test_shift_never_goes_into_the_interface_zones(self):
        face = [{"x": 200, "y": 260, "w": 680, "h": 1200}]     # face fills the frame: no free place at this size
        self.assertIsNone(fit.choose_shift({"x": 140, "y": 1300, "w": 700, "h": 200}, face, ZONES_PX))
        tall_face = [{"x": 300, "y": 900, "w": 480, "h": 540}]  # just below would enter the caption zone: go above
        dy = fit.choose_shift({"x": 140, "y": 1350, "w": 700, "h": 68}, tall_face, ZONES_PX)
        self.assertLess(dy, 0)

    def test_band_and_frame_problems(self):
        self.assertEqual(fit.bring_into_band({"x": 140, "y": 1480, "w": 600, "h": 80}, ZONES_PX),
                         fit.band(ZONES_PX)[1] - 1560)
        self.assertIsNone(fit.bring_into_band({"x": 140, "y": 100, "w": 600, "h": 1500}, ZONES_PX))
        probs = fit.frame_problems({"x": 10, "y": 1500, "w": 1060, "h": 100}, ZONES_PX, look.ZONE_NAMES)
        self.assertIn("виходить за край кадру", probs)
        self.assertTrue(any("підпис і кнопки внизу" in p for p in probs))
        self.assertEqual(fit.frame_problems({"x": 140, "y": 1300, "w": 700, "h": 100}, ZONES_PX, look.ZONE_NAMES), [])

    def test_alpha_bbox(self):
        frame = bytearray(fit.W * fit.H)
        for y in range(1300, 1350):
            frame[y * fit.W + 200:y * fit.W + 600] = b"\xff" * 400
        frame[10 * fit.W + 5] = 10   # a faint shadow pixel does not count
        self.assertEqual(fit.alpha_bbox(bytes(frame)), {"x": 200.0, "y": 1300.0, "w": 400.0, "h": 50.0})
        self.assertIsNone(fit.alpha_bbox(bytes(fit.W * fit.H)))

    def test_adjust_keeps_words_and_timing(self):
        _, styles, events = fit.parse(FIT_HEAD + "Dialogue: 0,0:00:01.00,0:00:02.00,S,,0,0,0,,{\\fs80}Слово{\\r} друге\n"
                                      "Dialogue: 0,0:00:01.00,0:00:02.00,S,,0,0,0,,{\\pos(140,1250)\\clip(0,1240,1080,1320)}Мітка\n")
        self.assertEqual(styles["S"], {"size": 62.0, "align": 2, "margin_v": 500})
        line = fit.adjust_event(events[0], styles["S"], 0.8, -100, None)
        self.assertTrue(line.startswith("Dialogue: 0,0:00:01.00,0:00:02.00,S,,0,0,600,"))   # bottom-aligned: margin grows
        self.assertIn("\\fs64", line)
        self.assertIn("\\r\\fs49.6", line)
        self.assertEqual(re.sub(r"\{[^}]*\}", "", line.split(",", 9)[9]), "Слово друге")
        moved = fit.adjust_event(events[1], styles["S"], 1.0, 50, None)
        self.assertIn("\\pos(140,1300)", moved)
        self.assertIn("\\clip(0,1290,1080,1370)", moved)   # frame edges stay, the mask moves with the text

    def test_groups_and_samples(self):
        _, _, events = fit.parse(FIT_HEAD + "Dialogue: 0,0:00:00.20,0:00:01.00,S,,0,0,0,,а\n"
                                 "Dialogue: 0,0:00:01.00,0:00:02.00,S,,0,0,0,,а б\nDialogue: 0,0:00:02.20,0:00:03.00,S,,0,0,0,,в\n")
        groups = fit.group_events(events, [{"start": 0.2, "end": 2.0}, {"start": 2.2, "end": 3.0}])
        self.assertEqual(groups, [[0, 1], [2]])
        frames = fit.sample_frames(events, groups[0])
        self.assertTrue(all(0.2 <= n / fit.FPS < 2.0 for n in frames))
        self.assertEqual(len(frames), 2)

    @unittest.skipUnless(HAS_FFMPEG, "ffmpeg is not installed")
    def test_measured_fit_moves_and_shrinks(self):
        with tempfile.TemporaryDirectory() as tmp:
            ass = FIT_HEAD + ("Dialogue: 0,0:00:00.20,0:00:01.50,S,,0,0,0,,Короткий рядок\n"
                              "Dialogue: 0,0:00:01.60,0:00:03.00,S,,0,0,0,,{\\fs96}НАЙНЕЙМОВІРНІШИЙ\n")
            segs = [{"start": 0.2, "end": 1.5, "text": "Короткий рядок"}, {"start": 1.6, "end": 3.0, "text": "НАЙНЕЙМОВІРНІШИЙ"}]
            face = lambda seg: {"status": "ok", "faces": [{"x": 300, "y": 1000, "w": 480, "h": 390}]} if seg["start"] < 1 \
                else {"status": "skipped", "reason": "повноекранна вставка", "faces": []}
            res = fit.fit(ass, segs, Path(tmp), look.SAFE_ZONES, look.ZONE_NAMES, face)
            first, second = res["subtitles"]
            self.assertNotEqual(first["shift_px"], 0)                     # moved off the face
            self.assertFalse(first["problems"])
            self.assertLess(second["scale"], 1.0)                        # the giant word was drawn smaller
            self.assertLessEqual(second["box"]["x"] + second["box"]["w"], fit.W - fit.FRAME_PAD)
            self.assertEqual(res["issues"], [])
            self.assertTrue(any("не перевірено" in n for n in res["notes"]))
            again = re.findall(r"^Dialogue:.*$", res["ass"], re.M)
            self.assertEqual([re.sub(r"\{[^}]*\}", "", l.split(",", 9)[9]) for l in again], ["Короткий рядок", "НАЙНЕЙМОВІРНІШИЙ"])

    @unittest.skipUnless(HAS_FFMPEG, "ffmpeg is not installed")
    def test_what_cannot_fit_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            ass = FIT_HEAD + "Dialogue: 0,0:00:00.20,0:00:01.50,S,,0,0,0,,{\\fs200}НАЙНЕЙМОВІРНІШИЙНАЙНЕЙМОВІРНІШИЙ\n"
            res = fit.fit(ass, [{"start": 0.2, "end": 1.5, "text": "x"}], Path(tmp), look.SAFE_ZONES, look.ZONE_NAMES, None)
            self.assertEqual(res["subtitles"][0]["scale"], min(fit.SHRINK_STEPS))
            self.assertTrue(any("0.20–1.50 с" in i and "край кадру" in i for i in res["issues"]))


@unittest.skipUnless(HAS_FFMPEG, "ffmpeg is required")
class RenderTests(unittest.TestCase):
    def test_render_with_checklist_after_cuts(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            run = lambda *a: subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *a], check=True)
            run("-f", "lavfi", "-i", "color=c=0x404040:s=720x1280:r=30:d=7", "-f", "lavfi", "-i", "sine=duration=7",
                "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(t / "source.mp4"))
            subprocess.run([sys.executable, str(v2.V1_SCRIPT), "approve", "--source", str(t / "source.mp4"), "--no-subtitles",
                            "--approval", str(t / "approval.json"), "--confirm-user-approval"], check=True, capture_output=True)
            plan = {"version": 1, "fps": 30, "cuts": [{"start": 0.0, "end": 1.0}], "zoom_events": [], "titles": [],
                    "effects": [{"type": "checklist", "start": 1.0, "end": 4.5, "items": ["Слухай", "Повторюй"],
                                 "position": "top"}]}
            (t / "plan.json").write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
            result = subprocess.run([sys.executable, str(SCRIPT), "render", "--input", str(t / "source.mp4"),
                                     "--plan", str(t / "plan.json"), "--approval", str(t / "approval.json"),
                                     "--safe-zone-report", str(t / "safe.json"), "--output", str(t / "out.mp4")],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr[-2000:])
            self.assertIn("Effect: checklist 1.00-4.50s (2 items)", result.stdout)
            self.assertTrue(json.loads((t / "safe.json").read_text(encoding="utf-8"))["ok"])
            self.assertAlmostEqual(v2.vt.probe_video(t / "out.mp4")["duration_seconds"], 6.0, delta=0.15)
            # the white item text lights up the panel row; the dark panel itself darkens the grey frame
            luma = lambda at, crop: float(subprocess.run(
                ["ffmpeg", "-hide_banner", "-ss", str(at), "-i", str(t / "out.mp4"), "-frames:v", "1", "-vf",
                 f"crop={crop},signalstats,metadata=print:key=lavfi.signalstats.YMAX", "-f", "null", "-"],
                capture_output=True, text=True).stderr.split("YMAX=")[1].split()[0])
            row = "500:60:170:290"  # first item text, top slot
            self.assertGreater(luma(3.0, row), luma(0.5, row) + 80)
            self.assertLess(luma(5.5, row), luma(3.0, row) - 80)  # gone after the effect window

    def test_render_with_all_insert_modes(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            run = lambda *a: subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *a], check=True)
            run("-f", "lavfi", "-i", "color=c=navy:s=720x1280:r=30:d=6", "-f", "lavfi", "-i", "sine=frequency=440:duration=6",
                "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(t / "source.mp4"))
            run("-f", "lavfi", "-i", "testsrc2=s=800x600:d=1", "-frames:v", "1", str(t / "pic.png"))
            run("-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=3", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(t / "clip.mp4"))
            v1 = Path(v2.V1_SCRIPT)
            subprocess.run([sys.executable, str(v1), "approve", "--source", str(t / "source.mp4"), "--no-subtitles",
                            "--approval", str(t / "approval.json"), "--confirm-user-approval"], check=True, capture_output=True)
            plan = {"version": 1, "fps": 30, "cuts": [{"start": 1.0, "end": 1.5}], "zoom_events": [], "titles": [], "sfx": [],
                    "inserts": [{"start": 0.5, "end": 1.5, "path": str(t / "pic.png"), "mode": "card"},
                                {"start": 2.0, "end": 3.0, "path": str(t / "clip.mp4"), "mode": "full"},
                                {"start": 3.5, "end": 4.5, "path": str(t / "pic.png"), "mode": "pip", "box": {"x": 0.05, "y": 0.55, "w": 0.5, "h": 0.2}},
                                {"start": 4.6, "end": 5.4, "path": str(t / "pic.png"), "mode": "full"}]}
            (t / "plan.json").write_text(json.dumps(plan))
            result = subprocess.run([sys.executable, str(SCRIPT), "render", "--input", str(t / "source.mp4"),
                                     "--plan", str(t / "plan.json"), "--approval", str(t / "approval.json"),
                                     "--output", str(t / "out.mp4")], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr[-2000:])
            info = v2.vt.probe_video(t / "out.mp4")
            self.assertAlmostEqual(info["duration_seconds"], 5.5, delta=0.15)
            self.assertEqual((info["video"]["width"], info["video"]["height"]), (1080, 1920))
            self.assertTrue(info["has_audio"])

    def test_render_with_text_and_interrupt_effects(self):
        if look.missing_fonts(["Inter SemiBold", "Inter Display Black"]):
            self.skipTest("Inter fonts are not installed (v2/setup_fonts.sh)")
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            run = lambda *a: subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *a], check=True)
            run("-f", "lavfi", "-i", "color=c=0x404040:s=720x1280:r=30:d=8", "-f", "lavfi", "-i", "sine=duration=8",
                "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(t / "source.mp4"))
            subprocess.run([sys.executable, str(v2.V1_SCRIPT), "approve", "--source", str(t / "source.mp4"), "--no-subtitles",
                            "--approval", str(t / "approval.json"), "--confirm-user-approval"], check=True, capture_output=True)
            plan = {"version": 1, "fps": 30, "cuts": [{"start": 0.0, "end": 1.0}], "zoom_events": [], "titles": [],
                    "look": {"sfx": True},
                    "inserts": [], "effects": [
                        {"type": "circle", "start": 0.5, "end": 2.0, "color": "#FFFFFF"},
                        {"type": "punch", "start": 2.5, "end": 3.5, "text": "90%", "position": "top"},
                        {"type": "bg-only", "start": 4.0, "end": 6.0, "text": "Практика", "color": "#000000"}]}
            (t / "plan.json").write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
            result = subprocess.run([sys.executable, str(SCRIPT), "render", "--input", str(t / "source.mp4"),
                                     "--plan", str(t / "plan.json"), "--approval", str(t / "approval.json"),
                                     "--safe-zone-report", str(t / "safe.json"), "--output", str(t / "out.mp4")],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr[-2000:])
            self.assertEqual(result.stdout.count("Effect: "), 3)
            self.assertTrue(json.loads((t / "safe.json").read_text(encoding="utf-8"))["ok"])
            self.assertAlmostEqual(v2.vt.probe_video(t / "out.mp4")["duration_seconds"], 7.0, delta=0.15)
            stat = lambda at, crop, key="YAVG": float(subprocess.run(
                ["ffmpeg", "-hide_banner", "-ss", str(at), "-i", str(t / "out.mp4"), "-frames:v", "1", "-vf",
                 f"crop={crop},signalstats,metadata=print:key=lavfi.signalstats.{key}", "-f", "null", "-"],
                capture_output=True, text=True).stderr.split(key + "=")[1].split()[0])
            corner = "100:100:20:1700"           # background outside the circle
            self.assertGreater(stat(1.2, corner), 200)   # white background around the circle
            self.assertLess(stat(2.3, corner), 100)      # back to the grey frame
            self.assertGreater(stat(3.0, "600:200:240:300", "YMAX"), 180)  # the punch text in the top slot
            self.assertLess(stat(5.0, corner), 20)       # «Тільки фон»: black background
            self.assertGreater(stat(5.0, "700:220:190:850", "YMAX"), 200)  # white big text in the middle

    def test_render_negative_letters_and_badge(self):
        if look.missing_fonts(["Inter SemiBold", "Inter Display Black", "Oswald"]):
            self.skipTest("fonts are not installed (v2/setup_fonts.sh)")
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "color=c=0x303030:s=720x1280:r=30:d=4",
                            "-f", "lavfi", "-i", "sine=duration=4", "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
                            str(t / "s.mp4")], check=True)
            subprocess.run([sys.executable, str(v2.V1_SCRIPT), "approve", "--source", str(t / "s.mp4"), "--no-subtitles",
                            "--approval", str(t / "a.json"), "--confirm-user-approval"], check=True, capture_output=True)
            plan = {"version": 1, "fps": 30, "cuts": [], "zoom_events": [], "titles": [], "inserts": [], "effects": [
                {"type": "number-badge", "start": 0.0, "end": 3.8, "text": "2"},
                {"type": "negative-text", "start": 0.5, "end": 3.5, "text": "ІІІ", "position": "top"},
                ]}
            (t / "plan.json").write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
            res = subprocess.run([sys.executable, str(SCRIPT), "render", "--input", str(t / "s.mp4"), "--plan", str(t / "plan.json"),
                                  "--approval", str(t / "a.json"), "--output", str(t / "out.mp4")], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr[-2000:])
            ymax = lambda at, crop: float(subprocess.run(
                ["ffmpeg", "-hide_banner", "-ss", str(at), "-i", str(t / "out.mp4"), "-frames:v", "1", "-vf",
                 f"crop={crop},signalstats,metadata=print:key=lavfi.signalstats.YMAX", "-f", "null", "-"],
                capture_output=True, text=True).stderr.split("YMAX=")[1].split()[0])
            self.assertGreater(ymax(2.0, "300:200:390:410"), 150)   # negative of the dark frame inside the letters
            self.assertLess(ymax(2.0, "200:200:40:1000"), 80)       # the frame itself stays dark
            self.assertGreater(ymax(2.0, "200:100:440:235"), 200)   # the white point number under the header

    def test_render_product_list_square_and_reminder(self):
        if look.missing_fonts(["Inter SemiBold", "Inter Display Black"]):
            self.skipTest("Inter fonts are not installed (v2/setup_fonts.sh)")
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            run = lambda *a: subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *a], check=True)
            run("-f", "lavfi", "-i", "color=c=0x303030:s=720x1280:r=30:d=12", "-f", "lavfi", "-i", "sine=duration=12",
                "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(t / "s.mp4"))
            for name, c in (("red", "red"), ("green", "0x00C000"), ("blue", "blue")):
                run("-f", "lavfi", "-i", f"color=c={c}:s=600x800:d=1", "-frames:v", "1", str(t / f"{name}.png"))
            subprocess.run([sys.executable, str(v2.V1_SCRIPT), "approve", "--source", str(t / "s.mp4"), "--no-subtitles",
                            "--approval", str(t / "a.json"), "--confirm-user-approval"], check=True, capture_output=True)
            pics = [str(t / f"{n}.png") for n in ("red", "green", "blue")]
            plan = {"version": 1, "fps": 30, "cuts": [], "zoom_events": [], "titles": [], "inserts": [], "effects": [
                {"type": "product-flash", "start": 0.0, "end": 1.6, "text": "Тема ролика", "paths": pics, "color": "#FFFFFF"},
                {"type": "picture-list", "start": 2.0, "end": 5.0, "items": ["один", "два"], "paths": pics[:2],
                 "at": [2.2, 3.6], "color": "#FFFFFF"},
                {"type": "square-product", "start": 6.0, "end": 9.0, "path": pics[2], "text": "СЛОВО"},
                {"type": "cta-reminder", "start": 9.5, "end": 11.5, "text": "Пишіть слово", "position": "lower"}]}
            (t / "plan.json").write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
            res = subprocess.run([sys.executable, str(SCRIPT), "render", "--input", str(t / "s.mp4"), "--plan", str(t / "plan.json"),
                                  "--approval", str(t / "a.json"), "--output", str(t / "out.mp4")], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr[-2000:])
            rgb = lambda at, x, y: [float(subprocess.run(
                ["ffmpeg", "-hide_banner", "-ss", str(at), "-i", str(t / "out.mp4"), "-frames:v", "1", "-vf",
                 f"crop=20:20:{x}:{y},format=rgb24,extractplanes={c},signalstats,metadata=print:key=lavfi.signalstats.YAVG",
                 "-f", "null", "-"], capture_output=True, text=True).stderr.split("YAVG=")[1].split()[0]) for c in "rgb"]
            self.assertGreater(min(rgb(0.3, 80, 600)), 230)        # the white panel on top
            self.assertLess(max(rgb(0.3, 500, 1400)), 90)          # the dark take below it
            r, g, b = rgb(0.3, 530, 540)                           # first product screen: red
            self.assertGreater(r, 180); self.assertLess(g, 80)
            r, g, b = rgb(0.8, 530, 540)                           # half a second later: green
            self.assertGreater(g, 150); self.assertLess(r, 80)
            r, g, b = rgb(2.8, 760, 480)                           # first list picture: red
            self.assertGreater(r, 180); self.assertLess(g, 80)
            r, g, b = rgb(4.2, 760, 480)                           # second item: green picture
            self.assertGreater(g, 150); self.assertLess(r, 80)
            r, g, b = rgb(7.5, 40, 1700)                           # blurred blue picture behind the square
            self.assertGreater(b, 150); self.assertLess(r, 80)
            self.assertLess(max(rgb(7.5, 530, 600)), 90)           # the dark speaker inside the square
            plate = float(subprocess.run(                          # the light reminder plate in the lower slot (its top padding)
                ["ffmpeg", "-hide_banner", "-ss", "10.8", "-i", str(t / "out.mp4"), "-frames:v", "1", "-vf",
                 "crop=20:6:530:1044,signalstats,metadata=print:key=lavfi.signalstats.YAVG", "-f", "null", "-"],
                capture_output=True, text=True).stderr.split("YAVG=")[1].split()[0])
            self.assertGreater(plate, 200)

    def test_render_with_every_transition(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                            "testsrc2=s=720x1280:r=30:d=16.5,hue=h=t*36", "-f", "lavfi", "-i", "sine=duration=16.5", "-shortest",
                            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(t / "s.mp4")], check=True)
            subprocess.run([sys.executable, str(v2.V1_SCRIPT), "approve", "--source", str(t / "s.mp4"), "--no-subtitles",
                            "--approval", str(t / "a.json"), "--confirm-user-approval"], check=True, capture_output=True)
            # six cuts: kept 0-2, 2.5-4.5, ..., 15-16.5 -> cuts at 2, 4, 6, 8, 10, 12 on the final timeline
            cuts = [{"start": 2.0, "end": 2.5}, {"start": 4.5, "end": 5.0}, {"start": 7.0, "end": 7.5},
                    {"start": 9.5, "end": 10.0}, {"start": 12.0, "end": 12.5}, {"start": 14.5, "end": 15.0}]
            plan = {"version": 1, "fps": 30, "cuts": cuts, "zoom_events": [], "titles": [], "inserts": [],
                    "transitions": [{"type": k, "at": at} for k, at in zip(v2.transitions.TRANSITIONS, (2.1, 4.0, 6.0, 8.0, 9.9, 12.0))]}
            (t / "plan.json").write_text(json.dumps(plan))
            res = subprocess.run([sys.executable, str(SCRIPT), "render", "--input", str(t / "s.mp4"), "--plan", str(t / "plan.json"),
                                  "--approval", str(t / "a.json"), "--output", str(t / "out.mp4")], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr[-2000:])
            self.assertEqual(res.stdout.count("Transition: "), 6)
            self.assertAlmostEqual(v2.vt.probe_video(t / "out.mp4")["duration_seconds"], 13.5, delta=0.15)
            yavg = lambda at: float(subprocess.run(
                ["ffmpeg", "-hide_banner", "-ss", str(at), "-i", str(t / "out.mp4"), "-frames:v", "1", "-vf",
                 "signalstats,metadata=print:key=lavfi.signalstats.YAVG", "-f", "null", "-"],
                capture_output=True, text=True).stderr.split("YAVG=")[1].split()[0])
            self.assertLess(yavg(2.0), yavg(1.0) * 0.4)   # the dip goes dark on the cut
            res = subprocess.run([sys.executable, str(SCRIPT), "cut-points", "--input", str(t / "s.mp4"), "--plan", str(t / "plan.json"),
                                  "--output", str(t / "cuts.json")], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr[-2000:])
            self.assertEqual(json.loads((t / "cuts.json").read_text())["points"], [2.0, 4.0, 6.0, 8.0, 10.0, 12.0])
            # «Проїзд стрічкою»: mid-way the dark film band with light sprocket holes is on screen
            band = float(subprocess.run(
                ["ffmpeg", "-hide_banner", "-ss", "12.0", "-i", str(t / "out.mp4"), "-frames:v", "1", "-vf",
                 "crop=20:1920:0:0,signalstats,metadata=print:key=lavfi.signalstats.YAVG", "-f", "null", "-"],
                capture_output=True, text=True).stderr.split("YAVG=")[1].split()[0])
            self.assertLess(band, 40)

    def test_render_split_with_synthetic_matte(self):
        try:
            v2.motion()._matte_modules()
        except v2.ToolkitError:
            self.skipTest("matte packages are not installed (requirements-matte.txt)")
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            run = lambda *a: subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *a], check=True)
            run("-f", "lavfi", "-i", "color=c=0x303030:s=1080x1920:r=30:d=5", "-f", "lavfi", "-i", "sine=duration=5", "-shortest",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(t / "s.mp4"))
            run("-f", "lavfi", "-i", "color=c=red:s=800x600:d=1", "-frames:v", "1", str(t / "pic.png"))
            sha = v2.vt.sha256(t / "s.mp4")
            folder = t / "ws" / "matte" / f"{sha[:16]}-modnet-matte-v1"
            folder.mkdir(parents=True)
            # a white "person" ellipse in the centre of the matte
            run("-f", "lavfi", "-i", "color=c=black:s=540x960:r=30:d=5,format=gray", "-vf",
                "geq=lum='255*lte(hypot((X-W/2)/(W*0.25),(Y-H*0.7)/(H*0.3)),1)'", "-c:v", "ffv1", "-pix_fmt", "gray", str(folder / "matte.mkv"))
            (folder / "matte.json").write_text(json.dumps({"status": "complete", "source_sha256": sha, "frames": 150, "file": "matte.mkv"}))
            subprocess.run([sys.executable, str(v2.V1_SCRIPT), "approve", "--source", str(t / "s.mp4"), "--no-subtitles",
                            "--approval", str(t / "a.json"), "--confirm-user-approval"], check=True, capture_output=True)
            plan = {"version": 1, "fps": 30, "cuts": [], "zoom_events": [], "titles": [], "inserts": [],
                    "effects": [{"type": "split", "start": 1.0, "end": 4.0, "path": str(t / "pic.png"), "color": "#FFFFFF"}]}
            (t / "plan.json").write_text(json.dumps(plan))
            cmd = [sys.executable, str(SCRIPT), "render", "--input", str(t / "s.mp4"), "--plan", str(t / "plan.json"),
                   "--approval", str(t / "a.json"), "--output", str(t / "out.mp4"), "--workspace"]
            res = subprocess.run(cmd + [str(t / "none")], capture_output=True, text=True)
            self.assertNotEqual(res.returncode, 0)                 # no matte for this source: refused
            self.assertIn("matte", res.stderr + res.stdout)
            res = subprocess.run(cmd + [str(t / "ws")], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr[-2000:])
            rgb = lambda x, y: [float(subprocess.run(
                ["ffmpeg", "-hide_banner", "-ss", "2.5", "-i", str(t / "out.mp4"), "-frames:v", "1", "-vf",
                 f"crop=20:20:{x}:{y},format=rgb24,extractplanes={c},signalstats,metadata=print:key=lavfi.signalstats.YAVG",
                 "-f", "null", "-"], capture_output=True, text=True).stderr.split("YAVG=")[1].split()[0]) for c in "rgb"]
            self.assertGreater(min(rgb(500, 200)), 230)            # white background above the speaker
            r, g, b = rgb(250, 800)                                 # the red insert card on the left
            self.assertGreater(r, 180); self.assertLess(g, 80)
            self.assertLess(max(rgb(840, 1500)), 80)                # the dark speaker moved right

    def test_effect_previews_command(self):
        if look.missing_fonts(["Inter SemiBold", "Inter Display Black"]):
            self.skipTest("Inter fonts are not installed (v2/setup_fonts.sh)")
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "color=c=gray:s=720x1280:r=30:d=6",
                            "-f", "lavfi", "-i", "sine=duration=6", "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                            "-c:a", "aac", str(t / "s.mp4")], check=True)
            subprocess.run([sys.executable, str(v2.V1_SCRIPT), "approve", "--source", str(t / "s.mp4"), "--no-subtitles",
                            "--approval", str(t / "a.json"), "--confirm-user-approval"], check=True, capture_output=True)
            (t / "plan.json").write_text(json.dumps({"version": 1, "cuts": [{"start": 0.0, "end": 1.0}], "zoom_events": []}))
            res = subprocess.run([sys.executable, str(SCRIPT), "effect-previews", "--input", str(t / "s.mp4"), "--plan", str(t / "plan.json"),
                                  "--approval", str(t / "a.json"), "--at", "1.0", "--types", "punch,circle,dip", "--out-dir", str(t / "prev")],
                                 capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr[-2000:])
            meta = json.loads((t / "prev" / "previews.json").read_text(encoding="utf-8"))
            self.assertEqual([m["type"] for m in meta["previews"]], ["punch", "circle"])
            self.assertEqual(meta.get("skipped_no_cut"), ["dip"])  # one-take test video: no cut for a transition
            info = v2.vt.probe_video(t / "prev" / "punch.mp4")
            self.assertEqual((info["video"]["width"], info["video"]["height"]), (540, 960))
            self.assertAlmostEqual(info["duration_seconds"], 3.2, delta=0.15)
            # without an approval the lock refuses previews too
            res = subprocess.run([sys.executable, str(SCRIPT), "effect-previews", "--input", str(t / "s.mp4"), "--plan", str(t / "plan.json"),
                                  "--approval", str(t / "none.json"), "--out-dir", str(t / "p2")], capture_output=True, text=True)
            self.assertEqual(res.returncode, 2)

    def test_render_with_look(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            run = lambda *a: subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *a], check=True)
            # silent speech track: anything audible afterwards comes from the generated whoosh/pop
            run("-f", "lavfi", "-i", "testsrc2=s=720x1280:r=30:d=4", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
                "-t", "4", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(t / "source.mp4"))
            run("-f", "lavfi", "-i", "testsrc2=s=800x600:d=1", "-frames:v", "1", str(t / "pic.png"))
            subs = {"version": 1, "language": "uk", "segments": [
                {"start": 0.2, "end": 1.8, "parts": [{"text": "Перший рядок", "style": "normal"}]},
                {"start": 2.0, "end": 3.6, "parts": [{"text": "другий", "style": "gold"}]}]}
            (t / "subs.json").write_text(json.dumps(subs, ensure_ascii=False), encoding="utf-8")
            subprocess.run([sys.executable, str(v2.V1_SCRIPT), "approve", "--source", str(t / "source.mp4"),
                            "--subtitles", str(t / "subs.json"), "--approval", str(t / "approval.json"),
                            "--confirm-user-approval"], check=True, capture_output=True)
            plan = {"version": 1, "fps": 30, "cuts": [], "titles": [],
                    "zoom_events": [{"start": 0.5, "end": 2.0, "zoom": 1.12}, {"start": 2.0, "end": 3.5, "zoom": 1.05}],
                    "inserts": [{"start": 2.5, "end": 3.5, "path": str(t / "pic.png"), "mode": "card",
                                 "box": {"x": 0.55, "y": 0.5, "w": 0.43, "h": 0.2}}],
                    "look": {"subtitle_preset": "karaoke", "brightness": 1.1, "contrast": 1.1,
                             "voice_clean": True, "sfx": True, "shade": "both", "shade_strength": 0.6}}
            (t / "plan.json").write_text(json.dumps(plan))
            result = subprocess.run([sys.executable, str(SCRIPT), "render", "--input", str(t / "source.mp4"),
                                     "--plan", str(t / "plan.json"), "--approval", str(t / "approval.json"),
                                     "--subtitles", str(t / "subs.json"), "--safe-zone-report", str(t / "safe.json"),
                                     "--output", str(t / "out.mp4")], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr[-2000:])
            self.assertIn("SAFE ZONE", result.stdout)
            report = json.loads((t / "safe.json").read_text(encoding="utf-8"))
            self.assertFalse(report["ok"])
            info = v2.vt.probe_video(t / "out.mp4")
            self.assertAlmostEqual(info["duration_seconds"], 4.0, delta=0.15)
            vol = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-ss", "2.4", "-t", "0.3", "-i", str(t / "out.mp4"),
                                  "-af", "volumedetect", "-f", "null", "-"], capture_output=True, text=True).stderr
            peak = float(vol.split("max_volume:")[1].split("dB")[0])
            self.assertGreater(peak, -30.0)  # the pop on the card is audible
            luma = lambda y: float(subprocess.run(
                ["ffmpeg", "-hide_banner", "-ss", "1.0", "-i", str(t / "out.mp4"), "-frames:v", "1", "-vf",
                 f"crop=1080:120:0:{y},signalstats,metadata=print:key=lavfi.signalstats.YAVG", "-f", "null", "-"],
                capture_output=True, text=True).stderr.split("YAVG=")[1].split()[0])
            self.assertLess(luma(1800), luma(1000) - 20)  # the bottom gradient darkens the bright test pattern

    def test_render_with_approved_cover(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            run = lambda *a: subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *a], check=True)
            run("-f", "lavfi", "-i", "color=c=black:s=720x1280:r=30:d=4", "-f", "lavfi", "-i", "sine=duration=4",
                "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(t / "source.mp4"))
            subs = {"version": 1, "language": "uk", "segments": [
                {"start": 1.0, "end": 2.5, "parts": [{"text": "Перший", "style": "normal"}]}]}
            (t / "subs.json").write_text(json.dumps(subs, ensure_ascii=False), encoding="utf-8")
            v1 = [sys.executable, str(v2.V1_SCRIPT)]
            subprocess.run([*v1, "approve", "--source", str(t / "source.mp4"), "--subtitles", str(t / "subs.json"),
                            "--approval", str(t / "approval.json"), "--confirm-user-approval"], check=True, capture_output=True)
            page = {"bg": "color", "color": "#FFFFFF", "in_reel": True, "duration": 0.6,
                    "texts": [{"id": "title", "text": "Обкладинка", "font": "sans", "weight": 900, "color": "#111111", "y": 800}]}
            (t / "page.json").write_text(json.dumps(page, ensure_ascii=False), encoding="utf-8")
            res = subprocess.run([sys.executable, str(SCRIPT), "cover-spec", "--page", str(t / "page.json"),
                                  "--source", str(t / "source.mp4"), "--out", str(t / "cover.json")], capture_output=True, text=True)
            if res.returncode and "fonts are not installed" in res.stderr:
                self.skipTest("cover fonts are not installed")
            self.assertEqual(res.returncode, 0, res.stderr)
            subprocess.run([*v1, "cover", "--spec", str(t / "cover.json"), "--output", str(t / "cover.png"),
                            "--guides", str(t / "guides.png"), "--report", str(t / "report.md")], check=True, capture_output=True)
            # test fixture: in real use this file is written only after the person approves this exact PNG
            subprocess.run([*v1, "cover-approve", "--cover", str(t / "cover.png"), "--approval", str(t / "cover-approval.json"),
                            "--confirm-user-approval"], check=True, capture_output=True)
            plan = {"version": 1, "fps": 30, "cuts": [], "zoom_events": [], "titles": [],
                    "cover": v2.cover.reel_cover(page, t / "cover.png")}
            (t / "plan.json").write_text(json.dumps(plan))
            render = lambda out: subprocess.run(
                [sys.executable, str(SCRIPT), "render", "--input", str(t / "source.mp4"), "--plan", str(t / "plan.json"),
                 "--approval", str(t / "approval.json"), "--subtitles", str(t / "subs.json"),
                 "--cover-approval", str(t / "cover-approval.json"), "--output", str(t / out)], capture_output=True, text=True)
            result = render("out.mp4")
            self.assertEqual(result.returncode, 0, result.stderr[-2000:])
            luma = lambda at: float(subprocess.run(
                ["ffmpeg", "-hide_banner", "-ss", str(at), "-i", str(t / "out.mp4"), "-frames:v", "1", "-vf",
                 "crop=1080:200:0:100,signalstats,metadata=print:key=lavfi.signalstats.YAVG", "-f", "null", "-"],
                capture_output=True, text=True).stderr.split("YAVG=")[1].split()[0])
            self.assertGreater(luma(0.2), 200)  # white cover first
            self.assertLess(luma(1.5), 40)      # then the black video
            self.assertAlmostEqual(v2.vt.probe_video(t / "out.mp4")["duration_seconds"], 4.0, delta=0.15)
            # a changed PNG is refused
            with open(t / "cover.png", "ab") as fh:
                fh.write(b"0")
            result = render("o2.mp4")
            self.assertEqual(result.returncode, 2)
            self.assertIn("changed after approval", result.stderr)
            # without the approval file: refused
            result = subprocess.run([sys.executable, str(SCRIPT), "render", "--input", str(t / "source.mp4"), "--plan", str(t / "plan.json"),
                                     "--approval", str(t / "approval.json"), "--subtitles", str(t / "subs.json"),
                                     "--output", str(t / "o3.mp4")], capture_output=True, text=True)
            self.assertEqual(result.returncode, 2)
            self.assertIn("not approved", result.stderr)

    def test_render_keeps_subtitles_off_the_face(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "color=c=gray:s=720x1280:r=30:d=3",
                            "-f", "lavfi", "-i", "sine=duration=3", "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                            "-c:a", "aac", str(t / "s.mp4")], check=True)
            subs = {"version": 1, "language": "uk", "segments": [
                {"start": 0.3, "end": 2.6, "parts": [{"text": "Субтитр під обличчям", "style": "normal"}]}]}
            (t / "subs.json").write_text(json.dumps(subs, ensure_ascii=False), encoding="utf-8")
            subprocess.run([sys.executable, str(v2.V1_SCRIPT), "approve", "--source", str(t / "s.mp4"), "--subtitles", str(t / "subs.json"),
                            "--approval", str(t / "approval.json"), "--confirm-user-approval"], check=True, capture_output=True)
            (t / "plan.json").write_text(json.dumps({"version": 1, "fps": 30, "cuts": [], "zoom_events": [], "titles": [],
                                                     "look": {"subtitle_preset": "karaoke"}}))
            face = {"x": 300, "y": 1000, "w": 480, "h": 390}
            ns = lambda out, faces, allow=False: argparse.Namespace(
                input=str(t / "s.mp4"), plan=str(t / "plan.json"), approval=str(t / "approval.json"), subtitles=str(t / "subs.json"),
                config=None, output=str(t / out), transcript=None, loudnorm=False, safe_zone_report=None, cover_approval=None,
                clean_preview=False, workspace=None, subtitle_fit_report=str(t / "fit.json"), allow_subtitle_issues=allow,
                face_sampler=lambda src, a, b, n=4: {"status": "ok", "samples": n, "faces": faces})
            v2.command_render(ns("o.mp4", [face]))
            v2.command_render(argparse.Namespace(**{**vars(ns("o-sheet.mp4", [face])), "subtitle_sheet": str(t / "sheet.png")}))
            self.assertTrue((t / "sheet.png").is_file())
            dims = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=width,height", "-of", "csv=p=0",
                                   str(t / "sheet.png")], capture_output=True, text=True).stdout.strip()
            self.assertEqual(dims, f"{fit.SHEET_COLS * fit.SHEET_TILE[0] + (fit.SHEET_COLS - 1) * 8},{fit.SHEET_TILE[1]}")
            report = json.loads((t / "fit.json").read_text(encoding="utf-8"))
            sub = report["subtitles"][0]
            self.assertEqual(report["issues"], [])
            self.assertNotEqual(sub["shift_px"], 0)
            box = sub["box"]
            self.assertFalse(box["y"] < face["y"] + face["h"] and face["y"] < box["y"] + box["h"])
            self.assertTrue((t / "o.mp4").exists())
            # a face over the whole free band: nothing rendered, the time code is named; renders only when accepted
            big = {"x": 100, "y": 220, "w": 880, "h": 1300}
            with self.assertRaises(v2.ToolkitError) as err:
                v2.command_render(ns("o2.mp4", [big]))
            self.assertIn("0.30–2.60 с", str(err.exception))
            self.assertFalse((t / "o2.mp4").exists())
            v2.command_render(ns("o3.mp4", [big], allow=True))
            self.assertTrue((t / "o3.mp4").exists())

    def test_render_refuses_without_approval(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "color=c=black:s=720x1280:r=30:d=2",
                            "-f", "lavfi", "-i", "sine=duration=2", "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                            "-c:a", "aac", str(t / "s.mp4")], check=True)
            (t / "plan.json").write_text(json.dumps({"version": 1, "cuts": [], "zoom_events": []}))
            result = subprocess.run([sys.executable, str(SCRIPT), "render", "--input", str(t / "s.mp4"), "--plan", str(t / "plan.json"),
                                     "--approval", str(t / "none.json"), "--output", str(t / "o.mp4")], capture_output=True, text=True)
            self.assertEqual(result.returncode, 2)
            self.assertIn("Render Lock", result.stderr)


class PauseTests(unittest.TestCase):
    P = v2.pauses
    # speech 0-2, 3-5, 6-8, 9.5-12 s (a take 10-10.5 cut out); pauses 2-3 (cut), 5-6 (left), 8-9.5 (cut), 12-12.4 (end)
    SPEECH = [(0.0, 2.0), (3.0, 5.0), (6.0, 8.0), (9.5, 10.0), (10.5, 12.0)]   # 10-10.5: a removed take
    SIL = [(2.0, 3.0), (5.0, 6.0), (8.0, 9.5), (12.0, 12.4)]
    CUTS = [{"start": 2.15, "end": 2.85}, {"start": 8.15, "end": 9.35}, {"start": 10.0, "end": 10.5}]

    def data(self):
        return self.P.build(12.4, self.CUTS, self.SIL, self.SPEECH)

    def test_build_lists_cut_and_remaining_pauses(self):
        d = self.data()
        self.assertEqual([(r["id"], r["kind"]) for r in d["removed"]], [("r215", "pause"), ("r815", "pause"), ("r1000", "other")])
        self.assertEqual(d["removed"][1]["at"], 7.45)          # 8.15 minus the 0.7 s cut before it
        self.assertEqual([(k["id"], k["src"]) for k in d["kept"]], [("k515", [5.15, 5.85])])
        self.assertEqual(d["kept"][0]["start"], 4.45)
        self.assertEqual(d["estimate"], {"airier": 0.6, "tighter": 0.7})

    def test_restore_and_remove_keep_phrases_and_move_items(self):
        plan = {"version": 1, "cuts": self.CUTS, "inserts": [{"start": 8.0, "end": 9.0, "path": "x"}],
                "transitions": [{"type": "dip", "at": 7.45}], "sfx": [{"id": "pop", "at": 4.0}]}
        new, notes = self.P.apply(plan, self.data(), {"pace": "keep", "restore": ["r215"], "remove": ["k515"]}, 12.4, self.SPEECH)
        self.assertEqual(new["cuts"], [{"start": 5.15, "end": 5.85}, {"start": 8.15, "end": 9.35}, {"start": 10.0, "end": 10.5}])
        self.assertEqual(new["sfx"][0]["at"], 4.7)              # same spoken moment: 4.0 out = 4.7 src, nothing cut before it now
        self.assertEqual(new["inserts"][0]["start"], 8.0)       # +0.7 s given back before it, 0.7 s cut: same place
        self.assertEqual(new["transitions"][0]["at"], 7.45)     # still on the 8.15 splice
        self.assertFalse(any("УВАГА" in n for n in notes), notes)
        self.assertIn("+0.0 с", notes[0])

    def test_paces(self):
        plan = {"cuts": self.CUTS}
        air, _ = self.P.apply(plan, self.data(), {"pace": "airier"}, 12.4, self.SPEECH)
        self.assertEqual(air["cuts"], [{"start": 2.3, "end": 2.7}, {"start": 8.3, "end": 9.2}, {"start": 10.0, "end": 10.5}])
        tight, _ = self.P.apply(plan, self.data(), {"pace": "tighter"}, 12.4, self.SPEECH)
        self.assertEqual(len(tight["cuts"]), 4)

    def test_refusals(self):
        d = self.data()
        with self.assertRaisesRegex(self.P.PauseError, "не пауза"):
            self.P.apply({"cuts": self.CUTS}, d, {"restore": ["r1000"]}, 12.4, self.SPEECH)
        with self.assertRaisesRegex(self.P.PauseError, "іншого набору склейок"):
            self.P.apply({"cuts": self.CUTS[:1]}, d, {}, 12.4, self.SPEECH)
        with self.assertRaisesRegex(self.P.PauseError, "посеред фрази"):
            self.P.apply({"cuts": self.CUTS}, d, {"remove": ["k515"]}, 12.4, [(5.4, 5.5)])
        with self.assertRaisesRegex(self.P.PauseError, "темп"):
            self.P.clean_choice({"pace": "fast"})

    def test_lost_transition_is_reported(self):
        plan = {"cuts": self.CUTS, "transitions": [{"type": "dip", "at": 2.0}]}
        _, notes = self.P.apply(plan, self.data(), {"restore": ["r215"]}, 12.4, self.SPEECH)
        self.assertTrue(any("без склейки" in n for n in notes), notes)

    @unittest.skipUnless(HAS_FFMPEG, "ffmpeg is required")
    def test_cli_on_synthetic_audio(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            tone = r"between(t\,0\,2)+between(t\,3\,5)+between(t\,6\,8)+between(t\,9.5\,12)"
            subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "color=c=gray:s=360x640:r=30:d=12.4",
                            "-f", "lavfi", "-i", f"aevalsrc=0.5*sin(2*PI*440*t)*({tone}):s=48000:d=12.4",
                            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(t / "s.mp4")], check=True)
            subs = {"segments": [{"start": a, "end": b, "text": "слово"} for a, b in self.SPEECH]}
            (t / "subs.json").write_text(json.dumps(subs))
            (t / "plan.json").write_text(json.dumps({"version": 1, "cuts": self.CUTS}))
            run = lambda *a: subprocess.run([sys.executable, str(SCRIPT), *a], capture_output=True, text=True)
            res = run("pause-data", "--input", str(t / "s.mp4"), "--plan", str(t / "plan.json"), "--subtitles", str(t / "subs.json"),
                      "--output", str(t / "pd.json"))
            self.assertEqual(res.returncode, 0, res.stderr[-1500:])
            d = json.loads((t / "pd.json").read_text())
            self.assertEqual([r["kind"] for r in d["removed"]], ["pause", "pause", "other"])
            self.assertEqual(len(d["kept"]), 1)
            (t / "choice.json").write_text(json.dumps({"pace": "keep", "restore": [], "remove": [d["kept"][0]["id"]], "status": "sent"}))
            res = run("pause-apply", "--input", str(t / "s.mp4"), "--plan", str(t / "plan.json"), "--pause-data", str(t / "pd.json"),
                      "--choice", str(t / "choice.json"), "--subtitles", str(t / "subs.json"), "--output", str(t / "new.json"))
            self.assertEqual(res.returncode, 0, res.stderr[-1500:])
            self.assertEqual(len(json.loads((t / "new.json").read_text())["cuts"]), 4)
            res = run("pause-data", "--input", str(t / "s.mp4"), "--plan", str(t / "plan.json"), "--output", str(t / "pd2.json"))
            self.assertEqual(res.returncode, 2)
            self.assertIn("--subtitles", res.stderr)


if __name__ == "__main__":
    unittest.main()


class WordCheckTests(unittest.TestCase):
    """«Жодне слово не вирізано» (check-words)."""
    T = {"segments": [{"words": [
        {"start": 0.0, "end": 0.4, "text": " Привіт"}, {"start": 0.5, "end": 0.9, "text": " друзі"},
        {"start": 2.0, "end": 2.4, "text": " ееее"}, {"start": 3.0, "end": 3.5, "text": " сьогодні"}]}]}

    def test_pause_cut_between_words_passes(self):
        r = v2.check_words([{"start": 0.95, "end": 1.9, "reason": "pause"}], self.T)
        self.assertEqual(r["status"], "PASS")
        self.assertIn("0 слів вирізано випадково", v2.words_report(r))

    def test_filler_cut_on_purpose_passes_and_is_listed(self):
        r = v2.check_words([{"start": 1.95, "end": 2.45, "reason": "filler"}], self.T)
        self.assertEqual(r["status"], "PASS")
        self.assertEqual([w["word"] for w in r["dropped_on_purpose"]], ["ееее"])

    def test_pause_cut_over_a_word_is_lost(self):
        r = v2.check_words([{"start": 0.45, "end": 1.0, "reason": "pause"}], self.T)
        self.assertEqual(r["status"], "FAIL")
        self.assertEqual(r["lost"][0]["word"], "друзі")

    def test_unlabelled_cut_over_a_word_is_lost(self):
        self.assertEqual(v2.check_words([{"start": 2.9, "end": 3.6}], self.T)["lost"][0]["word"], "сьогодні")

    def test_cut_edge_inside_a_word_clips_it(self):
        r = v2.check_words([{"start": 3.2, "end": 3.8, "reason": "take"}], self.T)
        self.assertEqual(r["status"], "FAIL")
        self.assertEqual(r["clipped"][0]["word"], "сьогодні")
        self.assertIn("ОБРІЗАНО", v2.words_report(r))

    def test_small_overlap_within_tolerance_passes(self):
        self.assertEqual(v2.check_words([{"start": 0.85, "end": 1.9, "reason": "pause"}], self.T)["status"], "PASS")


@unittest.skipUnless(HAS_FFMPEG, "ffmpeg is required")
class WordCheckAudioTests(unittest.TestCase):
    """check-words with the source audio: recognition stretches word edges over pauses, the audio decides."""

    def test_pause_cut_inside_a_stretched_word_edge_passes_with_audio(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "speech.wav"
            # sound 0–1 s, silence 1–2 s, sound 2–3 s (stand-ins for two words)
            subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                            "sine=f=300:d=3,volume='if(between(t,1,2),0,1)':eval=frame", str(src)], check=True)
            # recognition says the 2nd word starts at 1.5 s (0.5 s too early, over the silence)
            tr = {"segments": [{"words": [{"start": 0.0, "end": 1.0, "text": "one"},
                                          {"start": 1.5, "end": 3.0, "text": "two"}]}]}
            cuts = [{"start": 1.15, "end": 1.85, "reason": "pause"}]
            self.assertEqual(v2.check_words(cuts, tr)["status"], "FAIL")          # text alone: false alarm
            quiet = v2._silences(src, -40, 0.1)
            self.assertEqual(v2.check_words(cuts, tr, quiet)["status"], "PASS")   # audio confirms the pause
            over = cuts + [{"start": 2.1, "end": 2.6, "reason": "pause"}]
            self.assertEqual(v2.check_words(over, tr, quiet)["clipped"][0]["word"], "two")


class ReviewSheetTests(unittest.TestCase):
    def test_moments_cover_joins_effects_and_merge_close_ones(self):
        kept = [(0.0, 2.0), (3.0, 5.0), (6.0, 8.0)]            # joins at 2.0 and 4.0 of the output
        moments = v2.review_moments(6.0, kept, [{"start": 1.0, "end": 1.6}], [{"start": 4.6, "end": 5.4, "effect": "split"}],
                                    [{"at": 2.0, "type": "flash"}], [])
        at = [m["at"] for m in moments]
        self.assertEqual(at[0], 0.1)
        self.assertEqual(moments[-1]["what"], ["кінець"])
        joined = next(m for m in moments if abs(m["at"] - 2.0) < 0.2)
        self.assertEqual(sorted(joined["what"]), ["перехід flash", "склейка"])   # one tile for the cut and its transition
        self.assertTrue(any("ефект split" in m["what"] for m in moments))
        self.assertTrue(any(abs(m["at"] - 4.12) < 0.01 for m in moments))
        self.assertEqual(at, sorted(at))

    def test_render_writes_review_sheet(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "color=c=gray:s=720x1280:r=30:d=4",
                            "-f", "lavfi", "-i", "sine=duration=4", "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                            "-c:a", "aac", str(t / "s.mp4")], check=True)
            (t / "plan.json").write_text(json.dumps({"version": 1, "fps": 30, "cuts": [{"start": 1.5, "end": 2.0, "reason": "pause"}],
                                                     "zoom_events": [], "titles": [{"start": 0.5, "end": 1.2, "text": "Hi"}]}))
            subprocess.run([sys.executable, str(v2.V1_SCRIPT), "approve", "--source", str(t / "s.mp4"), "--no-subtitles",
                            "--approval", str(t / "approval.json"), "--confirm-user-approval"], check=True, capture_output=True)
            result = subprocess.run([sys.executable, str(SCRIPT), "render", "--input", str(t / "s.mp4"), "--plan", str(t / "plan.json"),
                                     "--approval", str(t / "approval.json"), "--review-sheet", str(t / "review.png"),
                                     "--output", str(t / "o.mp4")], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr[-2000:])
            self.assertIn("Review sheet:", result.stdout)
            self.assertIn("4 frame(s)", result.stdout)   # start, title, join, end
            dims = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=width,height", "-of", "csv=p=0",
                                   str(t / "review.png")], capture_output=True, text=True).stdout.strip()
            self.assertEqual(dims, f"{4 * 360 + 3 * 8},640")
