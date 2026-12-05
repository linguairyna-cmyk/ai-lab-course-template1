"""Tests for the Motion Effects face check (face_detect.py + motion_effects.face_check).

Pure geometry and placement logic with an injected sampler: no model weights, no network and
no real faces. A real-footage check is manual (see 08-VIDEO-STUDIO/MOTION-EFFECTS-ENGINE-INTEGRATION.md).
"""
import argparse
import importlib.util
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
spec = importlib.util.spec_from_file_location("motion_effects", SCRIPTS / "motion_effects.py")
me = importlib.util.module_from_spec(spec)
spec.loader.exec_module(me)
import face_detect as fd  # noqa: E402


def face(x, y, w, h):
    return {"x": x, "y": y, "w": w, "h": h, "score": 0.9}


def sampler_with(faces):
    def sampler(source, start, end):
        return {"status": "ok" if faces else "no_face_found", "samples": 8,
                "frames_with_face": 8 if faces else 0, "faces": faces, "model": "stub"}
    return sampler


def args(**kw):
    base = {"no_face_check": False, "allow_face_overlap": False}
    base.update(kw)
    return argparse.Namespace(**base)


def checklist_scene(n=3):
    return {"effect": "checklist", "start": 1.0, "end": 4.0,
            "params": {"items": [f"Item {i}" for i in range(n)], "step": 0.6}}


class GeometryTests(unittest.TestCase):
    def test_covered_share(self):
        f = {"x": 0, "y": 0, "w": 100, "h": 100}
        self.assertEqual(fd.covered_share(f, {"x": 50, "y": 0, "w": 100, "h": 100}), 0.5)
        self.assertEqual(fd.covered_share(f, {"x": 200, "y": 200, "w": 10, "h": 10}), 0.0)

    def test_pad_face_grows_more_above_for_hair_and_clips_to_canvas(self):
        padded = fd.pad_face({"x": 100, "y": 100, "w": 200, "h": 200})
        self.assertEqual(padded["y"], 10)          # 100 - 0.45*200
        self.assertEqual(padded["x"], 50)          # 100 - 0.25*200
        self.assertAlmostEqual(padded["y"] + padded["h"], 350)
        edge = fd.pad_face({"x": 0, "y": 0, "w": 200, "h": 200})
        self.assertEqual((edge["x"], edge["y"]), (0.0, 0.0))

    def test_zoom_box_scales_about_centre(self):
        centre = {"x": 540 - 50, "y": 960 - 50, "w": 100, "h": 100}
        z = fd.zoom_box(centre, 1.2)
        self.assertAlmostEqual(z["x"] + z["w"] / 2, 540)
        self.assertAlmostEqual(z["w"], 120)
        top = fd.zoom_box({"x": 540, "y": 300, "w": 10, "h": 10}, 1.2)
        self.assertLess(top["y"], 300)             # faces above centre move up when zooming in

    def test_choose_slot_takes_first_free_position(self):
        slots = [("top", {"x": 0, "y": 0, "w": 100, "h": 100}), ("lower", {"x": 0, "y": 500, "w": 100, "h": 100})]
        self.assertEqual(fd.choose_slot([], slots)[0], "top")
        self.assertEqual(fd.choose_slot([{"x": 10, "y": 10, "w": 20, "h": 20}], slots)[0], "lower")
        self.assertIsNone(fd.choose_slot([{"x": 0, "y": 0, "w": 100, "h": 700}], slots))

    def test_model_is_pinned_and_never_downloaded_while_rendering(self):
        self.assertTrue(fd.MODEL["url"].startswith("https://huggingface.co/"))
        self.assertRegex(fd.MODEL["url"], r"/resolve/[0-9a-f]{40}/")
        self.assertRegex(fd.MODEL["sha256"], r"^[0-9a-f]{64}$")
        self.assertIn("MIT", fd.MODEL["licence"])
        with tempfile.TemporaryDirectory() as tmp, unittest.mock.patch.dict("os.environ", {"AI_LAB_MODEL_DIR": tmp}):
            with self.assertRaises(fd.FaceDetectionUnavailable):
                fd.ensure_model()                  # default download=False


class PlacementTests(unittest.TestCase):
    def test_face_in_top_area_moves_checklist_below(self):
        scene = checklist_scene()
        record = me.face_check(scene, Path("x.mp4"), args(), sampler=sampler_with([face(400, 300, 260, 300)]))
        self.assertEqual(record["status"], "clear")
        self.assertEqual(record["slot"], "lower")
        self.assertEqual(scene["params"]["panel_y"], me.GRAPHICS_BOTTOM - me.checklist_height(3))
        self.assertLessEqual(record["graphic"]["y"] + record["graphic"]["h"], me.GRAPHICS_BOTTOM)

    def test_face_lower_keeps_checklist_on_top(self):
        scene = checklist_scene()
        record = me.face_check(scene, Path("x.mp4"), args(), sampler=sampler_with([face(400, 900, 200, 240)]))
        self.assertEqual(record["slot"], "top")
        self.assertEqual(scene["params"]["panel_y"], me.SAFE_TOP + 40)

    def test_face_everywhere_refuses_unless_user_accepted(self):
        big = [face(100, 250, 800, 1000)]
        with self.assertRaises(me.ToolkitError) as ctx:
            me.face_check(checklist_scene(), Path("x.mp4"), args(), sampler=sampler_with(big))
        self.assertIn("--allow-face-overlap", str(ctx.exception))
        self.assertIn("обличчя", str(ctx.exception))
        record = me.face_check(checklist_scene(), Path("x.mp4"), args(allow_face_overlap=True), sampler=sampler_with(big))
        self.assertEqual(record["status"], "overlap_accepted")
        self.assertGreater(record["covered_share"], 0)

    def test_zoom_caption_accounts_for_punch_in(self):
        # Face just below the top caption at 1x; the 1.3x punch-in pushes it up into the caption band.
        scene = {"effect": "digital-zoom", "start": 1.0, "end": 3.0, "params": {"zoom": 1.3, "text": "Ключ"}}
        record = me.face_check(scene, Path("x.mp4"), args(), sampler=sampler_with([face(440, 520, 200, 220)]))
        self.assertEqual(record["slot"], "lower")
        self.assertEqual(scene["params"]["caption_y"], me.GRAPHICS_BOTTOM - me.CAPTION_H)

    def test_no_face_unavailable_skipped_and_not_applicable(self):
        rec = me.face_check(checklist_scene(), Path("x.mp4"), args(), sampler=sampler_with([]))
        self.assertEqual((rec["status"], rec["slot"]), ("no_face_found", "top"))
        unavailable = lambda *a: {"status": "unavailable", "reason": "no model"}  # noqa: E731
        rec = me.face_check(checklist_scene(), Path("x.mp4"), args(), sampler=unavailable)
        self.assertEqual(rec["status"], "unavailable")
        self.assertIn("NOT RUN", me.face_line(rec))
        rec = me.face_check(checklist_scene(), Path("x.mp4"), args(no_face_check=True), sampler=sampler_with([face(0, 0, 9, 9)]))
        self.assertEqual(rec["status"], "skipped_by_user")
        zoom_only = {"effect": "digital-zoom", "start": 1, "end": 2, "params": {"zoom": 1.1}}
        self.assertEqual(me.face_check(zoom_only, Path("x.mp4"), args())["status"], "not_applicable")
        matte = {"effect": "text-behind-head", "start": 1, "end": 3, "params": {}}
        self.assertEqual(me.face_check(matte, Path("x.mp4"), args())["status"], "not_applicable")

    def test_filters_use_chosen_position(self):
        scene = checklist_scene(2)
        scene["params"]["panel_y"] = 777
        with tempfile.TemporaryDirectory() as tmp:
            filters = me.build_effect_filters("checklist", t0=0.5, t_end=3.0, params=scene["params"], temp=Path(tmp))
            self.assertIn("y=777:", filters[0])
            cap = me.build_effect_filters("digital-zoom", t0=0.5, t_end=2.0,
                                          params={"zoom": 1.1, "text": "Hi", "caption_y": 1140}, temp=Path(tmp))
            self.assertIn("y=1140:", cap[1])


if __name__ == "__main__":
    unittest.main()
