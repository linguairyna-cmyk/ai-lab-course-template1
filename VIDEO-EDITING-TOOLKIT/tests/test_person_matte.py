"""Tests for the person matte engine (person_matte.py) and matte effects (matte_effects.py).

Synthetic frames and masks only (a drawn "person" on a gradient), generated at runtime. CI does not
need the model weights: the matte cache for the CLI test is synthesised with FFmpeg. Tests that need
numpy/OpenCV/Pillow are skipped when requirements-matte.txt is not installed; the one test that runs
the real model is skipped when the weights are not in the local cache.
"""
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
spec = importlib.util.spec_from_file_location("motion_effects", SCRIPTS / "motion_effects.py")
me = importlib.util.module_from_spec(spec)
spec.loader.exec_module(me)
vt = me.vt

try:
    import numpy as np
    import cv2
    import PIL  # noqa: F401
    import person_matte as pm
    import matte_effects as mx
    HAVE_DEPS = True
except ImportError:  # optional requirements-matte.txt not installed
    HAVE_DEPS = False

HAVE_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
W, H = 1080, 1920
FACE = (540, 860)  # a point inside the synthetic face


def person_mask(dx: int = 0, dy: int = 0) -> "np.ndarray":
    """Head (ellipse) + shoulders/torso, centred; head top ~ y=640+dy (dy<=0, the body is extended)."""
    if dy:
        m = np.roll(person_mask(dx), dy, axis=0)
        m[dy:] = m[dy - 1]
        return m
    m = np.zeros((H, W), np.float32)
    cv2.ellipse(m, (540 + dx, 840), (150, 200), 0, 0, 360, 1.0, -1)
    cv2.rectangle(m, (380 + dx, 1000), (700 + dx, 1100), 1.0, -1)
    cv2.ellipse(m, (540 + dx, 1500), (330, 420), 0, 180, 360, 1.0, -1)
    cv2.rectangle(m, (210 + dx, 1500), (870 + dx, H - 1), 1.0, -1)
    return cv2.GaussianBlur(m, (0, 0), 2)


def person_frame(mask: "np.ndarray") -> "np.ndarray":
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    bg = np.stack([60 + 80 * yy / H, 70 + 60 * xx / W, 90 + 0 * xx], -1)
    person = np.array([205, 140, 110], np.float32)
    out = bg * (1 - mask[..., None]) + person * mask[..., None]
    return out.astype(np.uint8)


@unittest.skipUnless(HAVE_DEPS, "optional matte packages (requirements-matte.txt) not installed")
class MatteMathTests(unittest.TestCase):
    def test_temporal_smooth_steadies_static_edges_but_follows_motion(self):
        prev = np.full((4, 4), 0.5, np.float32)
        cur = prev.copy()
        cur[0, 0] = 0.52  # flicker
        cur[3, 3] = 1.0   # real motion
        out = pm.temporal_smooth(cur, prev)
        self.assertLess(abs(out[0, 0] - 0.5), 0.02 * 0.5)
        self.assertEqual(out[3, 3], 1.0)
        self.assertIs(pm.temporal_smooth(cur, None), cur)

    def test_guided_filter_keeps_range_and_edges(self):
        guide = np.zeros((64, 64), np.float32)
        guide[:, 32:] = 1.0
        src = guide.copy()
        src[10, 10] = 0.6  # noise in a flat area
        out = pm.guided_filter(guide, src, radius=4)
        self.assertTrue(((out >= 0) & (out <= 1)).all())
        self.assertLess(out[10, 10], 0.2)
        self.assertGreater(out[32, 40], 0.9)
        self.assertLess(out[32, 20], 0.1)

    def test_subject_box(self):
        box = pm.subject_box(person_mask())
        self.assertAlmostEqual(box["top"], 640, delta=6)
        self.assertAlmostEqual(box["head_x"], 540, delta=6)
        self.assertIsNone(pm.subject_box(np.zeros((32, 32), np.float32)))

    def test_model_is_pinned(self):
        info = pm.MODELS[pm.DEFAULT_MODEL]
        self.assertRegex(info["sha256"], r"^[0-9a-f]{64}$")
        self.assertIn("/resolve/", info["url"])
        self.assertIn("Apache-2.0", info["licence"])
        self.assertIn(info["sha256"][:12], pm.model_path().name)


@unittest.skipUnless(HAVE_DEPS, "optional matte packages (requirements-matte.txt) not installed")
class EffectTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        tmp = Path(cls.tmp.name)
        cls.mattes = [person_mask(dx) for dx in (0, 4, 8, 4, 0)]
        cls.frames = [person_frame(m) for m in cls.mattes]
        # Frame Break needs the head near the top of the shot.
        cls.high_mattes = [person_mask(dx, dy=-360) for dx in (0, 4, 8)]
        cls.high_frames = [person_frame(m) for m in cls.high_mattes]
        from PIL import Image
        cls.images = []
        for i, colour in enumerate(((240, 200, 120), (120, 190, 240), (200, 240, 160))):
            path = tmp / f"user-image-{i}.png"
            Image.new("RGB", (600, 800), colour).save(path)
            cls.images.append(str(path))
        cls.background = str(tmp / "user-background.png")
        Image.new("RGB", (1200, 2000), (30, 160, 90)).save(cls.background)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def params(self, effect):
        return {
            "text-behind-head": {"text": "FOCUS"},
            "headline-wall": {"items": ["First headline", "Second one", "Third"]},
            "couch-wall": {"images": self.images},
            "green-screen": {"background": self.background},
            "chart-grow": {"values": [10, 20, 35], "labels": ["A", "B", "C"], "title": "Growth"},
            "frame-break": {"text": "@handle"},
            "cover-story": {"text": "EXPERT", "items": ["Line one", "Line two"]},
            "doodle-boil": {"text": "Idea!"},
            "paper-cut": {"text": "Step 1"},
        }[effect]

    def inputs(self, effect):
        return (self.high_mattes, self.high_frames) if effect == "frame-break" else (self.mattes, self.frames)

    def render(self, effect, t=1.5):
        mattes, frames = self.inputs(effect)
        fx = mx.build(effect, self.params(effect), 0.0, 3.0, mattes, frames)
        out = mx.render_frame(fx, t, frames[0], mattes[0])
        return fx, out

    def test_registry_matches_motion_effects(self):
        self.assertEqual(set(mx.REGISTRY), set(me.MATTE_IMPLEMENTED))

    def test_every_effect_renders_and_changes_the_frame(self):
        for effect in me.MATTE_IMPLEMENTED:
            with self.subTest(effect=effect):
                fx, out = self.render(effect)
                mattes, frames = self.inputs(effect)
                self.assertEqual(out.shape, (H, W, 3))
                self.assertEqual(out.dtype, np.uint8)
                diff = np.abs(out.astype(int) - frames[0].astype(int)).max(axis=2)
                self.assertGreater((diff > 30).mean(), 0.002, "effect left the frame unchanged")
                outside = mx.render_frame(fx, 5.0, frames[0], mattes[0])
                self.assertTrue(np.array_equal(outside, frames[0]), "frame outside the window must be untouched")

    def test_person_stays_on_top_of_behind_graphics(self):
        # Effects that keep the speaker as filmed: the face pixels must be unchanged.
        for effect in ("text-behind-head", "headline-wall", "couch-wall", "chart-grow", "cover-story"):
            with self.subTest(effect=effect):
                _, out = self.render(effect)
                x, y = FACE
                np.testing.assert_allclose(out[y - 20:y + 20, x - 20:x + 20].astype(int),
                                           self.frames[0][y - 20:y + 20, x - 20:x + 20].astype(int), atol=3)

    def test_text_behind_head_is_hidden_only_by_the_person(self):
        fx, out = self.render("text-behind-head")
        diff = np.abs(out.astype(int) - self.frames[0].astype(int)).max(axis=2) > 30
        person = self.mattes[0] > 0.9
        self.assertFalse((diff & person).any(), "text drawn over the person")
        self.assertGreaterEqual(fx.qa["text_visible_ratio"], mx.MIN_VISIBLE)

    def test_green_screen_replaces_background_only(self):
        _, out = self.render("green-screen")
        self.assertLess(np.abs(out[100, 100].astype(int) - np.array([30, 160, 90])).max(), 25)
        x, y = FACE
        self.assertLess(np.abs(out[y, x].astype(int) - self.frames[0][y, x].astype(int)).max(), 6)

    def test_green_screen_scroll_moves_background_slowly(self):
        from PIL import Image
        path = Path(self.tmp.name) / "stripes.png"
        stripes = np.zeros((2400, 1200, 3), np.uint8)
        stripes[np.arange(2400) % 80 < 40] = (240, 240, 240)
        Image.fromarray(stripes).save(path)
        mattes, frames = self.inputs("green-screen")
        fx = mx.build("green-screen", {"background": str(path), "bg_scroll": 40.0}, 0.0, 3.0, mattes, frames)
        a = mx.render_frame(fx, 1.0, frames[0], mattes[0])[60:300, 60:120]
        b = mx.render_frame(fx, 2.0, frames[0], mattes[0])[60:300, 60:120]
        self.assertGreater(np.abs(a.astype(int) - b.astype(int)).mean(), 20, "background did not scroll")
        still = mx.build("green-screen", {"background": str(path)}, 0.0, 3.0, mattes, frames)
        np.testing.assert_array_equal(mx.render_frame(still, 1.0, frames[0], mattes[0])[60:300, 60:120],
                                      mx.render_frame(still, 2.0, frames[0], mattes[0])[60:300, 60:120])

    def test_text_behind_head_refuses_when_head_hides_it(self):
        low = [np.roll(m, -560, axis=0) for m in self.mattes]  # head at the very top: no headroom
        low_frames = [person_frame(m) for m in low]
        with self.assertRaises(mx.EffectInputError):
            mx.build("text-behind-head", {"text": "FOCUS"}, 0, 3, low, low_frames)

    def test_layout_refuses_without_free_background(self):
        full = [np.ones((H, W), np.float32) for _ in range(3)]
        frames = [person_frame(m) for m in full]
        for effect in ("headline-wall", "chart-grow"):
            with self.subTest(effect=effect), self.assertRaises(mx.EffectInputError):
                mx.build(effect, self.params(effect), 0, 3, full, frames)

    def test_layout_cards_keep_cards_off_the_person_and_each_others_text(self):
        size = (300, 120)

        def builder(_):
            sprite = mx.Sprite(np.zeros((size[1], size[0], 3), np.float32), np.ones((size[1], size[0]), np.float32))
            return sprite, 0, size[0], size[1]

        inset = (20, 20, 20, 20)
        placed = mx.layout_cards([builder] * 4, self.mattes, widths=(0,), top=mx.SAFE_TOP,
                                 bottom=H - mx.SAFE_BOTTOM, inset=inset, max_overlap=0.4)
        occ = np.max(self.mattes, axis=0) > 0.3
        boxes = []
        for _, _, cx, cy in placed:
            x0, y0 = int(cx - size[0] / 2), int(cy - size[1] / 2)
            boxes.append((x0, y0, x0 + size[0], y0 + size[1]))
            content = occ[y0 + inset[1]:y0 + size[1] - inset[3], x0 + inset[0]:x0 + size[0] - inset[2]]
            self.assertLess(content.mean(), 0.02, "card text area covered by the person")
        for i, (a0, b0, a1, b1) in enumerate(boxes):
            for j, (c0, d0, c1, d1) in enumerate(boxes):
                if j < i:  # a later card must not lie on an earlier card's text area
                    ix = max(0, min(c1 - inset[2], a1) - max(c0 + inset[0], a0) - 8)
                    iy = max(0, min(d1 - inset[3], b1) - max(d0 + inset[1], b0) - 8)
                    self.assertEqual(ix * iy, 0, f"card {i} covers the text of card {j}")

    def test_missing_user_image_is_refused(self):
        with self.assertRaises((mx.EffectInputError, FileNotFoundError, OSError, ValueError)):
            mx.build("couch-wall", {"images": ["/nonexistent/photo.png"]}, 0, 3, self.mattes, self.frames)

    def test_frame_break_refuses_low_head(self):
        with self.assertRaises(mx.EffectInputError):
            mx.build("frame-break", {}, 0, 3, self.mattes, self.frames)


class ParamValidationTests(unittest.TestCase):
    """Validation happens in motion_effects.py before any matte or model is touched."""

    def args(self, **kw):
        base = dict(text=None, items=None, images=None, background=None, bg_blur=0.0, bg_scroll=0.0, values=None, labels=None,
                    unit=None, title=None, color=None)
        base.update(kw)
        return type("A", (), base)()

    def test_chart_requires_user_numbers(self):
        with self.assertRaisesRegex(vt.ToolkitError, "Never invent"):
            me.matte_params("chart-grow", self.args())
        with self.assertRaisesRegex(vt.ToolkitError, "numbers"):
            me.matte_params("chart-grow", self.args(values="12,abc"))
        with self.assertRaisesRegex(vt.ToolkitError, "one label per value"):
            me.matte_params("chart-grow", self.args(values="1,2,3", labels="a,b"))
        p = me.matte_params("chart-grow", self.args(values="1,2.5", labels="a,b", unit="%"))
        self.assertEqual(p["values"], [1.0, 2.5])

    def test_images_and_background_must_exist(self):
        with self.assertRaisesRegex(vt.ToolkitError, "couch-wall needs --images"):
            me.matte_params("couch-wall", self.args())
        with self.assertRaisesRegex(vt.ToolkitError, "not found"):
            me.matte_params("couch-wall", self.args(images="/nonexistent/a.png"))
        with self.assertRaisesRegex(vt.ToolkitError, "green-screen needs --background"):
            me.matte_params("green-screen", self.args())
        bg = Path(tempfile.mkdtemp()) / "bg.png"
        bg.write_bytes(b"x")
        with self.assertRaisesRegex(vt.ToolkitError, "bg-scroll"):
            me.matte_params("green-screen", self.args(background=str(bg), bg_scroll=200))
        self.assertEqual(me.matte_params("green-screen", self.args(background=str(bg), bg_scroll=30))["bg_scroll"], 30.0)

    def test_text_effects(self):
        with self.assertRaisesRegex(vt.ToolkitError, "must not be empty"):
            me.matte_params("text-behind-head", self.args())
        with self.assertRaisesRegex(vt.ToolkitError, "2-6 items"):
            me.matte_params("headline-wall", self.args(items="only one"))
        with self.assertRaisesRegex(vt.ToolkitError, "#RRGGBB"):
            me.matte_params("text-behind-head", self.args(text="Hi", color="red"))


@unittest.skipUnless(HAVE_DEPS and HAVE_FFMPEG, "needs matte packages and FFmpeg")
class MatteCliTests(unittest.TestCase):
    """End-to-end preview with a synthetic matte cache (no model download)."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dir = Path(cls.tmp.name)
        cls.job = cls.dir / "job"
        cls.job.mkdir()
        cls.source = cls.job / "source.mp4"
        mask = person_mask()
        frame = person_frame(mask)
        cv2.imwrite(str(cls.dir / "frame.png"), cv2.cvtColor(frame, cv2.COLOR_RGB2BGR))
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-loop", "1", "-r", "30", "-i", str(cls.dir / "frame.png"),
                        "-f", "lavfi", "-i", "sine=frequency=440:duration=4", "-t", "4", "-shortest",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(cls.source)], check=True)
        sha = hashlib.sha256(cls.source.read_bytes()).hexdigest()
        cls.no_subs = cls.job / "approval.json"
        cls.no_subs.write_text(json.dumps({"status": "NO_SUBTITLES_APPROVED", "source_sha256": sha}))
        cls.sha = sha
        cls.mask = mask

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def write_cache(self):
        folder = pm.cache_dir(self.sha, self.job)
        folder.mkdir(parents=True, exist_ok=True)
        small = (cv2.resize(self.mask, (pm.MATTE_W, pm.MATTE_H)) * 255).astype(np.uint8)
        cv2.imwrite(str(folder / "m.png"), small)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-loop", "1", "-r", "30", "-i", str(folder / "m.png"),
                        "-frames:v", "120", "-c:v", "ffv1", "-pix_fmt", "gray", str(folder / "matte.mkv")], check=True)
        (folder / "m.png").unlink()
        vt.write_json(folder / "matte.json", {
            "version": 1, "status": "complete", "pipeline": pm.PIPELINE_VERSION, "source_file": "source.mp4",
            "source_sha256": self.sha, "model": "modnet", "model_name": "synthetic", "model_sha256": "0" * 64,
            "model_licence": "test", "frames": 120, "fps": 30, "size": [pm.MATTE_W, pm.MATTE_H], "file": "matte.mkv"})

    def cli(self, *args):
        return subprocess.run([sys.executable, str(SCRIPTS / "motion_effects.py"), *map(str, args)],
                              capture_output=True, text=True)

    def preview(self, out):
        return self.cli("preview", "--effect", "text-behind-head", "--text", "FOCUS", "--input", self.source,
                        "--start", "1.0", "--duration", "2", "--approval", self.no_subs,
                        "--workspace", self.job, "--output", out)

    def test_preview_requires_matte_then_renders(self):
        out = self.dir / "a" / "preview.mp4"
        if not pm.find_matte(self.source, self.job):
            result = self.preview(out)
            self.assertEqual(result.returncode, 2)
            self.assertIn("No person matte", result.stderr)
            self.assertFalse(out.exists())
        self.write_cache()
        result = self.preview(out)
        self.assertEqual(result.returncode, 0, result.stderr)
        info = vt.probe_video(out)
        self.assertTrue(info["has_audio"])
        manifest = json.loads(out.with_suffix(".json").read_text())
        self.assertEqual(manifest["matte"]["model"], "modnet")
        self.assertGreaterEqual(manifest["effect_qa"]["text_visible_ratio"], mx.MIN_VISIBLE)
        self.assertTrue(any("hair" in line for line in manifest["manual_qa"]))

    def test_render_lock_blocks_matte_effects(self):
        self.write_cache()
        wrong = self.job / "wrong-approval.json"
        wrong.write_text(json.dumps({"status": "NO_SUBTITLES_APPROVED", "source_sha256": "0" * 64}))
        out = self.dir / "b" / "preview.mp4"
        result = self.cli("preview", "--effect", "text-behind-head", "--text", "FOCUS", "--input", self.source,
                          "--start", "1.0", "--approval", wrong, "--workspace", self.job, "--output", out)
        self.assertEqual(result.returncode, 2)
        self.assertIn("different source", result.stderr)
        self.assertFalse(out.exists())

    def test_apply_needs_confirmation(self):
        self.write_cache()
        out = self.dir / "c" / "final.mp4"
        result = self.cli("apply", "--effect", "text-behind-head", "--text", "FOCUS", "--input", self.source,
                          "--start", "1.0", "--approval", self.no_subs, "--workspace", self.job, "--output", out)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(out.exists())


@unittest.skipUnless(HAVE_DEPS and HAVE_FFMPEG and os.environ.get("AI_LAB_TEST_MODEL") == "1",
                     "real-model test: set AI_LAB_TEST_MODEL=1 with the weights in the local cache")
class RealModelTests(unittest.TestCase):
    def test_model_runs_on_synthetic_frame(self):
        path = pm.ensure_model(download=False)
        session = pm.new_session(path)
        info = pm.MODELS[pm.DEFAULT_MODEL]
        w, h = info["input_size"]
        x = np.zeros((1, 3, h, w), np.float32)
        out = session.run(None, {session.get_inputs()[0].name: x})[0]
        self.assertEqual(out.shape[-2:], (h, w))


if __name__ == "__main__":
    unittest.main()
