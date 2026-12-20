"""Tests for frame-by-frame face tracking and automatic music choice. Synthetic data and media only."""
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "v2_toolkit.py"
spec = importlib.util.spec_from_file_location("v2_toolkit_ftm", SCRIPT)
v2 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(v2)
ft, music, look = v2.facetrack, v2.music, v2.look
HAS_FFMPEG = shutil.which("ffmpeg") is not None
try:
    import numpy as np
except ImportError:  # pragma: no cover
    np = None


def evaluate(expr, **names):
    return eval(expr.replace("clip", "C"), {"C": lambda v, a, b: min(max(v, a), b), **names})


def fake_track(sw, sh, xs, fps=10.0, y=700.0, size=300.0):
    return {"version": 1, "source_name": "source.mp4", "source_size": [sw, sh], "scaled_size": [sw, sh], "fps": fps,
            "frame_count": len(xs), "frames_with_face": len(xs), "status": "ok", "coverage": 1.0,
            "reframe": sw > 1081, "frames": [{"t": round(i / fps, 4), "cx": x, "cy": y, "w": size, "h": size * 1.2,
                                              "found": True} for i, x in enumerate(xs)]}


class FaceTrackGeometryTests(unittest.TestCase):
    def test_scaled_size_covers_the_vertical_canvas(self):
        self.assertEqual(ft.scaled_size(1080, 1920), (1080, 1920))
        self.assertEqual(ft.scaled_size(720, 1280), (1080, 1920))
        w, h = ft.scaled_size(1920, 1080)
        self.assertEqual(h, 1920)
        self.assertAlmostEqual(w, 3413, delta=1)

    def test_pick_follows_the_same_speaker_not_the_bigger_face(self):
        prev = {"x": 100, "y": 100, "w": 200, "h": 240}
        same = {"x": 110, "y": 105, "w": 205, "h": 245}
        other = {"x": 700, "y": 100, "w": 260, "h": 300}
        self.assertIs(ft.pick([other, same], prev), same)
        self.assertIs(ft.pick([other, same], None), other)          # first frame: the largest face
        poster = {"x": 900, "y": 1500, "w": 60, "h": 70}
        self.assertIsNone(ft.pick([poster], prev))                  # a small far face does not steal the track
        self.assertIsNone(ft.pick([], prev))

    def test_short_gaps_are_interpolated_long_ones_held(self):
        a, b = {"x": 0.0, "y": 0.0, "w": 10.0, "h": 10.0}, {"x": 100.0, "y": 0.0, "w": 10.0, "h": 10.0}
        out = ft.fill_gaps([a, None, None, None, b], fps=10)
        self.assertAlmostEqual(out[2]["x"], 50.0)
        held = ft.fill_gaps([a] + [None] * 30 + [b], fps=10)       # 3 s gap: hold the last position
        self.assertEqual(held[15]["x"], 0.0)
        self.assertEqual(ft.fill_gaps([None, a, None], 10)[0]["x"], 0.0)

    def test_deadzone_ignores_small_moves_and_follows_big_ones(self):
        jitter = [500 + (5 if i % 2 else -5) for i in range(30)]
        self.assertEqual(set(ft.deadzone(jitter, 20)), {495})
        moved = ft.deadzone([500] * 5 + [700] * 5, 20)
        self.assertEqual(moved[-1], 680)
        smooth = ft.smooth_path([500.0] * 15 + [800.0] * 15, 30, 10)
        self.assertTrue(all(b >= a - 1e-6 for a, b in zip(smooth, smooth[1:])))   # no overshoot back and forth

    def test_piecewise_expression_matches_python_and_holds_at_the_ends(self):
        keys = [(0.0, 100.0), (1.0, 300.0), (2.5, 300.0), (3.0, 0.0)]
        expr = ft.piecewise_expr(keys, "t")
        for t in (-1, 0, 0.4, 1, 2, 2.75, 3, 9):
            self.assertAlmostEqual(evaluate(expr, t=t), ft.eval_piecewise(keys, t), places=1)
        shifted = ft.piecewise_expr(keys, "(t+2.000)")
        self.assertAlmostEqual(evaluate(shifted, t=-1.5), ft.eval_piecewise(keys, 0.5), places=1)

    def test_reframe_crop_follows_the_face_and_stays_inside(self):
        tr = ft.Track(fake_track(3413, 1920, [400, 1700, 3300]))
        self.assertTrue(tr.reframe)
        self.assertEqual(tr.crop_x(0), 0.0)                       # face near the left edge: window at the edge
        self.assertAlmostEqual(tr.crop_x(1), 1700 - 540)
        self.assertEqual(tr.crop_x(2), 3413 - 1080)
        self.assertAlmostEqual(tr.canvas_centre(1)[0], 540)
        vertical = ft.Track(fake_track(1080, 1920, [300, 300]))
        self.assertFalse(vertical.reframe)
        self.assertEqual(vertical.canvas_centre(0)[0], 300)

    def test_zoom_anchor_runs_on_output_time_after_cuts(self):
        xs = [200.0] * 20 + [800.0] * 20                     # face jumps at 2 s of the take
        tr = ft.Track(fake_track(1080, 1920, xs))
        timeline = [{"start": 0.0, "end": 1.0}, {"start": 3.0, "end": 4.0}]   # 1-3 s cut out
        ax, _ = tr.zoom_anchor(timeline)
        self.assertAlmostEqual(evaluate(ax, t=0.5), 200, delta=1)
        self.assertAlmostEqual(evaluate(ax, t=1.5), 800, delta=1)

    def test_zoom_filter_scales_about_the_anchor(self):
        centred = look.zoom_filter("1.2")
        self.assertIn("x='(trunc(1080*(1.2)/2)*2-1080)/2'", centred)
        anchored = look.zoom_filter("1.2", ("300", "700"))
        x = anchored.split(":x='")[1].split("'")[0]
        sw = evaluate("trunc(1080*(1.2)/2)*2".replace("trunc", "int"))
        x_val = evaluate(x.replace("trunc", "int"))
        self.assertAlmostEqual((300 + x_val) / (sw / 1080), 300, delta=1)   # the anchor stays where it was
        self.assertEqual(look.zoom_filter("1", ("1", "1")), "null")

    def test_sampler_gives_canvas_boxes_of_every_frame_in_the_window(self):
        tr = ft.Track(fake_track(3413, 1920, [1700.0] * 30))
        out = tr.sampler()(None, 1.0, 2.0)
        self.assertEqual(out["status"], "ok")
        self.assertEqual(out["samples"], 11)
        self.assertAlmostEqual(out["faces"][0]["x"] + out["faces"][0]["w"] / 2, 540)

    def test_load_refuses_a_track_of_another_take_or_without_face(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "t.json"
            p.write_text(json.dumps(fake_track(1080, 1920, [500])), encoding="utf-8")
            self.assertEqual(ft.load(p, Path("source.mp4"))["status"], "ok")
            with self.assertRaises(ft.TrackError):
                ft.load(p, Path("other.mp4"))
            p.write_text(json.dumps({**fake_track(1080, 1920, [500]), "status": "no_face_found"}), encoding="utf-8")
            with self.assertRaises(ft.TrackError):
                ft.load(p)


class MusicTests(unittest.TestCase):
    def test_profile_reads_mood_and_pace(self):
        fast = music.reel_profile(10, music.words_of({"segments": [{"text": "Секрет! Лайфхак: швидко, топ " * 8}]}))
        self.assertEqual(fast["mood"], "energetic")
        self.assertIn("upbeat pop", fast["instagram_queries"])
        calm = music.reel_profile(20, music.words_of({"segments": [{"text": "Розповім спокійно одну історію"}]}))
        self.assertEqual(calm["mood"], "calm")
        neutral = music.reel_profile(10, ["англійська"] * 20)
        self.assertEqual(neutral["mood"], "warm")
        self.assertEqual(music.reel_profile(10, [], mood="expert")["mood"], "expert")
        with self.assertRaises(music.MusicError):
            music.reel_profile(10, [], mood="sad")

    def test_licences(self):
        self.assertTrue(music.licence_ok({"licence": "own"})[0])
        self.assertTrue(music.licence_ok({"licence": "CC0"})[0])
        self.assertTrue(music.licence_ok({"licence": "CC BY 4.0", "credit": "Author"})[0])
        self.assertFalse(music.licence_ok({"licence": "CC BY 4.0"})[0])          # credit needed
        self.assertFalse(music.licence_ok({"licence": "CC BY-NC 4.0", "credit": "A"})[0])
        self.assertFalse(music.licence_ok({"licence": "CC BY-ND", "credit": "A"})[0])
        self.assertFalse(music.licence_ok({"licence": ""})[0])
        self.assertFalse(music.licence_ok({"licence": "youtube"})[0])

    def test_pick_prefers_mood_and_tempo_and_skips_unlicensed(self):
        prof = music.reel_profile(15, ["секрет"] * 50)
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            for name in ("a.mp3", "b.mp3", "c.mp3"):
                (d / name).write_bytes(b"x")
            (d / music.CATALOG).write_text(json.dumps({"tracks": [
                {"file": "a.mp3", "licence": "own", "moods": ["calm"], "bpm": 80, "energy": "low", "duration": 60},
                {"file": "b.mp3", "licence": "CC0", "moods": ["energetic"], "bpm": 122, "energy": "high", "duration": 60},
                {"file": "c.mp3", "licence": "", "moods": ["energetic"], "bpm": 120, "energy": "high", "duration": 60},
            ]}), encoding="utf-8")
            out = music.pick(d, prof)
        self.assertEqual([t["file"] for t in out["tracks"]], ["b.mp3", "a.mp3"])
        self.assertEqual(out["skipped"][0]["file"], "c.mp3")
        self.assertFalse(out["tracks"][0]["plan"]["requested_by_person"])      # never on by itself
        self.assertEqual(music.pick(None, prof)["tracks"], [])

    def test_plan_needs_the_persons_request_and_a_licence(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "m.mp3"
            f.write_bytes(b"x")
            base = {"file": str(f), "licence": "own"}
            with self.assertRaises(music.MusicError):
                music.validate_plan(base)
            ok = music.validate_plan({**base, "requested_by_person": True})
            self.assertTrue(ok["duck"])
            with self.assertRaises(music.MusicError):
                music.validate_plan({**base, "requested_by_person": True, "licence": "CC BY-NC"})
            with self.assertRaises(music.MusicError):
                music.validate_plan({**base, "requested_by_person": True, "gain_db": 0})
        parts = music.mix_chain("voice", 3, {**ok, "gain_db": -17}, 10.0, "mixed")
        self.assertIn("sidechaincompress", ";".join(parts))
        self.assertTrue(parts[-1].endswith("[mixed]"))

    @unittest.skipIf(np is None, "numpy not installed")
    def test_tempo_of_clicks(self):
        rate = 11025
        s = np.zeros(rate * 20, dtype=np.float32)
        for k in range(0, len(s), int(rate * 0.5)):            # 120 BPM
            s[k:k + 300] = 0.8 * np.exp(-np.arange(min(300, len(s) - k)) / 60.0)
        self.assertAlmostEqual(music.tempo(s, rate), 120, delta=2)
        self.assertIsNone(music.tempo(np.full(rate * 20, 0.2, dtype=np.float32), rate))


@unittest.skipUnless(HAS_FFMPEG, "ffmpeg not installed")
class RenderTests(unittest.TestCase):
    def test_render_reframes_wide_take_and_mixes_requested_music(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            # a bright square ("face") moving across a dark wide picture
            subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                            "color=c=0x202020:s=640x360:r=10:d=4", "-f", "lavfi", "-i", "color=c=white:s=60x60:r=10:d=4",
                            "-f", "lavfi", "-i", "sine=f=300:duration=4", "-filter_complex",
                            "[0:v][1:v]overlay=x='40+120*t':y=150,format=yuv420p[v]", "-map", "[v]", "-map", "2:a",
                            "-c:v", "libx264", "-c:a", "aac", "-t", "4", str(t / "source.mp4")], check=True)
            subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                            "sine=f=500:duration=3", str(t / "song.wav")], check=True)
            sw, sh = ft.scaled_size(640, 360)
            k = sh / 360
            xs = [(70 + 120 * (i / 10)) * k for i in range(40)]
            track = fake_track(sw, sh, xs, fps=10, y=180 * k, size=60 * k)
            (t / "track.json").write_text(json.dumps(track), encoding="utf-8")
            plan = {"version": 1, "cuts": [], "zoom_events": [{"start": 1.0, "end": 3.0, "zoom": 1.2}],
                    "music": {"file": str(t / "song.wav"), "licence": "own", "requested_by_person": True}}
            (t / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
            subprocess.run([sys.executable, str(v2.V1_SCRIPT), "approve", "--source", str(t / "source.mp4"),
                            "--no-subtitles", "--approval", str(t / "approval.json"), "--confirm-user-approval"],
                           check=True, capture_output=True)
            r = subprocess.run([sys.executable, str(SCRIPT), "render", "--input", str(t / "source.mp4"), "--plan",
                                str(t / "plan.json"), "--approval", str(t / "approval.json"), "--face-track",
                                str(t / "track.json"), "--output", str(t / "out.mp4")], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr[-2000:])
            self.assertIn("reframed to 9:16", r.stdout)
            self.assertIn("Music: song", r.stdout)
            for at in (0.5, 3.5):   # the white square stays near the middle of the 9:16 picture as it moves
                raw = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", str(at), "-i",
                                      str(t / "out.mp4"), "-frames:v", "1", "-vf", "scale=108:192,format=gray",
                                      "-f", "rawvideo", "-"], capture_output=True).stdout
                cols = [sum(raw[y * 108 + x] for y in range(192)) for x in range(108)]
                brightest = max(range(108), key=lambda x: cols[x])
                self.assertLess(abs(brightest - 54), 20, (at, brightest))
            plan["music"]["requested_by_person"] = False
            (t / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
            r = subprocess.run([sys.executable, str(SCRIPT), "render", "--input", str(t / "source.mp4"), "--plan",
                                str(t / "plan.json"), "--approval", str(t / "approval.json"), "--output",
                                str(t / "out2.mp4")], capture_output=True, text=True)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("only when the person asked", r.stderr + r.stdout)


if __name__ == "__main__":
    unittest.main()
