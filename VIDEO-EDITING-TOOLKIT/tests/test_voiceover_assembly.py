"""assemble-voiceover: clips + voiceover, and expert video + hook clip.

Synthetic media only: every clip and voice is generated with FFmpeg lavfi sources.
No private or user video is read, written or uploaded.
"""
import array
import contextlib
import importlib.util
import io
import json
import math
import shutil
import subprocess
import sys
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
spec = importlib.util.spec_from_file_location("video_toolkit", SCRIPTS / "video_toolkit.py")
vt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vt)
spec2 = importlib.util.spec_from_file_location("voiceover_assembly", SCRIPTS / "voiceover_assembly.py")
va = importlib.util.module_from_spec(spec2)
spec2.loader.exec_module(va)

HAS_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None


def fake_probe(durations):
    def probe(path):
        name = Path(path).name
        if name not in durations:
            raise AssertionError(f"unexpected probe of {name}")
        return {"duration_seconds": durations[name], "video": {"width": 720}, "has_audio": True,
                "audio": {"channels": 2}}
    return probe


class FakePath(type(Path())):
    def is_file(self):  # all fake clips "exist"
        return True


def resolve(clip):
    return FakePath("/job") / clip


VOICE_AUDIO = {"duration_seconds": 6.0, "has_audio": True, "video": None, "audio": {"channels": 1}}
VOICE_VIDEO = {"duration_seconds": 6.0, "has_audio": True, "video": {"width": 1080}, "audio": {"channels": 2}}


def plan(*segments, **extra):
    return {"version": 1, "segments": list(segments), **extra}


class ValidatePlanTests(unittest.TestCase):
    probe = staticmethod(fake_probe({"a.mp4": 4.0, "b.mp4": 5.0}))

    def check(self, montage, voice=VOICE_AUDIO):
        return va.validate_plan(montage, voice, self.probe, resolve)

    def test_valid_plan_covers_voice(self):
        result = self.check(plan({"start": 0, "end": 3, "clip": "a.mp4"},
                                 {"start": 3, "end": 6, "clip": "b.mp4", "clip_in": 1, "zoom": 1.1}))
        self.assertEqual(len(result["segments"]), 2)
        self.assertEqual(result["clip_audio"], "mute")
        self.assertEqual(result["voice_channels"], 1)

    def test_gap_rejected(self):
        with self.assertRaisesRegex(va.AssemblyError, "gap"):
            self.check(plan({"start": 0, "end": 2, "clip": "a.mp4"}, {"start": 2.5, "end": 6, "clip": "b.mp4"}))

    def test_overlap_rejected(self):
        with self.assertRaisesRegex(va.AssemblyError, "overlap"):
            self.check(plan({"start": 0, "end": 3, "clip": "a.mp4"}, {"start": 2.5, "end": 6, "clip": "b.mp4"}))

    def test_must_cover_whole_voice(self):
        with self.assertRaisesRegex(va.AssemblyError, "cover the whole voice"):
            self.check(plan({"start": 0, "end": 3, "clip": "a.mp4"}, {"start": 3, "end": 5, "clip": "b.mp4"}))

    def test_clip_too_short(self):
        with self.assertRaisesRegex(va.AssemblyError, "only 4.00s long"):
            self.check(plan({"start": 0, "end": 3, "clip": "a.mp4", "clip_in": 2}, {"start": 3, "end": 6, "clip": "b.mp4"}))

    def test_segment_minimum_length(self):
        with self.assertRaisesRegex(va.AssemblyError, "shorter than"):
            self.check(plan({"start": 0, "end": 0.3, "clip": "a.mp4"}, {"start": 0.3, "end": 6, "clip": "b.mp4"}))

    def test_background_volume_capped(self):
        with self.assertRaisesRegex(va.AssemblyError, "voice stays dominant"):
            self.check(plan({"start": 0, "end": 3, "clip": "a.mp4"}, {"start": 3, "end": 6, "clip": "b.mp4"},
                            clip_audio="background", clip_audio_volume=0.6))

    def test_voice_clip_needs_picture(self):
        with self.assertRaisesRegex(va.AssemblyError, "expert video"):
            self.check(plan({"start": 0, "end": 3, "clip": "a.mp4"}, {"start": 3, "end": 6, "clip": "VOICE", "clip_in": 3}))

    def test_voice_clip_must_stay_in_sync(self):
        with self.assertRaisesRegex(va.AssemblyError, "in sync"):
            self.check(plan({"start": 0, "end": 3, "clip": "a.mp4"}, {"start": 3, "end": 6, "clip": "VOICE", "clip_in": 0}),
                       voice=VOICE_VIDEO)

    def test_expert_with_hook_is_valid(self):
        result = self.check(plan({"start": 0, "end": 2.5, "clip": "a.mp4", "role": "hook"},
                                 {"start": 2.5, "end": 6, "clip": "VOICE", "clip_in": 2.5}), voice=VOICE_VIDEO)
        self.assertEqual(result["segments"][1]["clip"], "VOICE")
        self.assertNotIn("VOICE", result["clips"])

    def test_unknown_fields_rejected(self):
        with self.assertRaises(va.AssemblyError):
            self.check(plan({"start": 0, "end": 6, "clip": "a.mp4", "speed": 2}))


class TransitionTests(unittest.TestCase):
    probe = staticmethod(fake_probe({"a.mp4": 4.0, "b.mp4": 5.0}))

    def check(self, montage):
        return va.validate_plan(montage, VOICE_AUDIO, self.probe, resolve)

    def two(self, transition, clip_in=1.0, **extra):
        second = {"start": 3, "end": 6, "clip": "b.mp4", "clip_in": clip_in}
        if transition is not None:
            second["transition"] = transition
        return plan({"start": 0, "end": 3, "clip": "a.mp4"}, second, **extra)

    def test_default_is_cut(self):
        result = self.check(self.two(None))
        self.assertEqual(result["segments"][1]["transition"], {"type": "cut", "duration": 0.0})

    def test_named_transition_gets_default_duration(self):
        result = self.check(self.two("crossfade"))
        self.assertEqual(result["segments"][1]["transition"], {"type": "crossfade", "duration": 0.4})

    def test_plan_default_and_segment_override(self):
        result = self.check(plan({"start": 0, "end": 2, "clip": "a.mp4"},
                                 {"start": 2, "end": 4, "clip": "b.mp4", "clip_in": 1},
                                 {"start": 4, "end": 6, "clip": "b.mp4", "clip_in": 3, "transition": "cut"},
                                 transition={"type": "flash_white", "duration": 0.3}))
        self.assertEqual([s["transition"]["type"] for s in result["segments"]], ["cut", "flash_white", "cut"])

    def test_unknown_transition_rejected(self):
        with self.assertRaisesRegex(va.AssemblyError, "unknown transition"):
            self.check(self.two("starwipe"))

    def test_first_segment_cannot_have_transition(self):
        with self.assertRaisesRegex(va.AssemblyError, "first segment"):
            self.check(plan({"start": 0, "end": 3, "clip": "a.mp4", "transition": "crossfade"},
                            {"start": 3, "end": 6, "clip": "b.mp4"}))

    def test_duration_limits(self):
        with self.assertRaisesRegex(va.AssemblyError, "between"):
            self.check(self.two({"type": "crossfade", "duration": 1.5}))

    def test_incoming_clip_needs_room_before_clip_in(self):
        with self.assertRaisesRegex(va.AssemblyError, "before clip_in"):
            self.check(self.two("crossfade", clip_in=0.0))

    def test_outgoing_clip_needs_room_after_end(self):
        # a.mp4 is 4.0s; segment 1 uses 0..3.9 and a 0.4s transition needs 0.2s more.
        montage = plan({"start": 0, "end": 3.9, "clip": "a.mp4"},
                       {"start": 3.9, "end": 6, "clip": "b.mp4", "clip_in": 1, "transition": "crossfade"})
        with self.assertRaisesRegex(va.AssemblyError, "needs 0.20s more"):
            self.check(montage)

    def test_transition_longer_than_half_segment_rejected(self):
        # Segment 2 is 0.8s long; a 0.6s transition would take more than half of it.
        montage = plan({"start": 0, "end": 4.0, "clip": "b.mp4"},
                       {"start": 4.0, "end": 4.8, "clip": "a.mp4", "clip_in": 1,
                        "transition": {"type": "crossfade", "duration": 0.6}},
                       {"start": 4.8, "end": 6.0, "clip": "a.mp4", "clip_in": 2})
        with self.assertRaisesRegex(va.AssemblyError, "longer than half"):
            self.check(montage)

    def test_xfade_is_centred_on_the_boundary(self):
        normalised = self.check(self.two({"type": "slide_left", "duration": 0.5}))
        argv = va.build_command(Path("/job/voice.m4a"), normalised, Path("/job/out.mp4"))
        graph = argv[argv.index("-filter_complex") + 1]
        self.assertIn("xfade=transition=slideleft:duration=0.500:offset=2.750", graph)
        self.assertIn("trim=start=0.000:duration=3.250", graph)   # outgoing +0.25s
        self.assertIn("trim=start=0.750:duration=3.250", graph)   # incoming starts 0.25s early
        self.assertIn("[voice]anull[aout]", graph)                # audio untouched


class BuildCommandTests(unittest.TestCase):
    def test_mono_voice_is_duplicated_not_rematrixed(self):
        normalised = va.validate_plan(plan({"start": 0, "end": 6, "clip": "b.mp4"}), VOICE_AUDIO,
                                      fake_probe({"b.mp4": 6.0}), resolve)
        graph = va.build_command(Path("/job/voice.m4a"), normalised, Path("/job/out.mp4"))
        graph = graph[graph.index("-filter_complex") + 1]
        self.assertIn("pan=stereo|c0=c0|c1=c0", graph)
        self.assertIn("[voice]anull[aout]", graph)
        self.assertNotIn("amix", graph)

    def test_background_mix_keeps_voice_level(self):
        normalised = va.validate_plan(plan({"start": 0, "end": 6, "clip": "b.mp4"}, clip_audio="background"),
                                      VOICE_AUDIO, fake_probe({"b.mp4": 6.0}), resolve)
        graph = va.build_command(Path("/job/voice.m4a"), normalised, Path("/job/out.mp4"))
        graph = graph[graph.index("-filter_complex") + 1]
        self.assertIn("normalize=0", graph)
        self.assertIn("volume=0.120", graph)


class DerivedApprovalTests(unittest.TestCase):
    base = {"status": "SUBTITLES_APPROVED", "source_sha256": "v" * 64, "source_file": "voice.m4a",
            "subtitle_sha256": "s" * 64, "subtitle_file": "/job/subs.json", "approved_at": "t"}

    def test_carries_subtitle_decision(self):
        record = va.derived_approval(self.base, voice_sha256="v" * 64, output_name="assembled.mp4",
                                     output_sha256="o" * 64, montage_sha256="m" * 64, approved_at="now")
        self.assertEqual(record["source_sha256"], "o" * 64)
        self.assertEqual(record["subtitle_sha256"], "s" * 64)
        self.assertEqual(record["derived_from"]["voice_sha256"], "v" * 64)

    def test_rejects_other_voice(self):
        with self.assertRaises(va.AssemblyError):
            va.derived_approval(self.base, voice_sha256="x" * 64, output_name="a", output_sha256="o",
                                montage_sha256="m", approved_at="now")


def lavfi(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args], check=True)


def mean_db(path):
    out = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", "48000",
                          "-af", "pan=mono|c0=c0", "-f", "f32le", "-"], capture_output=True, check=True).stdout
    samples = array.array("f")
    samples.frombytes(out)
    if sys.byteorder != "little":
        samples.byteswap()
    power = sum(x * x for x in samples) / max(1, len(samples))
    return 10 * math.log10(power + 1e-24)


@unittest.skipUnless(HAS_FFMPEG, "ffmpeg/ffprobe not installed")
class EndToEndTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        lavfi("-f", "lavfi", "-i", "sine=frequency=300:duration=6", "-ac", "1", "-c:a", "aac",
              str(self.dir / "voice.m4a"))
        lavfi("-f", "lavfi", "-i", "testsrc2=s=1280x720:r=30:d=4", "-f", "lavfi", "-i",
              "sine=frequency=900:duration=4", "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p",
              "-c:a", "aac", str(self.dir / "a.mp4"))
        lavfi("-f", "lavfi", "-i", "color=c=red:s=720x1280:r=60:d=5", "-c:v", "libx264", "-pix_fmt",
              "yuv420p", str(self.dir / "b.mov"))
        (self.dir / "subs.json").write_text(json.dumps({"version": 1, "language": "uk", "segments": [
            {"start": 0.3, "end": 2.5, "text": "перша фраза"}, {"start": 3.0, "end": 5.5, "text": "друга фраза"}]}),
            encoding="utf-8")
        self.write_plan(plan({"id": "hook", "start": 0, "end": 2.5, "clip": str(self.dir / "a.mp4"),
                              "clip_in": 0.5, "role": "hook"},
                             {"start": 2.5, "end": 4.5, "clip": str(self.dir / "b.mov"), "clip_in": 1, "zoom": 1.1},
                             {"start": 4.5, "end": 6.0, "clip": str(self.dir / "a.mp4"), "clip_in": 2}))

    def tearDown(self):
        self.tmp.cleanup()

    def write_plan(self, montage):
        (self.dir / "montage.json").write_text(json.dumps(montage), encoding="utf-8")

    def approve(self, voice="voice.m4a"):
        with contextlib.redirect_stdout(io.StringIO()):
            vt.command_approve(Namespace(source=str(self.dir / voice), subtitles=str(self.dir / "subs.json"),
                                         approval=str(self.dir / "approval.json"), no_subtitles=False,
                                         confirm_user_approval=True))

    def assemble(self, voice="voice.m4a", **flags):
        args = Namespace(voice=str(self.dir / voice), montage=str(self.dir / "montage.json"),
                         subtitles=str(self.dir / "subs.json"), approval=str(self.dir / "approval.json"),
                         output=str(self.dir / "assembled.mp4"),
                         derived_approval=str(self.dir / "assembled-approval.json"),
                         confirm_montage_approval=flags.get("montage", True), confirm_rights=flags.get("rights", True))
        with contextlib.redirect_stdout(io.StringIO()):
            vt.command_assemble_voiceover(args)

    def test_refuses_without_subtitle_approval(self):
        with self.assertRaisesRegex(vt.ToolkitError, "Hard Render Lock"):
            self.assemble()
        self.assertFalse((self.dir / "assembled.mp4").exists())

    def test_refuses_after_subtitles_change(self):
        self.approve()
        (self.dir / "subs.json").write_text(json.dumps({"version": 1, "segments": [
            {"start": 0.3, "end": 2.5, "text": "інший текст"}]}), encoding="utf-8")
        with self.assertRaisesRegex(vt.ToolkitError, "changed"):
            self.assemble()

    def test_refuses_without_montage_approval_or_rights(self):
        self.approve()
        with self.assertRaisesRegex(vt.ToolkitError, "E_MONTAGE_NOT_APPROVED"):
            self.assemble(montage=False)
        with self.assertRaisesRegex(vt.ToolkitError, "E_RIGHTS_NOT_CONFIRMED"):
            self.assemble(rights=False)
        self.assertFalse((self.dir / "assembled.mp4").exists())

    def test_voiceover_assembly_then_render(self):
        self.approve()
        self.assemble()
        assembled = self.dir / "assembled.mp4"
        info = vt.probe_video(assembled)
        self.assertEqual((info["video"]["width"], info["video"]["height"]), (1080, 1920))
        self.assertAlmostEqual(info["duration_seconds"], 6.0, delta=0.1)
        self.assertAlmostEqual(mean_db(assembled), mean_db(self.dir / "voice.m4a"), delta=0.5)
        (self.dir / "plan.json").write_text(json.dumps({"version": 1, "titles": [
            {"start": 0, "end": 2.5, "text": "ХУК\nДРУГИЙ РЯДОК", "y": 700, "font_size": 76}]}), encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            vt.command_render(Namespace(input=str(assembled), plan=str(self.dir / "plan.json"),
                                        subtitles=str(self.dir / "subs.json"),
                                        approval=str(self.dir / "assembled-approval.json"),
                                        output=str(self.dir / "final.mp4"), config=None, assets=None,
                                        overlay_approval=None))
        final = vt.probe_video(self.dir / "final.mp4")
        self.assertAlmostEqual(final["duration_seconds"], 6.0, delta=0.1)

    def test_render_rejects_original_approval_for_assembled_file(self):
        self.approve()
        self.assemble()
        (self.dir / "plan.json").write_text(json.dumps({"version": 1}), encoding="utf-8")
        with self.assertRaisesRegex(vt.ToolkitError, "different source"):
            vt.command_render(Namespace(input=str(self.dir / "assembled.mp4"), plan=str(self.dir / "plan.json"),
                                        subtitles=str(self.dir / "subs.json"),
                                        approval=str(self.dir / "approval.json"),
                                        output=str(self.dir / "final.mp4"), config=None, assets=None,
                                        overlay_approval=None))

    def test_transitions_keep_duration_and_voice(self):
        self.write_plan(plan({"start": 0, "end": 2.5, "clip": str(self.dir / "a.mp4"), "clip_in": 0.5},
                             {"start": 2.5, "end": 4.5, "clip": str(self.dir / "b.mov"), "clip_in": 1,
                              "transition": {"type": "flash_white", "duration": 0.3}},
                             {"start": 4.5, "end": 6.0, "clip": str(self.dir / "a.mp4"), "clip_in": 2,
                              "transition": "slide_left"}, transition="crossfade"))
        self.approve()
        self.assemble()
        assembled = self.dir / "assembled.mp4"
        self.assertAlmostEqual(vt.probe_video(assembled)["duration_seconds"], 6.0, delta=0.1)
        self.assertAlmostEqual(mean_db(assembled), mean_db(self.dir / "voice.m4a"), delta=0.5)

    def test_expert_video_with_hook_keeps_sync(self):
        lavfi("-f", "lavfi", "-i", "color=c=blue:s=1080x1920:r=30:d=6", "-f", "lavfi", "-i",
              "sine=frequency=500:duration=6", "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p",
              "-c:a", "aac", str(self.dir / "expert.mp4"))
        self.write_plan(plan({"start": 0, "end": 2.5, "clip": str(self.dir / "a.mp4"), "role": "hook"},
                             {"start": 2.5, "end": 6, "clip": "VOICE", "clip_in": 2.5}, mode="expert"))
        self.approve("expert.mp4")
        self.assemble("expert.mp4")
        info = vt.probe_video(self.dir / "assembled.mp4")
        self.assertAlmostEqual(info["duration_seconds"], 6.0, delta=0.1)
        self.assertAlmostEqual(mean_db(self.dir / "assembled.mp4"), mean_db(self.dir / "expert.mp4"), delta=0.5)


if __name__ == "__main__":
    unittest.main()
