"""M9 chunk render cache: the reel is rendered in chunks of output time and unchanged chunks are reused."""
from __future__ import annotations

import importlib.util
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "video_toolkit.py"
spec = importlib.util.spec_from_file_location("video_toolkit_chunks", SCRIPT)
vt = importlib.util.module_from_spec(spec)
sys.path.insert(0, str(SCRIPT.parent))
spec.loader.exec_module(vt)


class HelperTests(unittest.TestCase):
    def test_chunks_follow_the_recording(self):
        timeline = [{"start": 0.0, "end": 1.0, "zoom": 1.0}, {"start": 1.5, "end": 5.0, "zoom": 1.0}]
        chunks = vt.chunk_plan(timeline, 30, 2.0)
        self.assertEqual([[(p["start"], p["end"]) for p in g] for _, g in chunks],
                         [[(0.0, 1.0), (1.5, 2.0)], [(2.0, 4.0)], [(4.0, 5.0)]])
        self.assertEqual([w for w, _ in chunks], [(0, 45), (45, 105), (105, 135)])
        moved = vt.chunk_plan([{"start": 0.0, "end": 0.8, "zoom": 1.0}, {"start": 1.5, "end": 5.0, "zoom": 1.0}], 30, 2.0)
        self.assertEqual(moved[1][1], chunks[1][1])      # a cut change in 0–2 s leaves the 2–4 s chunk as it was


    def test_window_timeline_clips_segments_and_keeps_camera_time(self):
        timeline = [{"start": 0.0, "end": 2.0, "zoom": 1.0}, {"start": 3.0, "end": 6.0, "zoom": 1.2, "camera": {"start": 3.0}}]
        out = vt.window_timeline(timeline, 1.5, 3.5)
        self.assertEqual([(s["start"], s["end"]) for s in out], [(1.5, 2.0), (3.0, 4.5)])
        self.assertEqual(out[1]["camera"], {"start": 3.0})
        self.assertEqual(vt.window_timeline(timeline, 4.0, 5.0)[0]["start"], 5.0)

    def test_ass_window_keeps_header_and_lines_on_screen(self):
        text = ("[Script Info]\nTitle: x\n[Events]\nFormat: Layer, Start, End, Style, Text\n"
                "Dialogue: 0,0:00:00.50,0:00:01.80,Default,,0,0,0,,Один\n"
                "Dialogue: 0,0:00:03.00,0:00:04.20,Default,,0,0,0,,Два, три\n")
        out = vt.ass_window(text, 2.0, 4.0)
        self.assertIn("[Script Info]", out)
        self.assertNotIn("Один", out)
        self.assertIn("Два, три", out)


class RetimeTests(unittest.TestCase):
    def test_items_stay_on_the_same_words_when_the_cuts_change(self):
        plan = {"version": 1, "cuts": [{"start": 1.0, "end": 1.5}],
                "titles": [{"text": "T", "start": 4.0, "end": 5.0}],
                "graphics": [{"type": "glass", "start": 2.0, "end": 3.5, "params": {"text": "x"}}],
                "sfx": [{"path": "/x.wav", "at": 4.5}]}
        out = vt.retime_plan(plan, 10.0, [{"start": 0.8, "end": 1.5}])
        self.assertEqual((out["titles"][0]["start"], out["titles"][0]["end"]), (3.8, 4.8))
        self.assertEqual((out["graphics"][0]["start"], out["graphics"][0]["end"]), (1.8, 3.3))
        self.assertEqual(out["sfx"][0]["at"], 4.3)
        back = vt.retime_plan(out, 10.0, [{"start": 1.0, "end": 1.5}])
        self.assertEqual(back["titles"], plan["titles"])
        self.assertEqual(back["graphics"][0]["start"], 2.0)

    def test_an_edge_inside_a_new_cut_moves_to_its_edge(self):
        plan = {"cuts": [], "titles": [{"text": "T", "start": 2.5, "end": 4.0}]}
        out = vt.retime_plan(plan, 10.0, [{"start": 2.0, "end": 3.0}])
        self.assertEqual((out["titles"][0]["start"], out["titles"][0]["end"]), (2.0, 3.0))


@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg is not installed")
class ChunkRenderTests(unittest.TestCase):
    def test_second_render_reuses_chunks_matches_full_and_an_edit_redoes_one_chunk(self):
        with tempfile.TemporaryDirectory(prefix="m9-") as name:
            tmp = Path(name)
            source, sfx = tmp / "s.mp4", tmp / "pop.wav"
            subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                            "testsrc2=s=1080x1920:r=30:d=6.5", "-f", "lavfi", "-i", "sine=f=330:d=6.5", "-shortest",
                            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(source)], check=True)
            subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                            "sine=f=900:d=0.2", str(sfx)], check=True)
            approval = tmp / "a.json"
            subprocess.run([sys.executable, str(SCRIPT), "approve", "--source", str(source), "--no-subtitles",
                            "--approval", str(approval), "--confirm-user-approval"], check=True, capture_output=True)
            plan = {"version": 1, "fps": 30, "cuts": [{"start": 1.0, "end": 1.5}],
                    "zoom_events": [{"start": 2.0, "end": 4.0, "zoom": 1.2, "move": "push"}],
                    "titles": [{"text": "Перший", "start": 0.2, "end": 1.2}, {"text": "Останній", "start": 4.0, "end": 5.2}],
                    "sfx": [{"path": str(sfx), "at": 3.0, "volume": 0.3}]}

            def render(out, plan_data, chunked=True):
                path = tmp / "p.json"
                path.write_text(json.dumps(plan_data, ensure_ascii=False), encoding="utf-8")
                res = subprocess.run([sys.executable, str(SCRIPT), "render", "--input", str(source), "--plan", str(path),
                                      "--approval", str(approval), "--output", str(tmp / out),
                                      *(["--chunk-cache", "--chunk-seconds", "2"] if chunked else [])],
                                     capture_output=True, text=True)
                self.assertEqual(res.returncode, 0, res.stderr[-1500:])
                found = re.search(r"reused (\d+), rendered (\d+)", res.stdout)
                return (int(found[1]), int(found[2])) if found else None

            cache = ROOT / "job" / "render-cache"
            before = set(cache.glob("*")) if cache.is_dir() else set()
            self.addCleanup(lambda: [p.unlink() for p in (set(cache.glob("*")) if cache.is_dir() else set()) - before])
            # chunks follow 2 s stretches of the recording: 0–2 (cut inside), 2–4, 4–6, 6–6.5, plus the audio
            first = render("c1.mp4", plan)
            self.assertEqual(first[1] + first[0], 5)
            self.assertEqual(render("c2.mp4", plan), (5, 0))     # nothing changed: everything reused
            self.assertEqual((tmp / "c1.mp4").read_bytes(), (tmp / "c2.mp4").read_bytes())

            render("full.mp4", plan, chunked=False)

            def frames(path):
                return subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v",
                                       "-show_entries", "stream=nb_read_frames", "-of", "csv=p=0", str(path)],
                                      capture_output=True, text=True, check=True).stdout.strip()
            self.assertEqual(frames(tmp / "c1.mp4"), frames(tmp / "full.mp4"))
            psnr = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(tmp / "full.mp4"), "-i", str(tmp / "c1.mp4"),
                                   "-lavfi", "[0:v][1:v]psnr", "-f", "null", "-"], capture_output=True, text=True).stderr
            average = float(re.search(r"average:([\d.]+|inf)", psnr)[1].replace("inf", "99"))
            self.assertGreater(average, 40)                      # the same picture, only encoder rounding differs

            edited = json.loads(json.dumps(plan))
            edited["titles"][1]["text"] = "Інший"                 # this title sits in the 4–6 s stretch only
            self.assertEqual(render("c3.mp4", edited), (4, 1))

            # a longer cut in the first stretch: only that chunk and the audio are made again; later chunks just move
            # (titles and SFX after the cut move with the speech: `retime`, the director and auto-clean all do this)
            moved = vt.retime_plan(edited, 6.5, [{"start": 0.8, "end": 1.5}])   # `retime` moves them with the speech
            self.assertEqual(render("c4.mp4", moved), (3, 2))
            render("full4.mp4", moved, chunked=False)
            self.assertEqual(frames(tmp / "c4.mp4"), frames(tmp / "full4.mp4"))
            psnr = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(tmp / "full4.mp4"), "-i", str(tmp / "c4.mp4"),
                                   "-lavfi", "[0:v][1:v]psnr", "-f", "null", "-"], capture_output=True, text=True).stderr
            self.assertGreater(float(re.search(r"average:([\d.]+|inf)", psnr)[1].replace("inf", "99")), 40)


    def test_preview_uses_its_own_cache_folder(self):
        with tempfile.TemporaryDirectory(prefix="m9p-") as name:
            tmp = Path(name)
            source, cache = tmp / "s.mp4", tmp / "project-cache"
            subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                            "testsrc2=s=1080x1920:r=30:d=4", "-f", "lavfi", "-i", "sine=f=330:d=4", "-shortest",
                            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(source)], check=True)
            approval = tmp / "a.json"
            subprocess.run([sys.executable, str(SCRIPT), "approve", "--source", str(source), "--no-subtitles",
                            "--approval", str(approval), "--confirm-user-approval"], check=True, capture_output=True)
            plan = tmp / "p.json"
            plan.write_text(json.dumps({"version": 1, "fps": 30, "cuts": [{"start": 1.0, "end": 1.4}],
                                        "titles": [{"text": "Привіт", "start": 0.2, "end": 1.0}]}), encoding="utf-8")
            runs = []
            for out in ("a.mp4", "b.mp4"):
                res = subprocess.run([sys.executable, str(SCRIPT), "render", "--preview", "--input", str(source),
                                      "--plan", str(plan), "--approval", str(approval), "--output", str(tmp / out),
                                      "--chunk-cache", "--chunk-seconds", "2", "--chunk-cache-dir", str(cache),
                                      "--progress-file", str(tmp / "progress.json")],
                                     capture_output=True, text=True)
                self.assertEqual(res.returncode, 0, res.stderr[-1500:])
                found = re.search(r"reused (\d+), rendered (\d+)", res.stdout)
                runs.append((int(found[1]), int(found[2])))
            self.assertEqual(runs, [(0, 3), (3, 0)])
            self.assertEqual(json.loads((tmp / "progress.json").read_text()), {"total": 3, "done": 3, "reused": 3})
            self.assertEqual(len(list(cache.glob("*"))), 3)
            size = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                                   "stream=width,height", "-of", "csv=p=0", str(tmp / "b.mp4")],
                                  capture_output=True, text=True, check=True).stdout.strip()
            self.assertEqual(size, "540,960")


if __name__ == "__main__":
    unittest.main()
