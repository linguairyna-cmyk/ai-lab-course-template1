"""SFX mix loudness regression tests.

Synthetic media only: every signal is generated with FFmpeg lavfi sources.
No private or user video is read, written or uploaded.
"""
import array
import importlib.util
import json
import math
import re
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

SR = 48000
BASE_SECONDS = 6.0
# Filter-level tolerance (lossless float PCM) and end-to-end tolerance (AAC).
FILTER_TOLERANCE_DB = 0.1
RENDER_TOLERANCE_DB = 0.5
HAS_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None

LEGACY_SFX_MIX = "amix=inputs={n}:duration=first:dropout_transition=0,alimiter=limit=0.95[aout]"


def rms_db(samples: array.array, start: float, end: float) -> float:
    chunk = samples[int(start * SR):int(end * SR)]
    if not chunk:
        raise AssertionError(f"no samples in window {start}-{end}")
    power = sum(x * x for x in chunk) / len(chunk)
    return 10 * math.log10(power + 1e-24)


def decode_pcm(command: list[str]) -> array.array:
    out = subprocess.run(command + ["-ac", "1", "-ar", str(SR), "-f", "f32le", "-"],
                         capture_output=True, check=True).stdout
    samples = array.array("f")
    samples.frombytes(out)
    if sys.byteorder != "little":
        samples.byteswap()
    return samples


def sine_input(frequency: int, seconds: float, sample_rate: int = 48000) -> list[str]:
    return ["-f", "lavfi", "-i", f"sine=frequency={frequency}:duration={seconds}:sample_rate={sample_rate}"]


def mix(sfx_events: list[dict], *, extra_video_input: bool = False, graph_parts: list[str] | None = None) -> array.array:
    """Run the toolkit audio graph on a 440 Hz 'voice' plus 880 Hz SFX tones."""
    command = ["ffmpeg", "-hide_banner", "-loglevel", "error", *sine_input(440, BASE_SECONDS)]
    first_sfx = 1
    if extra_video_input:
        # Simulates a future audio-less overlay input placed before the SFX inputs.
        command += ["-f", "lavfi", "-i", f"color=c=red:s=64x64:d={BASE_SECONDS}"]
        first_sfx = 2
    for event in sfx_events:
        command += sine_input(880, event.get("length", 0.25), 44100)
    indices = list(range(first_sfx, first_sfx + len(sfx_events)))
    parts = graph_parts if graph_parts is not None else vt.build_audio_filter(sfx_events, indices)
    graph = ";".join(["[0:a]anull[acat]", *parts])
    return decode_pcm(command + ["-filter_complex", graph, "-map", "[aout]"])


def original() -> array.array:
    return decode_pcm(["ffmpeg", "-hide_banner", "-loglevel", "error", *sine_input(440, BASE_SECONDS)])


class AudioGraphStructureTests(unittest.TestCase):
    def test_no_sfx_graph_is_unchanged(self):
        self.assertEqual(vt.build_audio_filter([], []), ["[acat]aresample=48000[aout]"])

    def test_sfx_graph_uses_unnormalised_mix_and_transparent_limiter(self):
        parts = vt.build_audio_filter([{"at": 1.0, "volume": 0.1}], [1])
        self.assertIn("normalize=0", parts[-1])
        self.assertIn("alimiter=limit=0.95:level=0:latency=1", parts[-1])
        self.assertIn("amix=inputs=2:duration=first", parts[-1])

    def test_audio_graph_only_references_source_mix_and_listed_sfx(self):
        events = [{"at": 0.5}, {"at": 1.0}, {"at": 2.0}]
        parts = vt.build_audio_filter(events, [4, 5, 6])
        referenced = set(re.findall(r"\[(\d+):a\]", ";".join(parts)))
        self.assertEqual(referenced, {"4", "5", "6"})
        self.assertNotIn("[0:a]", ";".join(parts))
        self.assertNotRegex(";".join(parts), r"\[\d+:v\]")
        self.assertIn("amix=inputs=4:", parts[-1])

    def test_rejects_source_or_duplicate_or_mismatched_indices(self):
        with self.assertRaises(vt.ToolkitError):
            vt.build_audio_filter([{"at": 1.0}], [0])
        with self.assertRaises(vt.ToolkitError):
            vt.build_audio_filter([{"at": 1.0}, {"at": 2.0}], [1, 1])
        with self.assertRaises(vt.ToolkitError):
            vt.build_audio_filter([{"at": 1.0}], [1, 2])
        with self.assertRaises(vt.ToolkitError):
            vt.build_audio_filter([], [1])


@unittest.skipUnless(HAS_FFMPEG, "ffmpeg/ffprobe not installed")
class SfxLoudnessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.orig = original()

    def assert_voice_preserved(self, mixed, windows, tolerance=FILTER_TOLERANCE_DB):
        for start, end in windows:
            delta = rms_db(mixed, start, end) - rms_db(self.orig, start, end)
            self.assertLessEqual(abs(delta), tolerance,
                                 f"voice level changed by {delta:+.2f} dB in {start}-{end}s")

    def test_legacy_chain_reproduces_the_ducking_defect(self):
        legacy = vt.build_audio_filter([{"at": 3.0, "volume": 0.1}], [1])
        legacy[-1] = "[abase][sfx1]" + LEGACY_SFX_MIX.format(n=2)
        mixed = mix([{"at": 3.0, "volume": 0.1}], graph_parts=legacy)
        before = rms_db(mixed, 0.5, 1.0) - rms_db(self.orig, 0.5, 1.0)
        after = rms_db(mixed, 3.5, 4.0) - rms_db(self.orig, 3.5, 4.0)
        self.assertLess(before, -5.0)
        self.assertGreater(after, 0.3)

    def test_single_sfx_voice_before_and_after(self):
        mixed = mix([{"at": 3.0, "volume": 0.1}])
        self.assertEqual(len(mixed), len(self.orig))
        self.assert_voice_preserved(mixed, [(0.5, 1.0), (2.5, 2.95), (3.5, 4.0), (5.0, 5.5)])

    def test_single_sfx_is_added_at_its_planned_volume(self):
        mixed = mix([{"at": 3.0, "volume": 0.1}])
        # Voice: 1/8-amplitude sine. SFX: same amplitude at volume 0.1.
        # Different frequencies, so powers add: 10*log10(1 + 0.1**2) ~= +0.043 dB.
        delta = rms_db(mixed, 3.02, 3.23) - rms_db(self.orig, 3.02, 3.23)
        self.assertAlmostEqual(delta, 10 * math.log10(1 + 0.1 ** 2), delta=0.03)

    def test_loud_sfx_mixes_without_ducking_voice_outside_it(self):
        mixed = mix([{"at": 3.0, "volume": 1.0}])
        delta = rms_db(mixed, 3.02, 3.23) - rms_db(self.orig, 3.02, 3.23)
        self.assertGreater(delta, 2.5)  # SFX audible on top of the voice, not normalised away
        self.assertLessEqual(max(abs(x) for x in mixed), 0.95 + 1e-3)
        self.assert_voice_preserved(mixed, [(0.5, 1.0), (3.5, 4.0)])

    def test_several_sfx_match_single_sfx_voice_level(self):
        events = [{"at": 1.5, "volume": 0.1}, {"at": 3.0, "volume": 0.1}, {"at": 4.5, "volume": 0.1}]
        mixed = mix(events)
        single = mix([{"at": 3.0, "volume": 0.1}])
        windows = [(0.5, 1.0), (2.0, 2.5), (3.5, 4.0), (5.0, 5.5)]
        self.assert_voice_preserved(mixed, windows)
        for start, end in windows:
            self.assertLessEqual(abs(rms_db(mixed, start, end) - rms_db(single, start, end)), FILTER_TOLERANCE_DB)

    def test_overlapping_sfx_keep_voice_level(self):
        events = [{"at": 2.0, "volume": 0.1, "length": 1.0}, {"at": 2.5, "volume": 0.1}]
        self.assert_voice_preserved(mix(events), [(0.5, 1.0), (3.5, 4.0), (5.0, 5.5)])

    def test_sfx_near_end_of_video(self):
        mixed = mix([{"at": 5.85, "volume": 0.1}])
        self.assertEqual(len(mixed), len(self.orig))  # duration=first: video length is kept
        self.assert_voice_preserved(mixed, [(0.5, 1.0), (4.0, 5.0), (5.3, 5.8)])

    def test_sfx_does_not_shift_voice_in_time(self):
        mixed = mix([{"at": 3.0, "volume": 0.1}])
        window = slice(SR, 2 * SR)
        self.assertLess(max(abs(a - b) for a, b in zip(mixed[window], self.orig[window])), 1e-4)

    def test_audio_less_input_does_not_change_audio(self):
        events = [{"at": 3.0, "volume": 0.1}]
        plain = mix(events)
        with_overlay = mix(events, extra_video_input=True)
        self.assertEqual(plain.tobytes(), with_overlay.tobytes())


@unittest.skipUnless(HAS_FFMPEG, "ffmpeg/ffprobe not installed")
class RenderLoudnessTests(unittest.TestCase):
    """End-to-end check through the real render command and AAC output."""

    def test_render_with_sfx_keeps_voice_level_of_render_without_sfx(self):
        with tempfile.TemporaryDirectory() as name:
            tmp = Path(name)
            source = tmp / "source.mp4"
            subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                            "-f", "lavfi", "-i", "color=c=navy:s=720x1280:r=30:d=6",
                            *sine_input(440, 6), "-shortest", "-c:v", "libx264",
                            "-pix_fmt", "yuv420p", "-c:a", "aac", str(source)], check=True)
            sfx = tmp / "sfx.wav"
            subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                            *sine_input(880, 0.25, 44100), str(sfx)], check=True)
            approval = tmp / "approval.json"
            subprocess.run([sys.executable, str(SCRIPT), "approve", "--source", str(source), "--no-subtitles",
                            "--approval", str(approval), "--confirm-user-approval"],
                           check=True, capture_output=True)
            outputs = {}
            for label, events in {"none": [], "one": [{"path": str(sfx), "at": 3.0, "volume": 0.1}],
                                  "three": [{"path": str(sfx), "at": t, "volume": 0.1} for t in (1.5, 3.0, 5.7)]}.items():
                plan = tmp / f"plan-{label}.json"
                plan.write_text(json.dumps({"version": 1, "fps": 30, "cuts": [], "zoom_events": [],
                                            "titles": [], "sfx": events}), encoding="utf-8")
                out = tmp / f"out-{label}.mp4"
                subprocess.run([sys.executable, str(SCRIPT), "render", "--input", str(source), "--plan", str(plan),
                                "--approval", str(approval), "--output", str(out)], check=True, capture_output=True)
                outputs[label] = decode_pcm(["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(out)])
            for label in ("one", "three"):
                for start, end in [(0.5, 1.0), (2.0, 2.5), (3.5, 4.0), (5.0, 5.5)]:
                    delta = rms_db(outputs[label], start, end) - rms_db(outputs["none"], start, end)
                    self.assertLessEqual(abs(delta), RENDER_TOLERANCE_DB,
                                         f"{label}: voice changed by {delta:+.2f} dB in {start}-{end}s")


if __name__ == "__main__":
    unittest.main()
