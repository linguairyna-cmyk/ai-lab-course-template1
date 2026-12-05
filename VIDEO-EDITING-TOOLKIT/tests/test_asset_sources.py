"""Tests for asset_sources.py (`asset-add`): local file, Google Drive, YouTube/TikTok, direct link.

Nothing touches the network: HTTP goes through fake openers, DNS through fake resolvers and
yt-dlp is replaced by a fake YoutubeDL. Media is synthetic and generated with FFmpeg.
"""
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
from email.message import Message
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

TOOLKIT = Path(__file__).resolve().parents[1]
SCRIPTS = TOOLKIT / "scripts"
sys.path.insert(0, str(SCRIPTS))
import asset_sources as src  # noqa: E402
import drive_fetch as df  # noqa: E402
import media_assets as ma  # noqa: E402
import media_providers as mp  # noqa: E402
from media_errors import MediaError  # noqa: E402

HAVE_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
PUBLIC_IP = "93.184.216.34"
FILE_ID = "1AbCdEfGhIjKlMnOpQrStUvWxYz012345"


def ff(*args):
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args], check=True)


class FakeResponse:
    def __init__(self, status=200, body=b"", headers=None, url=None):
        self.status = status
        self.headers = headers or {}
        self._stream = io.BytesIO(body)
        self._url = url

    def read(self, size=-1):
        return self._stream.read(size)

    def close(self):
        pass

    # drive_fetch uses these
    def getcode(self):
        return self.status

    def geturl(self):
        return self._url or "https://drive.usercontent.google.com/download"

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeOpener:
    def __init__(self, routes):
        self.routes = routes  # url -> response factory (or list of them)
        self.urls = []

    def open(self, request, timeout=None):
        url = request.full_url
        self.urls.append(url)
        for prefix, item in self.routes.items():
            if url.startswith(prefix):
                return item() if callable(item) else item
        raise AssertionError(f"unexpected request {url}")


def client(routes, resolver=None):
    opener = FakeOpener(routes)
    return mp.SecureHttpClient(None, opener=opener, resolver=resolver or (lambda h, p: [PUBLIC_IP])), opener


def file_resp(body, ctype, **extra):
    headers = {"Content-Type": ctype, **extra}
    return lambda: FakeResponse(200, body, headers)


def html_resp(page):
    return lambda: FakeResponse(200, page.encode(), {"Content-Type": "text/html; charset=utf-8"})


def redirect(location, status=302):
    return lambda: FakeResponse(status, b"", {"Location": location})


# --------------------------------------------------------------------------- detection


class DetectionTests(unittest.TestCase):
    def test_local_paths(self):
        for value in ("job/clip.mp4", "/tmp/x.gif", "~/Downloads/meme.gif", "C:\\Users\\me\\clip.mov", "clip"):
            with self.subTest(value=value):
                self.assertEqual(src.detect_source(value)["source_type"], "local")

    def test_drive_links(self):
        for value in (f"https://drive.google.com/file/d/{FILE_ID}/view?usp=sharing",
                      f"drive.google.com/open?id={FILE_ID}", f"https://docs.google.com/uc?id={FILE_ID}"):
            with self.subTest(value=value):
                self.assertEqual(src.detect_source(value)["source_type"], "drive")

    def test_youtube_and_tiktok_single_items(self):
        cases = {
            "https://www.youtube.com/watch?v=aqz-KE-bpKQ&list=PL123&t=5": "https://www.youtube.com/watch?v=aqz-KE-bpKQ",
            "youtube.com/watch?v=aqz-KE-bpKQ": "https://www.youtube.com/watch?v=aqz-KE-bpKQ",
            "https://m.youtube.com/shorts/abcDEF12345?si=x": "https://www.youtube.com/shorts/abcDEF12345",
            "https://youtu.be/aqz-KE-bpKQ?si=track": "https://youtu.be/aqz-KE-bpKQ",
            "https://www.tiktok.com/@some.user/video/7715596235788307725?is_from_webapp=1":
                "https://www.tiktok.com/@some.user/video/7715596235788307725",
            "https://vm.tiktok.com/ZMabc123/": "https://vm.tiktok.com/ZMabc123/",
        }
        for value, canonical in cases.items():
            with self.subTest(value=value):
                result = src.detect_source(value)
                self.assertEqual(result["source_type"], "social")
                self.assertEqual(result["url"], canonical)

    def test_playlists_channels_profiles_refused(self):
        for value in ("https://www.youtube.com/playlist?list=PL123", "https://www.youtube.com/@channel",
                      "https://www.youtube.com/channel/UC123", "https://www.youtube.com/results?search_query=x",
                      "https://www.tiktok.com/@some.user", "https://www.tiktok.com/tag/cats"):
            with self.subTest(value=value):
                with self.assertRaises(MediaError) as ctx:
                    src.detect_source(value)
                self.assertEqual(ctx.exception.code, src.E_SOCIAL_PLAYLIST)

    def test_instagram_is_refused_with_ukrainian_hint(self):
        for value in ("https://www.instagram.com/reel/C0abc/", "instagram.com/p/xyz", "https://instagr.am/p/x",
                      "https://scontent-ams2-1.cdninstagram.com/v/t50/clip.mp4"):
            with self.subTest(value=value):
                with self.assertRaises(MediaError) as ctx:
                    src.detect_source(value)
                self.assertEqual(ctx.exception.code, src.E_SOURCE_NOT_SUPPORTED)
                self.assertIn("Instagram", ctx.exception.message)
                self.assertIn("Google Drive", ctx.exception.message)
                self.assertIn("комп'ютера", ctx.exception.message)

    def test_direct_links_https_only(self):
        self.assertEqual(src.detect_source("https://example.com/a.gif")["source_type"], "url")
        for value, code in (("http://example.com/a.gif", "E_HOST_NOT_ALLOWED"), ("ftp://example.com/a.gif", "E_SCHEMA"),
                            ("file:///etc/passwd", "E_SCHEMA"), ("javascript:alert(1)", "E_SCHEMA")):
            with self.subTest(value=value):
                with self.assertRaises(MediaError) as ctx:
                    src.detect_source(value)
                self.assertEqual(ctx.exception.code, code)


# --------------------------------------------------------------------------- shared fixtures


@unittest.skipUnless(HAVE_FFMPEG, "FFmpeg is required")
class AssetTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._fixtures = tempfile.TemporaryDirectory(prefix="asset-src-")
        f = Path(cls._fixtures.name)
        cls.f = f
        ff("-f", "lavfi", "-i", "testsrc2=s=120x90:r=10:d=1", "-filter_complex",
           "split[a][b];[a]palettegen[p];[b][p]paletteuse", str(f / "meme.gif"))
        ff("-f", "lavfi", "-i", "color=c=red:s=64x64:d=0.1", "-frames:v", "1", str(f / "pic.png"))
        ff("-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=2", "-f", "lavfi", "-i", "sine=d=2", "-c:v", "libx264",
           "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(f / "clip.mp4"))
        ff("-f", "lavfi", "-i", "testsrc2=s=320x568:r=25:d=2", "-f", "lavfi", "-i", "sine=d=2", "-c:v", "libvpx-vp9",
           "-c:a", "libopus", "-shortest", str(f / "social.webm"))
        cls.gif = (f / "meme.gif").read_bytes()
        cls.png = (f / "pic.png").read_bytes()
        cls.mp4 = (f / "clip.mp4").read_bytes()

    @classmethod
    def tearDownClass(cls):
        cls._fixtures.cleanup()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="asset-job-")
        self.store = Path(self.tmp.name) / "assets"
        self.manifest = self.store / "manifest.json"

    def tearDown(self):
        self.tmp.cleanup()

    def leftovers(self):
        if not self.store.exists():
            return []
        return sorted(p.name for p in self.store.iterdir() if p.name != "manifest.json" and not p.name.startswith("ast_"))

    def assert_code(self, code, func, *args, **kwargs):
        with self.assertRaises(MediaError) as ctx:
            func(*args, **kwargs)
        self.assertEqual(ctx.exception.code, code, ctx.exception.message)
        return ctx.exception


# --------------------------------------------------------------------------- local


class LocalFileTests(AssetTestCase):
    def test_local_path_behaves_like_asset_import(self):
        result = src.add_asset(str(self.f / "clip.mp4"), self.manifest)
        self.assertEqual((result["status"], result["source_type"], result["method"]), ("IMPORTED", "local", "local-file"))
        entry = result["asset"]
        self.assertEqual(entry["provider"], "user_upload")
        self.assertEqual(entry["license_status"], "unknown")
        self.assertNotIn("retention", entry)
        self.assertTrue(any("Права не підтверджені" in n for n in result["notes"]))
        again, _ = ma.import_file(self.f / "clip.mp4", self.manifest)
        self.assertEqual(again["asset_id"], entry["asset_id"])

    def test_confirmed_rights_and_trim(self):
        result = src.add_asset(str(self.f / "clip.mp4"), self.manifest, confirm_rights=True, start=0.5, end=1.5)
        self.assertEqual(result["asset"]["license_status"], "user_confirmed")
        self.assertEqual(result["trimmed"]["parent_asset_id"], result["asset"]["asset_id"])
        self.assertFalse(any("Права не підтверджені" in n for n in result["notes"]))
        self.assert_code("E_SCHEMA", src.add_asset, str(self.f / "clip.mp4"), self.manifest, start=0.5)

    def test_missing_local_file(self):
        self.assert_code(ma.E_INPUT_NOT_FOUND, src.add_asset, str(self.f / "nope.gif"), self.manifest)


# --------------------------------------------------------------------------- direct links


class DirectLinkTests(AssetTestCase):
    def add(self, url, routes, **kwargs):
        http, opener = client(routes, kwargs.pop("resolver", None))
        return src.add_asset(url, self.manifest, http_client=http, **kwargs), opener

    def test_direct_gif_download(self):
        result, opener = self.add("https://cdn.example.com/memes/funny.gif?token=secret",
                                  {"https://cdn.example.com/": file_resp(self.gif, "image/gif")})
        entry = result["asset"]
        self.assertEqual((result["source_type"], result["method"]), ("url", "direct"))
        self.assertEqual((entry["provider"], entry["media_type"], entry["retention"]), ("direct_link", "gif", "job"))
        self.assertEqual(entry["source_page_url"], "https://cdn.example.com/memes/funny.gif")  # token dropped
        self.assertEqual(entry["original_filename_sanitized"], "funny.gif")
        self.assertEqual(entry["license_status"], "unknown")
        self.assertEqual(self.leftovers(), [])

    def test_octet_stream_is_sniffed(self):
        result, _ = self.add("https://files.example.com/download/123",
                             {"https://files.example.com/": file_resp(self.png, "application/octet-stream")})
        self.assertEqual(result["asset"]["container"], "png")

    def test_html_page_with_og_video(self):
        page = ('<html><head><meta property="og:title" content="x">'
                '<meta property="og:video:secure_url" content="/media/clip.mp4"></head></html>')
        result, opener = self.add("https://blog.example.com/post/1", {
            "https://blog.example.com/post/1": html_resp(page),
            "https://blog.example.com/media/clip.mp4": file_resp(self.mp4, "video/mp4")})
        self.assertEqual(result["method"], "page-og-video")
        self.assertEqual(result["asset"]["source_page_url"], "https://blog.example.com/post/1")
        self.assertEqual(result["asset"]["media_type"], "video")
        self.assertEqual(len(opener.urls), 2)

    def test_html_page_with_og_image(self):
        page = '<html><head><meta property="og:image" content="https://img.example.com/p.png"></head></html>'
        result, _ = self.add("https://site.example.com/a", {"https://site.example.com/a": html_resp(page),
                                                            "https://img.example.com/": file_resp(self.png, "image/png")})
        self.assertEqual((result["method"], result["asset"]["media_type"]), ("page-og-image", "image"))

    def test_html_page_without_preview(self):
        err = self.assert_code(src.E_SOURCE_NOT_A_FILE, self.add, "https://site.example.com/a",
                               {"https://site.example.com/a": html_resp("<html><body>hi</body></html>")})
        self.assertIn("вебсторінка", err.message)
        self.assertEqual(self.leftovers(), [])

    def test_og_target_must_be_a_file(self):
        page = '<html><head><meta property="og:video" content="https://site.example.com/b"></head></html>'
        self.assert_code(src.E_SOURCE_NOT_A_FILE, self.add, "https://site.example.com/a",
                         {"https://site.example.com/a": html_resp(page), "https://site.example.com/b": html_resp(page)})

    def test_html_without_content_type_is_detected(self):
        self.assert_code(src.E_SOURCE_NOT_A_FILE, self.add, "https://x.example.com/f",
                         {"https://x.example.com/": file_resp(b"<!DOCTYPE html><html></html>", "")})

    def test_content_type_and_magic_bytes(self):
        self.assert_code(ma.E_FORMAT_MISMATCH, self.add, "https://x.example.com/a.png",
                         {"https://x.example.com/": file_resp(self.gif, "image/png")})
        self.assert_code(src.E_SOURCE_NOT_A_FILE, self.add, "https://x.example.com/a.txt",
                         {"https://x.example.com/": file_resp(b"hello", "text/plain")})
        self.assert_code(ma.E_UNSUPPORTED_FORMAT, self.add, "https://x.example.com/a.bin",
                         {"https://x.example.com/": file_resp(b"PK\x03\x04" + b"\0" * 100, "application/octet-stream")})
        self.assertEqual(self.leftovers(), [])

    def test_size_caps(self):
        self.assert_code("E_DOWNLOAD_LIMIT", self.add, "https://x.example.com/big.mp4",
                         {"https://x.example.com/": file_resp(self.mp4, "video/mp4", **{"Content-Length": str(10 ** 9)})})
        self.assert_code("E_DOWNLOAD_LIMIT", self.add, "https://x.example.com/big.gif",
                         {"https://x.example.com/": file_resp(self.gif + b"\0" * 5000, "image/gif")},
                         max_bytes=len(self.gif))
        self.assertEqual(self.leftovers(), [])

    def test_env_size_cap(self):
        with mock.patch.dict(os.environ, {"AI_LAB_ASSET_MAX_MB": "0.001"}):
            self.assertEqual(src.default_max_bytes(), int(0.001 * 1024 * 1024))
            self.assert_code("E_DOWNLOAD_LIMIT", self.add, "https://x.example.com/a.gif",
                             {"https://x.example.com/": file_resp(self.gif, "image/gif")})
        with mock.patch.dict(os.environ, {"AI_LAB_ASSET_MAX_MB": "lots"}):
            self.assert_code("E_SCHEMA", src.default_max_bytes)

    def test_ssrf_private_addresses_blocked(self):
        for address in ("127.0.0.1", "10.1.2.3", "169.254.169.254", "192.168.0.10", "::1", "fd00::1"):
            with self.subTest(address=address):
                self.assert_code("E_HOST_NOT_ALLOWED", self.add, "https://internal.example.com/a.gif",
                                 {"https://": file_resp(self.gif, "image/gif")}, resolver=lambda h, p, a=address: [a])

    def test_redirects_are_revalidated(self):
        resolver = lambda h, p: ["10.0.0.7"] if h == "evil.example.com" else [PUBLIC_IP]  # noqa: E731
        self.assert_code("E_HOST_NOT_ALLOWED", self.add, "https://a.example.com/x.gif",
                         {"https://a.example.com/": redirect("https://evil.example.com/x.gif"),
                          "https://evil.example.com/": file_resp(self.gif, "image/gif")}, resolver=resolver)
        self.assert_code("E_HOST_NOT_ALLOWED", self.add, "https://a.example.com/x.gif",
                         {"https://a.example.com/": redirect("http://b.example.com/x.gif")})
        self.assert_code("E_HOST_NOT_ALLOWED", self.add, "https://a.example.com/x.gif",
                         {"https://a.example.com/": redirect("https://a.example.com/x.gif")})  # loop: too many
        err = self.assert_code(src.E_SOURCE_NOT_SUPPORTED, self.add, "https://short.example.com/x",
                               {"https://short.example.com/": redirect("https://www.instagram.com/reel/abc/")})
        self.assertIn("Instagram", err.message)

    def test_redirect_ok(self):
        result, opener = self.add("https://a.example.com/x", {
            "https://a.example.com/": redirect("https://cdn.example.com/x.gif", 301),
            "https://cdn.example.com/": file_resp(self.gif, "image/gif")})
        self.assertEqual(result["asset"]["source_page_url"], "https://cdn.example.com/x.gif")

    def test_http_errors(self):
        self.assert_code(src.E_SOURCE_FORBIDDEN, self.add, "https://x.example.com/a.gif",
                         {"https://x.example.com/": lambda: FakeResponse(403, b"no")})
        self.assert_code(src.E_SOURCE_NOT_FOUND, self.add, "https://x.example.com/a.gif",
                         {"https://x.example.com/": lambda: FakeResponse(404, b"no")})

    def test_refuses_store_inside_git_before_any_request(self):
        repo = Path(self.tmp.name) / "repo"
        repo.mkdir()
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        http, opener = client({"https://": file_resp(self.gif, "image/gif")})
        self.assert_code(ma.E_PATH_UNSAFE, src.add_asset, "https://x.example.com/a.gif", repo / "media" / "manifest.json",
                         http_client=http)
        self.assertEqual(opener.urls, [])
        (repo / ".gitignore").write_text("job/\n")
        result = src.add_asset("https://x.example.com/a.gif", repo / "job" / "assets" / "manifest.json", http_client=http)
        self.assertEqual(result["status"], "IMPORTED")


# --------------------------------------------------------------------------- social (fake yt-dlp)


class FakeYDL:
    """Stands in for yt_dlp.YoutubeDL; writes a real media file on download."""

    def __init__(self, options, info=None, media=None, extract_error=None, download_error=None, ext="webm"):
        self.options = options
        self.info = info if info is not None else {"id": "aqz-KE-bpKQ", "title": "Clip title", "uploader": "Channel",
                                                    "duration": 2.0, "webpage_url":
                                                        "https://www.youtube.com/watch?v=aqz-KE-bpKQ&feature=share",
                                                    "license": "Creative Commons Attribution license (reuse allowed)"}
        self.media = media
        self.extract_error = extract_error
        self.download_error = download_error
        self.ext = ext
        self.extracted = []
        self.downloaded = False

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def extract_info(self, url, download=False, process=True):
        self.extracted.append(url)
        assert download is False
        if self.extract_error:
            raise self.extract_error
        return self.info

    def process_ie_result(self, info, download=True):
        if self.download_error:
            raise self.download_error
        self.downloaded = True
        target = Path(self.options["outtmpl"]["default"].replace("%(ext)s", self.ext))
        target.write_bytes(self.media)
        return {**info, "requested_downloads": [{"filepath": str(target)}]}


class DownloadError(Exception):
    """Mimics yt_dlp.utils.DownloadError."""


class SocialTests(AssetTestCase):
    def factory(self, **kwargs):
        kwargs.setdefault("media", (self.f / "social.webm").read_bytes())
        self.instances = []

        def make(options):
            ydl = FakeYDL(options, **kwargs)
            self.instances.append(ydl)
            return ydl
        return make

    def add(self, url="https://www.youtube.com/watch?v=aqz-KE-bpKQ&list=PL1", **kwargs):
        factory = kwargs.pop("factory", None) or self.factory(**kwargs.pop("ydl", {}))
        with mock.patch.object(socket, "getaddrinfo", side_effect=AssertionError("network used")):
            return src.add_asset(url, self.manifest, ydl_factory=factory, **kwargs)

    def test_youtube_download_is_converted_to_mp4_and_recorded(self):
        result = self.add()
        entry = result["asset"]
        self.assertEqual((result["source_type"], result["platform"], result["method"]), ("social", "youtube", "yt-dlp"))
        self.assertEqual((entry["provider"], entry["container"], entry["codec"], entry["audio_codec"]),
                         ("social_link", "mp4", "h264", "aac"))
        self.assertEqual(entry["source_platform"], "youtube")
        self.assertEqual(entry["source_title"], "Clip title")
        self.assertEqual(entry["source_uploader"], "Channel")
        self.assertEqual(entry["source_page_url"], "https://www.youtube.com/watch?v=aqz-KE-bpKQ")
        self.assertEqual(entry["license_status"], "unknown")
        self.assertEqual(entry["retention"], "job")
        self.assertTrue(any("Умови YouTube і TikTok" in n for n in result["notes"]))
        self.assertEqual(self.instances[0].extracted, ["https://www.youtube.com/watch?v=aqz-KE-bpKQ"])  # list dropped
        self.assertEqual(self.leftovers(), [])  # temp folder and .part removed

    def test_tiktok_with_confirmed_rights(self):
        result = self.add("https://vm.tiktok.com/ZMabc123/", confirm_rights=True,
                          ydl={"info": {"id": "771", "title": "t", "uploader": "me", "duration": 2,
                                        "webpage_url": "https://www.tiktok.com/@me/video/771"}, "ext": "mp4"})
        self.assertEqual(result["platform"], "tiktok")
        self.assertEqual(result["asset"]["license_status"], "user_confirmed")
        self.assertIsNotNone(result["asset"]["rights_confirmed_at"])

    def test_safe_options(self):
        self.add()
        options = self.instances[0].options
        self.assertTrue(options["noplaylist"])
        for key in ("cookiefile", "cookiesfrombrowser", "username", "password"):
            self.assertIsNone(options[key])
        self.assertFalse(options["usenetrc"])
        self.assertFalse(options["allow_unplayable_formats"])
        self.assertEqual(options["merge_output_format"], "mp4")
        self.assertLessEqual(options["max_filesize"], 200 * 1024 * 1024)
        self.assertEqual(options["age_limit"], 17)

    def test_login_required(self):
        error = DownloadError("ERROR: [youtube] x: Sign in to confirm you're not a bot. Use --cookies-from-browser")
        err = self.assert_code(src.E_SOCIAL_LOGIN_REQUIRED, self.add, ydl={"extract_error": error})
        self.assertIn("Google Drive", err.message)
        self.assertNotIn("http", err.message)
        error = DownloadError("Instagram sent an empty media response")  # generic login wording
        self.assert_code(src.E_SOCIAL_LOGIN_REQUIRED, self.add, ydl={"extract_error": error})

    def test_blocked(self):
        for message in ("HTTP Error 429: Too Many Requests", "[TikTok] 771: No video formats found!",
                        "HTTP Error 403: Forbidden"):
            with self.subTest(message=message):
                err = self.assert_code(src.E_SOCIAL_BLOCKED, self.add, "https://www.tiktok.com/@u/video/7715596235788307725",
                                       ydl={"extract_error": DownloadError(message)})
                self.assertIn("не обходить", err.message)
        self.assertEqual(self.leftovers(), [])

    def test_restricted_content(self):
        for info, code in (({"_type": "playlist", "entries": [{}, {}]}, src.E_SOCIAL_PLAYLIST),
                           ({"id": "x", "is_live": True}, src.E_SOCIAL_RESTRICTED),
                           ({"id": "x", "age_limit": 18, "duration": 3}, src.E_SOCIAL_RESTRICTED),
                           ({"id": "x", "availability": "private"}, src.E_SOCIAL_LOGIN_REQUIRED),
                           ({"id": "x", "duration": 3, "requested_formats": [{"has_drm": True}]}, src.E_SOCIAL_RESTRICTED),
                           ({"id": "x", "duration": 4000}, ma.E_DURATION_LIMIT),
                           ({"id": "x", "duration": 3, "filesize_approx": 10 ** 10}, "E_DOWNLOAD_LIMIT")):
            with self.subTest(info=info):
                self.assert_code(code, self.add, ydl={"info": info})
                self.assertFalse(self.instances[-1].downloaded)
        self.assert_code(src.E_SOCIAL_RESTRICTED, self.add, ydl={"extract_error": DownloadError("Video is DRM protected")})

    def test_duration_cap_option(self):
        self.assert_code(ma.E_DURATION_LIMIT, self.add, max_seconds=1.0)

    def test_playlist_url_refused_before_yt_dlp(self):
        factory = mock.Mock(side_effect=AssertionError("yt-dlp must not run"))
        self.assert_code(src.E_SOCIAL_PLAYLIST, self.add, "https://www.youtube.com/playlist?list=PL1", factory=factory)

    def test_yt_dlp_missing(self):
        with mock.patch.dict(sys.modules, {"yt_dlp": None}):
            err = self.assert_code(src.E_SOCIAL_UNAVAILABLE, src.add_asset,
                                   "https://youtu.be/aqz-KE-bpKQ", self.manifest)
        self.assertIn("setup_cloud_environment.sh", err.message)
        self.assertEqual(self.leftovers(), [])

    def test_direct_link_redirecting_to_youtube_uses_social_path(self):
        http, _ = client({"https://short.example.com/": redirect("https://www.youtube.com/watch?v=aqz-KE-bpKQ")})
        result = src.add_asset("https://short.example.com/abc", self.manifest, http_client=http,
                               ydl_factory=self.factory())
        self.assertEqual((result["source_type"], result["platform"]), ("social", "youtube"))


# --------------------------------------------------------------------------- Google Drive


def drive_headers(ctype, body, name):
    msg = Message()
    msg["Content-Type"] = ctype
    msg["Content-Length"] = str(len(body))
    msg["Content-Disposition"] = f'attachment; filename="{name}"'
    return msg


class DriveTests(AssetTestCase):
    def fetcher(self, body, ctype, name):
        opener = FakeOpener({"https://drive.usercontent.google.com/": lambda: FakeResponse(200, body,
                                                                                           drive_headers(ctype, body, name))})
        return df.DriveFetcher(opener=opener, sleep=lambda _s: None, log=lambda _m: None,
                               disk_usage=lambda _p: SimpleNamespace(free=10 ** 12))

    def add(self, body, ctype, name, **kwargs):
        return src.add_asset(f"https://drive.google.com/file/d/{FILE_ID}/view?usp=sharing", self.manifest,
                             drive_fetcher=self.fetcher(body, ctype, name), repo_root=Path(self.tmp.name) / "no-repo",
                             **kwargs)

    def test_drive_video(self):
        result = self.add(self.mp4, "video/mp4", "my clip.mp4")
        entry = result["asset"]
        self.assertEqual((result["source_type"], result["method"]), ("drive", "drive-link"))
        self.assertEqual((entry["provider"], entry["media_type"]), ("google_drive", "video"))
        self.assertEqual(entry["original_filename_sanitized"], "my_clip.mp4")
        self.assertIsNone(entry["source_page_url"])
        self.assertNotIn(FILE_ID, json.dumps(entry))
        self.assertEqual(entry["source_detail"], "google-drive:" + df.mask_id(FILE_ID))
        self.assertEqual(self.leftovers(), [])

    def test_drive_gif_and_picture(self):
        gif = self.add(self.gif, "image/gif", "meme.gif")["asset"]
        self.assertEqual((gif["media_type"], gif["container"]), ("gif", "gif"))
        png = self.add(self.png, "image/png", "pic.png", confirm_rights=True)["asset"]
        self.assertEqual((png["media_type"], png["license_status"]), ("image", "user_confirmed"))

    def test_drive_non_media_refused(self):
        err = self.assert_code("E_DRIVE_NOT_A_MEDIA_FILE", self.add, b"PK\x03\x04" + b"\0" * 5000, "application/zip",
                               "x.zip")
        self.assertIn("картинку", err.message)
        self.assertEqual(self.leftovers(), [])

    def test_drive_sharing_message_is_kept(self):
        page = b"<html><head><title>Sign-in</title></head><body>ServiceLogin</body></html>"
        fetcher = df.DriveFetcher(opener=FakeOpener({"https://": lambda: FakeResponse(
            200, page, drive_headers("text/html", page, ""), url="https://accounts.google.com/ServiceLogin")}),
            sleep=lambda _s: None, log=lambda _m: None, disk_usage=lambda _p: SimpleNamespace(free=10 ** 12))
        with self.assertRaises(MediaError) as ctx:
            src.add_asset(f"https://drive.google.com/file/d/{FILE_ID}/view", self.manifest, drive_fetcher=fetcher,
                          repo_root=Path(self.tmp.name) / "no-repo")
        self.assertEqual(ctx.exception.code, "E_DRIVE_NOT_SHARED_WITH_LINK")
        self.assertIn("Усі, хто має посилання", ctx.exception.message)
        self.assertNotIn(FILE_ID, ctx.exception.message)


class DriveProbeMediaTests(unittest.TestCase):
    def test_probe_media_accepts_pictures_and_rejects_html(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "x"
            path.write_bytes(b"GIF89a" + b"\0" * 100)
            self.assertEqual(df.probe_media(path)["kind"], "image")
            path.write_bytes(b"<!DOCTYPE html><html></html>")
            with self.assertRaises(df.DriveNotPublicError):
                df.probe_media(path)
            path.write_bytes(b"PK\x03\x04" + b"\0" * 100)
            with self.assertRaises(df.DriveNotMediaError):
                df.probe_media(path, runner=lambda *a, **k: SimpleNamespace(returncode=1, stdout=""))
        with self.assertRaises(ValueError):
            df.fetch(FILE_ID, Path("/nonexistent/x"), kind="audio")


# --------------------------------------------------------------------------- CLI


@unittest.skipUnless(HAVE_FFMPEG, "FFmpeg is required")
class CliTests(AssetTestCase):
    def cli(self, *args):
        return subprocess.run([sys.executable, str(SCRIPTS / "video_toolkit.py"), *args], text=True, capture_output=True)

    def test_asset_add_local_file(self):
        result = self.cli("asset-add", str(self.f / "meme.gif"), "--manifest", str(self.manifest))
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout.split("\nNote:")[0])
        self.assertEqual((data["status"], data["source_type"]), ("IMPORTED", "local"))
        self.assertIn("Note: Права не підтверджені", result.stdout)

    def test_asset_add_instagram_refused(self):
        result = self.cli("asset-add", "https://www.instagram.com/reel/abc/", "--manifest", str(self.manifest))
        self.assertEqual(result.returncode, 2)
        self.assertIn("ERROR: [E_SOURCE_NOT_SUPPORTED]", result.stderr)
        self.assertIn("Instagram", result.stderr)
        self.assertFalse(self.manifest.exists())


if __name__ == "__main__":
    unittest.main()
