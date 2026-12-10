import contextlib
import importlib.util
import io
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "video_toolkit.py"
spec = importlib.util.spec_from_file_location("video_toolkit", SCRIPT)
vt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vt)


class TimelineTests(unittest.TestCase):
    def test_removed_intervals_create_kept_segments(self):
        kept = vt.remove_intervals(20.0, [{"start": 5.0, "end": 7.0}, {"start": 12.0, "end": 13.0}])
        self.assertEqual(kept, [(0.0, 5.0), (7.0, 12.0), (13.0, 20.0)])

    def test_subtitle_time_shifts_after_cut(self):
        self.assertEqual(vt.map_time_to_output(10.0, [{"start": 3.0, "end": 5.0}]), 8.0)

    def test_subtitle_intersecting_cut_fails(self):
        data = {"segments": [{"start": 4.0, "end": 6.0, "text": "spoken words"}]}
        with self.assertRaises(vt.ToolkitError):
            vt.map_subtitles(data, [{"start": 5.0, "end": 5.5}])

    def test_zoom_timeline_splits_kept_segments(self):
        result = vt.make_timeline(10.0, [], [{"start": 3.0, "end": 6.0, "zoom": 1.1}])
        self.assertEqual(len(result), 3)
        self.assertEqual([x["zoom"] for x in result], [1.0, 1.1, 1.0])


class SubtitleTests(unittest.TestCase):
    def test_ass_contains_gold_and_script_styles(self):
        data = {
            "version": 1,
            "language": "en",
            "segments": [{"start": 0.5, "end": 2.5, "parts": [
                {"text": "Hello ", "style": "normal"},
                {"text": "world", "style": "gold"},
                {"text": " softly", "style": "script"}
            ]}]
        }
        vt.validate_subtitle_data(data)
        ass = vt.subtitle_ass(data, {"subtitles": {}}, [])
        self.assertIn("Style: Gold,", ass)
        self.assertIn("Style: Script,", ass)
        self.assertIn("\\rGold", ass)
        self.assertIn("\\rScript", ass)

    def test_bad_segment_order_rejected(self):
        data = {"version": 1, "segments": [
            {"start": 2, "end": 3, "text": "later"},
            {"start": 1, "end": 1.5, "text": "earlier"}
        ]}
        with self.assertRaises(vt.ToolkitError):
            vt.validate_subtitle_data(data)



class ValidationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.output = Path(self.temp.name) / "final.mp4"
        self.output.write_bytes(b"synthetic-video")

    def tearDown(self):
        self.temp.cleanup()

    def make_info(self, pixel_format="yuv420p"):
        return {
            "duration_seconds": 12.0,
            "video": {
                "codec_name": "h264",
                "width": 1080,
                "height": 1920,
                "pix_fmt": pixel_format,
                "avg_frame_rate": "30/1",
            },
            "audio": {
                "codec_name": "aac",
                "sample_rate": "48000",
                "channels": 2,
            },
        }

    def make_args(self):
        return type("Args", (), {"input": str(self.output), "output": None})()

    def test_validate_passes_for_yuv420p_vertical_h264_aac(self):
        with patch.object(vt, "probe_video", return_value=self.make_info()), \
                patch.object(vt, "black_tail_seconds", return_value=0.0), patch.object(vt, "audio_peak_db", return_value=-12.0):
            with contextlib.redirect_stdout(io.StringIO()):
                vt.command_validate(self.make_args())

    def test_validate_rejects_non_yuv420p_pixel_format(self):
        with patch.object(vt, "probe_video", return_value=self.make_info("yuv444p")), \
                patch.object(vt, "black_tail_seconds", return_value=0.0), patch.object(vt, "audio_peak_db", return_value=-12.0):
            with contextlib.redirect_stdout(io.StringIO()):
                with self.assertRaises(vt.ToolkitError):
                    vt.command_validate(self.make_args())


@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg is required")
class FinalFileChecksTests(unittest.TestCase):
    """validate: black tail, silent audio and the duration the plan expects (synthetic media only)."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.dir = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def make(self, name, black_tail=0.0, silent=False):
        out = self.dir / name
        main = 2.0
        cmd = ["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s=1080x1920:r=30:d={main}"]
        if black_tail:
            cmd += ["-f", "lavfi", "-i", f"color=black:s=1080x1920:r=30:d={black_tail}"]
        audio = f"anullsrc=r=48000:cl=stereo:d={main + black_tail}" if silent else f"sine=f=440:d={main + black_tail}"
        cmd += ["-f", "lavfi", "-i", audio]
        if black_tail:
            cmd += ["-filter_complex", "[0:v][1:v]concat=n=2:v=1[v]", "-map", "[v]", "-map", "2:a"]
        cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(out)]
        subprocess.run(cmd, check=True)
        return out

    def run_validate(self, path, expected=None):
        args = type("Args", (), {"input": str(path), "output": str(self.dir / "report.json"), "expected_duration": expected})()
        with contextlib.redirect_stdout(io.StringIO()):
            try:
                vt.command_validate(args)
            except vt.ToolkitError:
                pass
        return json.loads((self.dir / "report.json").read_text())

    def test_good_file_passes_with_expected_duration(self):
        report = self.run_validate(self.make("ok.mp4"), expected=2.0)
        self.assertEqual(report["status"], "PASS", report["checks"])

    def test_black_tail_fails(self):
        report = self.run_validate(self.make("black.mp4", black_tail=1.2))
        self.assertFalse(report["checks"]["no_black_tail"])
        self.assertGreater(report["black_tail_seconds"], 1.0)

    def test_silent_audio_fails(self):
        self.assertFalse(self.run_validate(self.make("silent.mp4", silent=True))["checks"]["audio_not_silent"])

    def test_duration_mismatch_fails(self):
        self.assertFalse(self.run_validate(self.make("ok2.mp4"), expected=3.0)["checks"]["duration_matches_plan"])


if __name__ == "__main__":
    unittest.main()
