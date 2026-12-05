"""Tests for REEL AI STUDIO V2 inserts. Synthetic media only; no private footage."""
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
        self.assertEqual(set(look.PRESETS), {"editorial", "karaoke", "label", "custom"})
        for preset in look.PRESETS:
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
        for preset in look.PRESETS:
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


@unittest.skipUnless(HAS_FFMPEG, "ffmpeg is required")
class RenderTests(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
