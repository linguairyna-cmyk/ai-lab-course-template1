"""M4 «Чистий голос»: plan "voice": {"clean": true} cleans the voice inside the render only.

Synthetic check: a 50 Hz hum under a 440 Hz tone. With the chain on, the hum drops against the tone,
the length does not change and the source file stays byte-identical."""
from __future__ import annotations

import hashlib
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
spec = importlib.util.spec_from_file_location("video_toolkit", SCRIPT)
vt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vt)
HAS_FFMPEG = shutil.which("ffmpeg") is not None


class VoiceFieldTests(unittest.TestCase):
    def test_field_values(self):
        self.assertFalse(vt.check_voice({}))
        self.assertFalse(vt.check_voice({"voice": {"clean": False}}))
        self.assertTrue(vt.check_voice({"voice": {"clean": True}}))
        for bad in ({"clean": "yes"}, {"clean": True, "speed": 1.1}, "clean"):
            with self.subTest(bad=bad), self.assertRaises(vt.ToolkitError):
                vt.check_voice({"voice": bad})

    def test_chain_never_changes_speed_or_length(self):
        for name in ("atempo", "asetrate", "rubberband", "atrim", "apad", "silenceremove"):
            self.assertNotIn(name, vt.VOICE_CLEAN)

    def test_schema_allows_only_clean(self):
        schema = json.loads((ROOT / "schemas" / "edit-plan.schema.json").read_text(encoding="utf-8"))
        voice = schema["properties"]["voice"]
        self.assertEqual(set(voice["properties"]), {"clean"})
        self.assertFalse(voice["additionalProperties"])


def band_rms(video: Path, freq: int) -> float:
    err = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(video), "-af", f"bandpass=f={freq}:w=20,astats",
                          "-f", "null", "-"], capture_output=True, text=True).stderr
    return float(re.findall(r"RMS level dB: (-?[\d.]+)", err)[-1])


@unittest.skipUnless(HAS_FFMPEG, "ffmpeg is not installed")
class VoiceCleanRender(unittest.TestCase):
    def test_hum_drops_length_and_source_stay(self):
        with tempfile.TemporaryDirectory(prefix="voice-clean-") as name:
            tmp = Path(name)
            source = tmp / "source.mp4"
            subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                            "-f", "lavfi", "-i", "color=gray:s=1080x1920:r=30:d=4",
                            "-f", "lavfi", "-i", "sine=f=50:d=4,volume=0.5",
                            "-f", "lavfi", "-i", "sine=f=440:d=4,volume=0.3",
                            "-filter_complex", "[1:a][2:a]amix=inputs=2:normalize=0[a]",
                            "-map", "0:v", "-map", "[a]", "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                            "-c:a", "aac", str(source)], check=True)
            before = hashlib.sha256(source.read_bytes()).hexdigest()
            approval = tmp / "approval.json"
            subprocess.run([sys.executable, str(SCRIPT), "approve", "--source", str(source), "--no-subtitles",
                            "--approval", str(approval), "--confirm-user-approval"], check=True, capture_output=True)
            outs = {}
            for clean in (False, True):
                plan = tmp / f"plan-{clean}.json"
                plan.write_text(json.dumps({"version": 1, "fps": 30, "cuts": [{"start": 1.5, "end": 2.0}],
                                            "zoom_events": [], "titles": [], "sfx": [], "voice": {"clean": clean}}))
                out = tmp / f"out-{clean}.mp4"
                subprocess.run([sys.executable, str(SCRIPT), "render", "--input", str(source), "--plan", str(plan),
                                "--approval", str(approval), "--output", str(out)], check=True, capture_output=True)
                outs[clean] = out
            hum = {c: band_rms(o, 50) - band_rms(o, 440) for c, o in outs.items()}
            self.assertLess(hum[True], hum[False] - 5)       # the hum is at least 5 dB lower against the tone
            for out in outs.values():
                self.assertAlmostEqual(vt.probe_video(out)["duration_seconds"], 3.5, delta=0.05)
            self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), before)


if __name__ == "__main__":
    unittest.main()
