"""Cover Studio: cover spec, edits (move / size / font), layout checks, cover as the first frames.

Synthetic images and FFmpeg lavfi videos only; no participant media.
"""
import contextlib
import importlib.util
import io
import json
import shutil
import subprocess
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path

try:
    from PIL import Image
    HAS_PIL = True
except ImportError:  # pragma: no cover
    HAS_PIL = False

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
spec = importlib.util.spec_from_file_location("video_toolkit", SCRIPTS / "video_toolkit.py")
vt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vt)
if HAS_PIL:
    spec2 = importlib.util.spec_from_file_location("cover_studio", SCRIPTS / "cover_studio.py")
    cs = importlib.util.module_from_spec(spec2)
    spec2.loader.exec_module(cs)

HAS_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None
HAS_FONTS = Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf").is_file()


def base_spec(**texts):
    blocks = [dict(cs.default_text("title", "ХУК НА ОБКЛАДИНЦІ"), y=800)]
    return {"version": 1, "background": {"type": "color", "color": "#202020"}, "texts": blocks, **texts}


@unittest.skipUnless(HAS_PIL and HAS_FONTS, "Pillow or DejaVu fonts not installed")
class SpecAndEditTests(unittest.TestCase):
    def test_default_spec_is_valid(self):
        cs.validate_spec(base_spec())

    def test_unknown_field_rejected(self):
        bad = base_spec()
        bad["texts"][0]["rotation"] = 10
        with self.assertRaises(cs.CoverError):
            cs.validate_spec(bad)

    def test_move_up_down_left_right(self):
        data = base_spec()
        changes = cs.apply_edits(data, "title", move=["up:40", "right:25"], base_dir=Path.cwd())
        self.assertEqual((data["texts"][0]["y"], data["texts"][0]["x"]), (760, 565))
        self.assertIn("зсув вгору на 40 px", changes)

    def test_size_absolute_relative_and_percent(self):
        data = base_spec()
        for value, expected in (("120", 120), ("+12", 132), ("-32", 100), ("x1.2", 120), ("10%", 132)):
            cs.apply_edits(data, "title", size=value, base_dir=Path.cwd())
            self.assertEqual(data["texts"][0]["size"], expected)

    def test_library_font_and_weight(self):
        data = base_spec()
        self.assertIn("playfair", cs.font_choices())
        cs.apply_edits(data, "title", font="playfair", weight=900)          # no base_dir: file may be absent in CI
        self.assertEqual((data["texts"][0]["font"], data["texts"][0]["weight"]), ("playfair", 900))
        cs.validate_spec(data)
        data["texts"][0]["weight"] = 50
        with self.assertRaises(cs.CoverError):
            cs.validate_spec(data)
        with self.assertRaises(cs.CoverError):
            cs.apply_edits(base_spec(), "title", weight=1000)

    def test_size_limits(self):
        with self.assertRaises(cs.CoverError):
            cs.apply_edits(base_spec(), "title", size="400", base_dir=Path.cwd())

    def test_font_must_exist(self):
        data = base_spec()
        cs.apply_edits(data, "title", font="serif", base_dir=Path.cwd())
        self.assertEqual(data["texts"][0]["font"], "serif")
        with self.assertRaisesRegex(cs.CoverError, "font not found"):
            cs.apply_edits(data, "title", font="Comic Imaginary", base_dir=Path.cwd())

    def test_participant_font_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            own = Path(tmp) / "MyBrand.ttf"
            shutil.copyfile("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", own)
            data = base_spec()
            cs.apply_edits(data, "title", font=str(own), base_dir=Path.cwd())
            self.assertEqual(cs.layout_block(data["texts"][0], Path.cwd())["font_path"], str(own))

    def test_design_token_font_and_colour(self):
        tokens = {"status": "approved", "colors": {"accent": "#B01E23"},
                  "fonts": {"heading": {"file": "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf"}}}
        data = base_spec()
        cs.apply_edits(data, "title", font="heading", color="accent", base_dir=Path.cwd(), tokens=tokens)
        _, _, layouts = cs.render(data, Path.cwd(), None, tokens)
        self.assertEqual(layouts[0]["color"], (0xB0, 0x1E, 0x23))

    def test_place_keeps_block_inside_grid(self):
        data = base_spec()
        for where in ("top", "middle", "bottom"):
            cs.apply_edits(data, "title", place=where, base_dir=Path.cwd())
            _, bg, layouts = cs.render(data, Path.cwd(), None)
            grid = cs.grid_window(data)
            self.assertGreaterEqual(layouts[0]["box"][1], grid[1], where)
            self.assertLessEqual(layouts[0]["box"][3], grid[3], where)

    def test_align_presets(self):
        data = base_spec()
        cs.apply_edits(data, "title", halign="left", base_dir=Path.cwd())
        self.assertEqual((data["texts"][0]["x"], data["texts"][0]["align"]), (90, "left"))

    def test_add_and_remove_block(self):
        data = base_spec()
        cs.apply_edits(data, "sub", add="підзаголовок", base_dir=Path.cwd())
        self.assertEqual([b["id"] for b in data["texts"]], ["title", "sub"])
        cs.apply_edits(data, "sub", remove=True, base_dir=Path.cwd())
        self.assertEqual([b["id"] for b in data["texts"]], ["title"])

    def test_unknown_block(self):
        with self.assertRaisesRegex(cs.CoverError, "no text block"):
            cs.apply_edits(base_spec(), "nope", move=["up:10"], base_dir=Path.cwd())


@unittest.skipUnless(HAS_PIL and HAS_FONTS, "Pillow or DejaVu fonts not installed")
class CheckTests(unittest.TestCase):
    def statuses(self, data):
        _, bg, layouts = cs.render(data, Path.cwd(), None)
        return cs.check_layout(data, bg, layouts)

    def test_good_cover_has_no_fail(self):
        self.assertFalse([r for r in self.statuses(base_spec()) if r["status"] == "FAIL"])

    def test_text_cut_by_grid_is_fail(self):
        data = base_spec()
        data["texts"][0]["y"] = 120
        fails = [r for r in self.statuses(data) if r["status"] == "FAIL"]
        self.assertTrue(any("сітці" in r["detail"] for r in fails))

    def test_grid_crop_option(self):
        data = base_spec(grid_crop="1:1")
        data["texts"][0]["y"] = 300   # inside 3:4 window, outside 1:1 window (420–1500)
        self.assertTrue([r for r in self.statuses(data) if r["status"] == "FAIL"])

    def test_text_outside_canvas_is_fail(self):
        data = base_spec()
        data["texts"][0]["x"] = 1000
        self.assertTrue(any(r["check"] == "у межах кадру" and r["status"] == "FAIL" for r in self.statuses(data)))

    def test_low_contrast_warns_and_box_fixes_it(self):
        data = base_spec()
        data["background"]["color"] = "#F0F0F0"
        data["texts"][0]["color"] = "#FFFFFF"
        self.assertTrue(any(r["check"] == "контраст" and r["status"] == "WARN" for r in self.statuses(data)))
        data["texts"][0]["box"] = {"color": "#111111", "opacity": 1, "padding": 20}
        self.assertFalse(any(r["check"] == "контраст" and r["status"] == "WARN" for r in self.statuses(data)))

    def test_small_text_and_ui_zone_warn(self):
        data = base_spec()
        data["texts"][0].update({"size": 36, "y": 1560})
        checks = {r["check"] for r in self.statuses(data) if r["status"] == "WARN"}
        self.assertIn("розмір у сітці", checks)
        self.assertIn("інтерфейс Reels", checks)

    def test_photo_background_and_guides(self):
        with tempfile.TemporaryDirectory() as tmp:
            photo = Path(tmp) / "photo.jpg"
            Image.new("RGB", (800, 600), (40, 90, 160)).save(photo)
            data = base_spec()
            data["background"] = {"type": "image", "path": str(photo)}
            data.update(focus={"x": 0.3, "y": 0.5}, zoom=1.2, darken=0.3, gradient="bottom")
            cover, _, layouts = cs.render(data, Path.cwd(), photo)
            self.assertEqual(cover.size, (1080, 1920))
            self.assertEqual(cs.guides_image(cover, data, layouts).height, 960)


@unittest.skipUnless(HAS_PIL and HAS_FONTS and HAS_FFMPEG, "Pillow, fonts or ffmpeg not installed")
class CommandTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=720x1280:r=30:d=4",
                        "-f", "lavfi", "-i", "sine=frequency=400:duration=4", "-shortest", "-c:v", "libx264",
                        "-pix_fmt", "yuv420p", "-c:a", "aac", str(self.dir / "src.mp4")], check=True)
        self.spec = self.dir / "cover.json"
        data = base_spec()
        data["background"] = {"type": "video_frame", "video": str(self.dir / "src.mp4"), "at": 1.0}
        self.spec.write_text(json.dumps(data), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def quiet(self, func, args):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = func(args)
        return code, out.getvalue()

    def cover(self):
        return self.quiet(vt.command_cover, Namespace(spec=str(self.spec), output=str(self.dir / "cover.png"),
                                                      guides=str(self.dir / "guides.png"),
                                                      report=str(self.dir / "report.md"), tokens=None))

    def edit(self, **kwargs):
        args = dict(spec=str(self.spec), text="title", add=None, remove=False, set_text=None, move=None, place=None,
                    align=None, size=None, font=None, color=None, outline=None, box=None, width=None, tokens=None,
                    undo=False)
        args.update(kwargs)
        return self.quiet(vt.command_cover_edit, Namespace(**args))

    def test_cover_frames_proposal(self):
        _, out = self.quiet(vt.command_cover_frames, Namespace(input=str(self.dir / "src.mp4"), count=3,
                                                               output_dir=str(self.dir / "frames"),
                                                               sheet=str(self.dir / "frames.png")))
        self.assertEqual(len(list((self.dir / "frames").glob("frame-*.png"))), 3)
        self.assertIn("Proposal only", out)

    def test_render_edit_fail_and_undo(self):
        code, _ = self.cover()
        self.assertEqual(code, 0)
        with Image.open(self.dir / "cover.png") as image:
            self.assertEqual(image.size, (1080, 1920))
        self.edit(move=["up:700"])
        code, out = self.cover()
        self.assertEqual(code, 1)
        self.assertIn("FAIL", out)
        self.edit(undo=True)
        self.assertEqual(self.cover()[0], 0)

    def test_cover_as_first_frames_needs_exact_approval_and_respects_subtitles(self):
        self.cover()
        subs = self.dir / "subs.json"
        subs.write_text(json.dumps({"version": 1, "segments": [{"start": 0.6, "end": 2.0, "text": "привіт"}]}),
                        encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            vt.command_approve(Namespace(source=str(self.dir / "src.mp4"), subtitles=str(subs),
                                         approval=str(self.dir / "sa.json"), no_subtitles=False,
                                         confirm_user_approval=True))
        plan = self.dir / "plan.json"

        def render(duration):
            plan.write_text(json.dumps({"version": 1, "cover": {"image": str(self.dir / "cover.png"),
                                                                 "duration": duration}}), encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()):
                vt.command_render(Namespace(input=str(self.dir / "src.mp4"), plan=str(plan), subtitles=str(subs),
                                            approval=str(self.dir / "sa.json"), output=str(self.dir / "out.mp4"),
                                            config=None, assets=None, overlay_approval=None,
                                            cover_approval=str(self.dir / "cover-approval.json")))

        with self.assertRaisesRegex(vt.ToolkitError, "not approved"):
            render(0.5)
        with contextlib.redirect_stdout(io.StringIO()):
            vt.command_cover_approve(Namespace(cover=str(self.dir / "cover.png"),
                                               approval=str(self.dir / "cover-approval.json"),
                                               confirm_user_approval=True))
        with self.assertRaisesRegex(vt.ToolkitError, "hide the first approved subtitle"):
            render(1.0)
        render(0.5)
        info = vt.probe_video(self.dir / "out.mp4")
        self.assertAlmostEqual(info["duration_seconds"], 4.0, delta=0.1)
        self.edit(move=["down:10"])
        self.cover()
        with self.assertRaisesRegex(vt.ToolkitError, "changed after approval"):
            render(0.5)


if __name__ == "__main__":
    unittest.main()
