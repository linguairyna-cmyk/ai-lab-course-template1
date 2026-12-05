"""Phase 3 tests: user media import, validation, manifest, trim, cleanup, link check.

All media is synthetic and generated on the fly with FFmpeg. Nothing touches the network.
"""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TOOLKIT = Path(__file__).resolve().parents[1]
SCRIPTS = TOOLKIT / "scripts"
sys.path.insert(0, str(SCRIPTS))
import media_assets as ma  # noqa: E402
from media_errors import MediaError  # noqa: E402

HAVE_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def ff(*args):
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args], check=True)


def probe(path, entries="format=duration:stream=codec_type,duration,start_time"):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", entries, "-of", "json", str(path)],
                         check=True, capture_output=True, text=True).stdout
    return json.loads(out)


TRANSPARENT_SRC = "color=c=yellow:s=60x60:r=10:d=1,format=rgba,pad=120:120:30:30:color=black@0"


@unittest.skipUnless(HAVE_FFMPEG, "FFmpeg is required")
class MediaTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._fixtures = tempfile.TemporaryDirectory(prefix="media-fixtures-")
        f = Path(cls._fixtures.name)
        cls.f = f
        ff("-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=2", "-f", "lavfi", "-i", "sine=frequency=440:d=2",
           "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(f / "clip.mp4"))
        ff("-i", str(f / "clip.mp4"), "-c", "copy", str(f / "clip.mov"))
        ff("-f", "lavfi", "-i", TRANSPARENT_SRC, "-c:v", "libvpx-vp9", "-pix_fmt", "yuva420p", "-auto-alt-ref", "0",
           str(f / "alpha.webm"))
        ff("-f", "lavfi", "-i", "testsrc2=s=160x120:r=10:d=1", "-c:v", "libvpx-vp9", str(f / "opaque.webm"))
        ff("-f", "lavfi", "-i", TRANSPARENT_SRC, "-filter_complex",
           "split[a][b];[a]palettegen=reserve_transparent=1[p];[b][p]paletteuse=alpha_threshold=128", str(f / "transparent.gif"))
        ff("-f", "lavfi", "-i", "testsrc2=s=120x90:r=10:d=1", "-filter_complex",
           "split[a][b];[a]palettegen=reserve_transparent=0[p];[b][p]paletteuse", "-gifflags", "-transdiff",
           str(f / "opaque.gif"))
        for colour in ("red", "green", "blue"):
            ff("-f", "lavfi", "-i", f"color=c={colour}:s=64x64:d=0.1", "-frames:v", "1", str(f / f"{colour}.png"))
        (f / "list.txt").write_text("file red.png\nduration 0.2\nfile green.png\nduration 1.0\nfile blue.png\n"
                                    "duration 0.3\nfile blue.png\n")
        ff("-f", "concat", "-i", str(f / "list.txt"), "-vf", "split[a][b];[a]palettegen[p];[b][p]paletteuse",
           "-fps_mode", "vfr", str(f / "variable.gif"))
        ff("-i", str(f / "red.png"), str(f / "single.gif"))
        ff("-f", "lavfi", "-i", TRANSPARENT_SRC, "-frames:v", "1", str(f / "alpha.png"))
        ff("-f", "lavfi", "-i", "color=c=red:s=64x64:d=0.1", "-frames:v", "1", str(f / "photo.jpg"))
        ff("-f", "lavfi", "-i", "color=c=red:s=8x8:d=0.1", "-frames:v", "1", str(f / "tiny.png"))
        ff("-f", "lavfi", "-i", "color=c=red:s=4200x20:d=0.1", "-frames:v", "1", str(f / "wide.png"))
        ff("-f", "lavfi", "-i", "testsrc2=s=64x64:r=240:d=0.5", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(f / "fast.mp4"))
        ff("-f", "lavfi", "-i", "testsrc2=s=64x64:r=10:d=1", "-c:v", "libx264", str(f / "clip.mkv"))
        ff("-f", "lavfi", "-i", TRANSPARENT_SRC, "-c:v", "libwebp_anim", "-loop", "0", str(f / "anim.webp"))
        ff("-f", "lavfi", "-i", "sine=d=1", "-c:a", "aac", "-f", "mp4", str(f / "audio_only.mp4"))
        ff("-f", "lavfi", "-i", "testsrc2=s=64x64:r=10:d=1", "-f", "lavfi", "-i", "testsrc=s=64x64:r=10:d=1",
           "-map", "0:v", "-map", "1:v", "-c:v", "libx264", str(f / "two_video.mp4"))
        ff("-f", "lavfi", "-i", "testsrc2=s=64x64:r=10:d=1", "-c:v", "mjpeg", str(f / "mjpeg.mov"))
        ff("-f", "lavfi", "-i", "testsrc2=s=64x64:r=100/9:d=2", "-filter_complex",
           "split[a][b];[a]palettegen[p];[b][p]paletteuse", str(f / "slow.gif"))  # 9 cs per frame
        # A/V sync fixture: black video with one white frame and a click at exactly t = 1.2 s
        ff("-f", "lavfi", "-i", "color=c=black:s=64x64:r=25:d=3,drawbox=c=white:t=fill:enable='between(t,1.2,1.239)'",
           "-f", "lavfi", "-i", "aevalsrc='if(between(t,1.2,1.21),0.8*sin(2*PI*1000*t),0)':s=48000:d=3",
           "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-shortest", str(f / "flash.mp4"))
        ff("-i", str(f / "flash.mp4"), "-c:v", "libvpx", "-b:v", "1M", "-c:a", "libvorbis", str(f / "flash.webm"))
        data = (f / "transparent.gif").read_bytes()
        (f / "truncated.gif").write_bytes(data[: len(data) // 2])
        bad_block = bytearray(data)
        bad_block[-1] = 0x99  # replace trailer with an unknown block marker
        (f / "badblock.gif").write_bytes(bytes(bad_block) + b"\x00")
        huge = bytearray(data)
        huge[6:10] = (65000).to_bytes(2, "little") + (65000).to_bytes(2, "little")
        (f / "huge_header.gif").write_bytes(bytes(huge))
        clip = (f / "clip.mp4").read_bytes()
        (f / "truncated.mp4").write_bytes(clip[: len(clip) // 3])
        corrupted = bytearray(clip)
        middle = len(corrupted) // 2
        corrupted[middle:middle + 4000] = os.urandom(4000)
        (f / "corrupted.mp4").write_bytes(bytes(corrupted))
        (f / "random.gif").write_bytes(os.urandom(2048))
        (f / "notes.gif").write_text("this is plain text pretending to be a GIF")
        (f / "empty.gif").write_bytes(b"")
        shutil.copy(f / "red.png", f / "png_as.gif")
        shutil.copy(f / "clip.mp4", f / "mp4_as.webm")
        shutil.copy(f / "transparent.gif", f / "noext")

    @classmethod
    def tearDownClass(cls):
        cls._fixtures.cleanup()

    def setUp(self):
        self._store = tempfile.TemporaryDirectory(prefix="media-store-")
        self.store = Path(self._store.name) / "assets"
        self.manifest = self.store / "manifest.json"

    def tearDown(self):
        self._store.cleanup()

    def imp(self, name, **kwargs):
        return ma.import_file(self.f / name, self.manifest, **kwargs)

    def assert_code(self, code, func, *args, **kwargs):
        with self.assertRaises(MediaError) as ctx:
            func(*args, **kwargs)
        self.assertEqual(ctx.exception.code, code, ctx.exception.message)
        return ctx.exception

    def assert_rejected(self, code, name, **kwargs):
        before = sorted(p.name for p in self.store.iterdir()) if self.store.exists() else []
        self.assert_code(code, self.imp, name, **kwargs)
        after = sorted(p.name for p in self.store.iterdir()) if self.store.exists() else []
        self.assertEqual(after, before, "a rejected import must leave the store unchanged")


class ImportTests(MediaTestCase):
    def test_mp4_metadata(self):
        entry, duplicate = self.imp("clip.mp4")
        self.assertFalse(duplicate)
        self.assertEqual((entry["media_type"], entry["container"], entry["codec"]), ("video", "mp4", "h264"))
        self.assertEqual((entry["width"], entry["height"], entry["fps"]), (320, 180, 25.0))
        self.assertAlmostEqual(entry["duration_seconds"], 2.0, delta=0.05)
        self.assertTrue(entry["has_audio"])
        self.assertFalse(entry["has_alpha"])

    def test_mov_webm_png_jpeg(self):
        expected = {"clip.mov": ("video", "mov", False), "alpha.webm": ("video", "webm", True),
                    "opaque.webm": ("video", "webm", False), "alpha.png": ("image", "png", True),
                    "red.png": ("image", "png", False), "photo.jpg": ("image", "jpeg", False)}
        for name, (media_type, container, alpha) in expected.items():
            with self.subTest(name=name):
                entry, _ = self.imp(name)
                self.assertEqual((entry["media_type"], entry["container"], entry["has_alpha"]), (media_type, container, alpha))
                if media_type == "image":
                    self.assertIsNone(entry["duration_seconds"])
                    self.assertIsNone(entry["fps"])

    def test_gif_metadata_transparency_and_variable_delays(self):
        transparent, _ = self.imp("transparent.gif")
        self.assertEqual((transparent["media_type"], transparent["frame_count"]), ("gif", 10))
        self.assertTrue(transparent["has_alpha"])
        opaque, _ = self.imp("opaque.gif")
        self.assertFalse(opaque["has_alpha"])
        variable, _ = self.imp("variable.gif")
        self.assertAlmostEqual(variable["duration_seconds"], 1.56, delta=0.05)
        self.assertEqual(variable["frame_count"], 4)

    def test_single_frame_gif_is_an_image(self):
        entry, _ = self.imp("single.gif")
        self.assertEqual(entry["media_type"], "image")
        self.assertIsNone(entry["duration_seconds"])

    def test_manifest_entry_contract_and_hash(self):
        entry, _ = self.imp("clip.mp4", source_url="https://example.com/page?utm=1#x", attribution="Me\x07 ")
        manifest = json.loads(self.manifest.read_text(encoding="utf-8"))
        self.assertEqual(manifest["version"], 1)
        self.assertEqual(manifest["assets"], [entry])
        path = self.store / entry["file"]
        self.assertEqual(ma.file_sha256(path), entry["sha256"])
        self.assertEqual(entry["asset_id"], "ast_" + entry["sha256"][:12])
        self.assertRegex(entry["file"], r"^ast_[0-9a-f]{12}\.mp4$")
        self.assertEqual(entry["provider"], "user_upload")
        self.assertEqual(entry["original_filename_sanitized"], "clip.mp4")
        self.assertEqual(entry["source_page_url"], "https://example.com/page")
        self.assertEqual(entry["attribution"], "Me")
        self.assertEqual(entry["license_status"], "unknown")
        self.assertIsNone(entry["rights_confirmed_at"])
        for key in ("width", "height", "duration_seconds", "fps", "frame_count", "size_bytes", "has_alpha",
                    "has_audio", "codec", "container", "pix_fmt", "imported_at", "parent_asset_id", "trim", "status"):
            self.assertIn(key, entry)
        self.assertNotIn(str(self.f), json.dumps(manifest))  # no absolute source paths recorded

    def test_manifest_entries_have_schema_required_fields(self):
        schema = json.loads((TOOLKIT / "schemas" / "media-manifest.schema.json").read_text(encoding="utf-8"))
        item = schema["properties"]["assets"]["items"]
        for name in ("clip.mp4", "transparent.gif", "red.png", "alpha.webm"):
            entry, _ = self.imp(name)
            with self.subTest(name=name):
                for key in item["required"]:
                    self.assertIn(key, entry)
                self.assertIn(entry["container"], item["properties"]["container"]["enum"])
                self.assertIn(entry["media_type"], item["properties"]["media_type"]["enum"])

    def test_original_is_untouched_and_files_are_private(self):
        before = ma.file_sha256(self.f / "clip.mp4")
        entry, _ = self.imp("clip.mp4")
        self.assertEqual(ma.file_sha256(self.f / "clip.mp4"), before)
        self.assertTrue((self.f / "clip.mp4").exists())
        self.assertEqual(os.stat(self.store / entry["file"]).st_mode & 0o777, 0o600)
        self.assertEqual(os.stat(self.store).st_mode & 0o777, 0o700)

    def test_duplicate_import_is_idempotent(self):
        first, dup1 = self.imp("clip.mp4")
        shutil.copy(self.f / "clip.mp4", self.f / "same_content_other_name.mp4")
        second, dup2 = self.imp("same_content_other_name.mp4")
        self.assertFalse(dup1)
        self.assertTrue(dup2)
        self.assertEqual(first["asset_id"], second["asset_id"])
        manifest = json.loads(self.manifest.read_text(encoding="utf-8"))
        self.assertEqual(len(manifest["assets"]), 1)
        self.assertEqual(sorted(p.name for p in self.store.iterdir()), sorted([first["file"], "manifest.json"]))

    def test_rights(self):
        confirmed, _ = self.imp("clip.mp4", confirm_rights=True)
        self.assertEqual(confirmed["license_status"], "user_confirmed")
        self.assertIsNotNone(confirmed["rights_confirmed_at"])
        self.assert_rejected(ma.E_RIGHTS_NOT_CONFIRMED, "photo.jpg", license_status="restricted")
        restricted, _ = self.imp("photo.jpg", license_status="restricted", confirm_rights=True)
        self.assertEqual(restricted["license_status"], "restricted")
        self.assert_code(ma.E_SCHEMA, self.imp, "red.png", license_status="verified")

    def test_only_user_upload_provider(self):
        self.assert_code(ma.E_SCHEMA, self.imp, "clip.mp4", provider="giphy")

    def test_source_url_must_be_https(self):
        for url in ("http://example.com/x", "file:///etc/passwd", "https://user:pw@example.com/x", "javascript:alert(1)"):
            with self.subTest(url=url):
                self.assert_code(ma.E_SCHEMA, self.imp, "clip.mp4", source_url=url)


class RejectionTests(MediaTestCase):
    def test_unsupported_formats(self):
        for name in ("random.gif", "notes.gif", "clip.mkv", "anim.webp"):
            with self.subTest(name=name):
                self.assert_rejected(ma.E_UNSUPPORTED_FORMAT, name)

    def test_extension_mismatch(self):
        for name in ("png_as.gif", "mp4_as.webm", "noext"):
            with self.subTest(name=name):
                self.assert_rejected(ma.E_FORMAT_MISMATCH, name)

    def test_corrupted_and_malformed(self):
        for name in ("empty.gif", "truncated.gif", "badblock.gif", "truncated.mp4", "corrupted.mp4", "audio_only.mp4"):
            with self.subTest(name=name):
                self.assert_rejected(ma.E_CORRUPT_MEDIA, name)

    def test_unsupported_stream_layouts_and_codecs(self):
        for name in ("two_video.mp4", "mjpeg.mov"):
            with self.subTest(name=name):
                self.assert_rejected(ma.E_UNSUPPORTED_FORMAT, name)

    def test_dimension_limits_including_gif_header_bomb(self):
        for name in ("tiny.png", "wide.png", "huge_header.gif"):
            with self.subTest(name=name):
                self.assert_rejected(ma.E_DIMENSIONS_LIMIT, name)

    def test_frame_rate_limit(self):
        self.assert_rejected(ma.E_FRAME_RATE_LIMIT, "fast.mp4")

    def test_gif_frame_count_limit(self):
        with mock.patch.dict(ma.LIMITS, {"max_gif_frames": 5}):
            self.assert_rejected(ma.E_FRAME_RATE_LIMIT, "transparent.gif")

    def test_oversized_file(self):
        with mock.patch.dict(ma.LIMITS, {"max_size_bytes": 1000}):
            self.assert_rejected(ma.E_FILE_TOO_LARGE, "clip.mp4")

    def test_duration_limit(self):
        with mock.patch.dict(ma.LIMITS, {"max_duration_seconds": 1.0}):
            self.assert_rejected(ma.E_DURATION_LIMIT, "clip.mp4")

    def test_failed_import_leaves_no_partial_files_and_keeps_manifest(self):
        self.imp("clip.mp4")
        before = self.manifest.read_text(encoding="utf-8")
        self.assert_rejected(ma.E_CORRUPT_MEDIA, "corrupted.mp4")
        self.assertEqual(self.manifest.read_text(encoding="utf-8"), before)
        self.assertFalse([p for p in self.store.iterdir() if p.name.endswith(".part")])


class SecurityTests(MediaTestCase):
    def test_symlink_and_non_regular_inputs(self):
        link = Path(self._store.name) / "link.mp4"
        link.symlink_to(self.f / "clip.mp4")
        self.assert_code(ma.E_PATH_UNSAFE, ma.import_file, link, self.manifest)
        self.assert_code(ma.E_PATH_UNSAFE, ma.import_file, self.f, self.manifest)
        self.assert_code(ma.E_INPUT_NOT_FOUND, ma.import_file, self.f / "missing.mp4", self.manifest)

    def test_cannot_import_a_file_from_the_store(self):
        entry, _ = self.imp("clip.mp4")
        self.assert_code(ma.E_PATH_UNSAFE, ma.import_file, self.store / entry["file"], self.manifest)

    def test_store_and_manifest_must_not_be_symlinks(self):
        real = Path(self._store.name) / "real"
        real.mkdir()
        linked_store = Path(self._store.name) / "linked"
        linked_store.symlink_to(real, target_is_directory=True)
        self.assert_code(ma.E_PATH_UNSAFE, ma.import_file, self.f / "clip.mp4", linked_store / "manifest.json")
        self.store.mkdir(parents=True)
        target = Path(self._store.name) / "elsewhere.json"
        target.write_text(json.dumps(ma.empty_manifest()))
        self.manifest.symlink_to(target)
        self.assert_code(ma.E_PATH_UNSAFE, self.imp, "clip.mp4")

    def test_manifest_entries_cannot_escape_the_store(self):
        entry, _ = self.imp("clip.mp4")
        for bad in ("../outside.mp4", "/etc/passwd", "ast_000000000000.mp4/../../x", "sub/ast_aaaaaaaaaaaa.mp4",
                    "ast_aaaaaaaaaaaa.exe"):
            with self.subTest(file=bad):
                data = json.loads(self.manifest.read_text(encoding="utf-8"))
                data["assets"][0]["file"] = bad
                self.manifest.write_text(json.dumps(data))
                self.assert_code(ma.E_PATH_UNSAFE, ma.verified_asset, self.manifest, entry["asset_id"])
        data["assets"][0]["file"] = "ast_aaaaaaaaaaaa.mp4"  # valid pattern but not this asset's id
        self.manifest.write_text(json.dumps(data))
        self.assert_code(ma.E_PATH_UNSAFE, ma.load_manifest, self.manifest)

    def test_asset_file_replaced_by_symlink_is_refused(self):
        entry, _ = self.imp("clip.mp4")
        path = self.store / entry["file"]
        path.unlink()
        path.symlink_to(self.f / "clip.mp4")
        self.assert_code(ma.E_PATH_UNSAFE, ma.verified_asset, self.manifest, entry["asset_id"])

    def test_invalid_asset_ids(self):
        self.imp("clip.mp4")
        for bad in ("../x", "ast_XYZ", "", "ast_000000000000"):
            with self.subTest(asset=bad):
                self.assert_code(ma.E_UNKNOWN_ASSET, ma.verified_asset, self.manifest, bad)

    def test_malformed_manifest(self):
        self.store.mkdir(parents=True)
        for content in ("{broken", json.dumps({"version": 2, "assets": []}), json.dumps({"version": 1})):
            with self.subTest(content=content[:20]):
                self.manifest.write_text(content)
                self.assert_code(ma.E_SCHEMA, self.imp, "clip.mp4")

    def test_duplicate_ids_in_manifest(self):
        entry, _ = self.imp("clip.mp4")
        data = json.loads(self.manifest.read_text(encoding="utf-8"))
        data["assets"].append(dict(entry))
        self.manifest.write_text(json.dumps(data))
        self.assert_code(ma.E_SCHEMA, ma.load_manifest, self.manifest)

    def test_store_inside_git_repo_must_be_ignored(self):
        if not shutil.which("git"):
            self.skipTest("git not installed")
        repo = Path(self._store.name) / "repo"
        repo.mkdir()
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        self.assert_code(ma.E_PATH_UNSAFE, ma.import_file, self.f / "clip.mp4", repo / "media" / "manifest.json")
        (repo / ".gitignore").write_text("job/\n")
        entry, _ = ma.import_file(self.f / "clip.mp4", repo / "job" / "assets" / "manifest.json")
        self.assertTrue((repo / "job" / "assets" / entry["file"]).is_file())

    def test_real_toolkit_job_store_is_git_ignored(self):
        if not shutil.which("git"):
            self.skipTest("git not installed")
        result = subprocess.run(["git", "-C", str(TOOLKIT), "check-ignore", "-q",
                                 str(TOOLKIT / "job" / "assets" / "ast_000000000000.gif")])
        self.assertEqual(result.returncode, 0)

    def test_filename_sanitising(self):
        self.assertEqual(ma.sanitize_filename("../../etc/passwd"), "passwd")
        self.assertEqual(ma.sanitize_filename("my clip\x00\n(1).mp4"), "my_clip_1_.mp4")
        self.assertEqual(ma.sanitize_filename("...."), "file")
        self.assertEqual(len(ma.sanitize_filename("a" * 300 + ".gif")), 100)
        self.assertEqual(ma.sanitize_filename("реакція.gif"), "реакція.gif")


class VerifyTests(MediaTestCase):
    def test_tampered_or_missing_files_are_detected(self):
        entry, _ = self.imp("clip.mp4")
        found, path = ma.verified_asset(self.manifest, entry["asset_id"])
        self.assertEqual(found["asset_id"], entry["asset_id"])
        with path.open("ab") as handle:
            handle.write(b"x")
        self.assert_code(ma.E_ASSET_CHANGED, ma.verified_asset, self.manifest, entry["asset_id"])
        self.assertFalse(ma.list_assets(self.manifest, verify=True)["assets"][0]["verified"])
        path.unlink()
        self.assert_code(ma.E_INPUT_NOT_FOUND, ma.verified_asset, self.manifest, entry["asset_id"])


class TrimTests(MediaTestCase):
    def test_mp4_trim_is_frame_accurate_and_in_sync(self):
        source, _ = self.imp("clip.mp4")
        trimmed, duplicate = ma.trim_asset(self.manifest, source["asset_id"], 0.5, 1.5)
        self.assertFalse(duplicate)
        frame = 1 / 25
        self.assertEqual((trimmed["trim"]["effective_start"], trimmed["trim"]["effective_end"]), (0.48, 1.52))
        self.assertAlmostEqual(trimmed["duration_seconds"], 1.04, delta=0.001)  # whole frames covering [0.5, 1.5)
        self.assertEqual(trimmed["parent_asset_id"], source["asset_id"])
        self.assertEqual(trimmed["trim"]["start"], 0.5)
        self.assertEqual(trimmed["trim"]["end"], 1.5)
        self.assertEqual(trimmed["license_status"], source["license_status"])
        info = probe(self.store / trimmed["file"])
        video = next(s for s in info["streams"] if s["codec_type"] == "video")
        audio = next(s for s in info["streams"] if s["codec_type"] == "audio")
        self.assertAlmostEqual(float(video["duration"]), 1.04, delta=0.001)
        self.assertAlmostEqual(float(audio["duration"]), float(video["duration"]), delta=frame)
        self.assertAlmostEqual(float(audio["start_time"]), float(video["start_time"]), delta=frame)
        self.assertEqual(ma.file_sha256(self.store / source["file"]), source["sha256"])  # parent unchanged

    def test_plan_trim_semantics(self):
        times = [round(0.09 * i, 2) for i in range(44)]
        plan = ma.plan_trim(times, 0.5, 1.5, gif=True)
        self.assertEqual((plan["first_frame_time"], plan["effective_start"], plan["effective_end"]), (0.45, 0.5, 1.5))
        self.assertEqual(plan["frames"], 12)  # 0.45 ... 1.44: the frame visible at 1.49 is kept
        self.assertEqual(plan["gif_delays_cs"], [4] + [9] * 10 + [6])
        snapped = ma.plan_trim(times, 0.44, 1.45, gif=True)  # each boundary is 1 cs from a frame boundary
        self.assertEqual((snapped["effective_start"], snapped["effective_end"]), (0.45, 1.44))
        self.assertTrue(all(d >= 2 for d in snapped["gif_delays_cs"]))
        video = ma.plan_trim([i / 25 for i in range(75)], 0.5, 1.5, gif=False, source_duration=3.0)
        self.assertEqual((video["effective_start"], video["effective_end"], video["frames"]), (0.48, 1.52, 26))
        exact = ma.plan_trim([i / 25 for i in range(75)], 0.48, 1.52, gif=False, source_duration=3.0)
        self.assertEqual((exact["effective_start"], exact["effective_end"]), (0.48, 1.52))
        to_end = ma.plan_trim([i / 25 for i in range(75)], 2.5, 3.0, gif=False, source_duration=3.0)
        self.assertEqual(to_end["effective_end"], 3.0)
        with self.assertRaises(MediaError):
            ma.plan_trim(times, 0.45, 0.46, gif=True)

    def _gray(self, path):
        raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-vf", "format=rgba,scale=32:32,format=gray",
                              "-fps_mode", "passthrough", "-f", "rawvideo", "-"], capture_output=True, check=True).stdout
        return [raw[i:i + 1024] for i in range(0, len(raw), 1024)]

    def _times(self, path):
        out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                              "packet=pts_time,duration_time", "-of", "csv=p=0", str(path)],
                             capture_output=True, text=True, check=True).stdout
        return [tuple(float(x) for x in line.split(",")[:2]) for line in out.split()]

    def test_slow_gif_trim_shows_exactly_the_requested_range(self):
        source, _ = self.imp("slow.gif")
        trimmed, _ = ma.trim_asset(self.manifest, source["asset_id"], 0.5, 1.5)
        path = self.store / trimmed["file"]
        times = self._times(path)
        self.assertAlmostEqual(sum(d for _, d in times), 1.0, delta=0.011)
        self.assertAlmostEqual(times[0][1], 0.04, delta=0.011)   # frame from 0.45 shown 0.50 -> 0.54
        self.assertAlmostEqual(times[-1][1], 0.06, delta=0.011)  # frame from 1.44 shown 1.44 -> 1.50
        src, out = self._gray(self.store / source["file"]), self._gray(path)
        self.assertEqual(len(out), 12)
        for k, frame in enumerate(out):
            expected = src[5 + k]  # source frame index 5 starts at 0.45
            mse = sum((a - b) ** 2 for a, b in zip(frame, expected)) / len(frame)
            self.assertLess(mse, 20, f"trimmed frame {k} does not match source frame {5 + k}")

    def test_variable_delay_gif_trim(self):
        source, _ = self.imp("variable.gif")  # red 0-0.2, green 0.2-1.2, blue 1.2-1.5+
        trimmed, _ = ma.trim_asset(self.manifest, source["asset_id"], 0.1, 0.5)
        times = self._times(self.store / trimmed["file"])
        self.assertEqual([round(d, 2) for _, d in times], [0.1, 0.3])
        colours = [tuple(bytes(f[:1])) for f in self._gray(self.store / trimmed["file"])]
        self.assertEqual(len(colours), 2)
        self.assertNotEqual(colours[0], colours[1])  # red frame then green frame

    def test_mp4_trim_keeps_flash_and_click_in_sync(self):
        self._flash_click("flash.mp4")

    def test_webm_trim_keeps_flash_and_click_in_sync(self):
        self._flash_click("flash.webm")

    def _flash_click(self, name):
        source, _ = self.imp(name)
        trimmed, _ = ma.trim_asset(self.manifest, source["asset_id"], 0.5, 2.0)
        path = self.store / trimmed["file"]
        frames = self._gray(path)
        times = [t for t, _ in self._times(path)]
        flash = times[max(range(len(frames)), key=lambda i: sum(frames[i]))]
        raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", "48000",
                              "-f", "s16le", "-"], capture_output=True, check=True).stdout
        samples = memoryview(raw).cast("h")
        click = next(i for i, v in enumerate(samples) if abs(v) > 8000) / 48000
        offset = trimmed["trim"]["effective_start"]
        self.assertAlmostEqual(flash, 1.2 - offset, delta=0.041)  # event at 1.2 s in the source
        self.assertAlmostEqual(click, 1.2 - offset, delta=0.041)
        self.assertLess(abs(flash - click), 1 / 25 + 0.005, f"A/V offset {abs(flash - click) * 1000:.0f} ms")

    def test_gif_trim(self):
        source, _ = self.imp("transparent.gif")
        trimmed, _ = ma.trim_asset(self.manifest, source["asset_id"], 0.2, 0.7)
        self.assertEqual(trimmed["media_type"], "gif")
        self.assertAlmostEqual(trimmed["duration_seconds"], 0.5, delta=0.1)
        self.assertTrue(trimmed["has_alpha"])

    def test_webm_alpha_trim_keeps_alpha(self):
        source, _ = self.imp("alpha.webm")
        trimmed, _ = ma.trim_asset(self.manifest, source["asset_id"], 0.0, 0.5)
        self.assertEqual(trimmed["container"], "webm")
        self.assertTrue(trimmed["has_alpha"])
        self.assertAlmostEqual(trimmed["duration_seconds"], 0.5, delta=0.1)

    def test_trim_is_deterministic(self):
        source, _ = self.imp("clip.mp4")
        first, _ = ma.trim_asset(self.manifest, source["asset_id"], 0.5, 1.0)
        second, duplicate = ma.trim_asset(self.manifest, source["asset_id"], 0.5, 1.0)
        self.assertEqual(first["sha256"], second["sha256"])
        self.assertTrue(duplicate)

    def test_invalid_ranges(self):
        source, _ = self.imp("clip.mp4")
        for start, end in ((-0.1, 1.0), (1.0, 1.0), (1.5, 1.0), (0.0, 2.5), (0.0, 0.01)):
            with self.subTest(start=start, end=end):
                self.assert_code(ma.E_TIMELINE_RANGE, ma.trim_asset, self.manifest, source["asset_id"], start, end)

    def test_images_cannot_be_trimmed_and_unknown_assets(self):
        image, _ = self.imp("red.png")
        self.assert_code(ma.E_SCHEMA, ma.trim_asset, self.manifest, image["asset_id"], 0, 1)
        self.assert_code(ma.E_UNKNOWN_ASSET, ma.trim_asset, self.manifest, "ast_000000000000", 0, 1)

    def test_trim_refuses_a_tampered_source(self):
        source, _ = self.imp("clip.mp4")
        with (self.store / source["file"]).open("ab") as handle:
            handle.write(b"x")
        self.assert_code(ma.E_ASSET_CHANGED, ma.trim_asset, self.manifest, source["asset_id"], 0.5, 1.0)
        self.assertFalse([p for p in self.store.iterdir() if p.name.endswith(".part")])


class CleanupTests(MediaTestCase):
    def setUp(self):
        super().setUp()
        self.a, _ = self.imp("clip.mp4")
        self.b, _ = self.imp("transparent.gif")
        (self.store / "notes.txt").write_text("not an asset")
        (self.store / "source.mp4").write_bytes((self.f / "clip.mp4").read_bytes())
        (self.store / ".import-left.part").write_bytes(b"x")

    def files(self):
        return sorted(p.name for p in self.store.iterdir())

    def test_dry_run_deletes_nothing(self):
        before = self.files()
        plan = ma.cleanup_assets(self.manifest, all_assets=True)
        self.assertTrue(plan["dry_run"])
        self.assertEqual(self.files(), before)
        self.assertIn(self.a["file"], plan["would_delete"])

    def test_selected_asset_only(self):
        plan = ma.cleanup_assets(self.manifest, asset_ids=[self.a["asset_id"]], confirm_delete=True)
        self.assertEqual(plan["deleted"], [self.a["file"]])
        self.assertNotIn(self.a["file"], self.files())
        self.assertIn(self.b["file"], self.files())
        self.assert_code(ma.E_UNKNOWN_ASSET, ma.verified_asset, self.manifest, self.a["asset_id"])
        entry = next(e for e in json.loads(self.manifest.read_text())["assets"] if e["asset_id"] == self.a["asset_id"])
        self.assertEqual(entry["status"], "deleted")
        self.assertIn("deleted_at", entry)
        self.assertEqual(entry["sha256"], self.a["sha256"])  # audit metadata kept

    def test_all_removes_assets_and_partials_but_nothing_else(self):
        ma.cleanup_assets(self.manifest, all_assets=True, confirm_delete=True)
        self.assertEqual(self.files(), ["manifest.json", "notes.txt", "source.mp4"])
        self.assertTrue((self.f / "clip.mp4").exists())  # user originals are never touched

    def test_reimport_after_cleanup(self):
        ma.cleanup_assets(self.manifest, asset_ids=[self.a["asset_id"]], confirm_delete=True)
        entry, duplicate = self.imp("clip.mp4")
        self.assertFalse(duplicate)
        self.assertEqual(entry["status"], "active")
        self.assertEqual(len([e for e in json.loads(self.manifest.read_text())["assets"]
                              if e["asset_id"] == entry["asset_id"]]), 1)

    def test_selector_validation(self):
        self.assert_code(ma.E_SCHEMA, ma.cleanup_assets, self.manifest)
        self.assert_code(ma.E_SCHEMA, ma.cleanup_assets, self.manifest, asset_ids=[self.a["asset_id"]], all_assets=True)
        self.assert_code(ma.E_UNKNOWN_ASSET, ma.cleanup_assets, self.manifest, asset_ids=["ast_ffffffffffff"],
                         confirm_delete=True)
        self.assertIn(self.a["file"], self.files())


class LinkCheckTests(unittest.TestCase):
    def test_links_are_classified_and_never_fetched(self):
        cases = {"https://www.youtube.com/watch?v=abc&t=1": ("youtube", "social"),
                 "https://youtu.be/abc": ("youtube", "social"),
                 "https://www.tiktok.com/@u/video/1": ("tiktok", "social"),
                 "https://vm.tiktok.com/x": ("tiktok", "social"),
                 "https://drive.google.com/file/d/abc/view": ("google_drive", "drive"),
                 "https://www.instagram.com/reel/xyz/?igsh=1": ("instagram", "refused"),
                 "https://example.com/a.gif": ("other", "url")}
        with mock.patch.object(socket, "socket", side_effect=AssertionError("network used")), \
                mock.patch.object(socket, "getaddrinfo", side_effect=AssertionError("dns used")):
            for url, (platform, source_type) in cases.items():
                with self.subTest(url=url):
                    result = ma.link_check(url)
                    self.assertEqual(result["platform"], platform)
                    self.assertEqual(result["source_type"], source_type)
                    self.assertFalse(result["editable_file"])
                    self.assertFalse(result["downloaded"])
                    self.assertNotIn("?", result["url"])
                    self.assertNotIn("does not download", result["message"])
                    self.assertEqual(result["supported"], source_type != "refused")
                    if source_type == "refused":
                        self.assertIn("Instagram", result["message"])
                        self.assertIn("Google Drive", result["message"])
                        self.assertIsNone(result["next_step"])
                    else:
                        self.assertEqual(result["next_step"], "asset-add")

    def test_invalid_links(self):
        for url in ("not a url", "ftp://example.com/x", "file:///etc/passwd", "https://", "x" * 3000):
            with self.subTest(url=url[:20]):
                with self.assertRaises(MediaError) as ctx:
                    ma.link_check(url)
                self.assertEqual(ctx.exception.code, ma.E_SCHEMA)


@unittest.skipUnless(HAVE_FFMPEG, "FFmpeg is required")
class CliTests(MediaTestCase):
    def cli(self, *args):
        return subprocess.run([sys.executable, str(SCRIPTS / "video_toolkit.py"), *args], text=True, capture_output=True,
                              env={k: v for k, v in os.environ.items() if k != "GIPHY_API_KEY"})

    def test_import_list_trim_cleanup_cycle(self):
        result = self.cli("asset-import", "--file", str(self.f / "clip.mp4"), "--manifest", str(self.manifest))
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout.split("\nNote:")[0])
        self.assertEqual(data["status"], "IMPORTED")
        self.assertIn("rights are not confirmed", result.stdout)
        asset_id = data["asset"]["asset_id"]
        listed = self.cli("asset-list", "--manifest", str(self.manifest), "--verify")
        self.assertEqual(listed.returncode, 0, listed.stderr)
        trim = self.cli("asset-trim", "--manifest", str(self.manifest), "--asset", asset_id, "--start", "0.5", "--end", "1")
        self.assertEqual(trim.returncode, 0, trim.stderr)
        dry = self.cli("asset-cleanup", "--manifest", str(self.manifest), "--all")
        self.assertEqual(dry.returncode, 0, dry.stderr)
        self.assertIn("Nothing was deleted", dry.stdout)
        done = self.cli("asset-cleanup", "--manifest", str(self.manifest), "--all", "--confirm-delete")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout)["dry_run"], False)

    def test_errors_are_coded(self):
        result = self.cli("asset-import", "--file", str(self.f / "anim.webp"), "--manifest", str(self.manifest))
        self.assertEqual(result.returncode, 2)
        self.assertIn("ERROR: [E_UNSUPPORTED_FORMAT]", result.stderr)
        self.assertNotIn(str(self.f), result.stderr)  # no private paths in messages

    def test_tampered_asset_fails_list_verify(self):
        entry, _ = self.imp("clip.mp4")
        with (self.store / entry["file"]).open("ab") as handle:
            handle.write(b"x")
        result = self.cli("asset-list", "--manifest", str(self.manifest), "--verify")
        self.assertEqual(result.returncode, 2)
        self.assertIn("[E_ASSET_CHANGED]", result.stderr)

    def test_link_check_cli(self):
        result = self.cli("link-check", "--url", "https://www.tiktok.com/@u/video/1")
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual((data["source_type"], data["next_step"]), ("social", "asset-add"))


if __name__ == "__main__":
    unittest.main()
