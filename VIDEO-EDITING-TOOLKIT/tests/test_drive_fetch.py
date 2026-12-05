"""Tests for drive_fetch.py (public "Anyone with the link" Google Drive downloads).

All HTTP is mocked with a fake opener; no network access and no real media.
"""
import contextlib
import hashlib
import importlib.util
import io
import subprocess
import sys
import tempfile
import unittest
import urllib.error
import urllib.parse
from email.message import Message
from pathlib import Path
from types import SimpleNamespace

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import drive_fetch as df  # noqa: E402

FILE_ID = "1AbCdEfGhIjKlMnOpQrStUvWxYz012345"
VIDEO = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + bytes(range(256)) * 400  # ~100 KB fake MP4


def headers(**values):
    msg = Message()
    for key, value in values.items():
        msg[key.replace("_", "-")] = str(value)
    return msg


class FakeResponse:
    def __init__(self, body=b"", status=200, hdrs=None, url="https://drive.usercontent.google.com/download", fail_after=None):
        self._body = io.BytesIO(body)
        self.status = status
        self.headers = hdrs if hdrs is not None else headers()
        self._url = url
        self._fail_after = fail_after
        self._sent = 0

    def read(self, n=-1):
        if self._fail_after is not None and self._sent >= self._fail_after:
            raise ConnectionResetError("simulated drop")
        if self._fail_after is not None:
            n = min(n if n and n > 0 else 1 << 30, self._fail_after - self._sent)
        data = self._body.read(n)
        self._sent += len(data)
        return data

    def getcode(self):
        return self.status

    def geturl(self):
        return self._url

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def file_response(body=VIDEO, name="clip.mp4", **kw):
    return FakeResponse(body, hdrs=headers(Content_Type="video/mp4", Content_Length=len(body),
                                           Content_Disposition=f'attachment; filename="{name}"'), **kw)


def partial_response(body, offset):
    rest = body[offset:]
    return FakeResponse(rest, status=206, hdrs=headers(
        Content_Type="video/mp4", Content_Length=len(rest),
        Content_Range=f"bytes {offset}-{len(body) - 1}/{len(body)}"))


def html_response(page, status=200, url="https://drive.usercontent.google.com/download"):
    return FakeResponse(page.encode(), status=status, hdrs=headers(Content_Type="text/html; charset=utf-8"), url=url)


def http_error(code, page="<html><title>Error</title></html>"):
    return urllib.error.HTTPError("https://drive.usercontent.google.com/download", code, "err",
                                  headers(Content_Type="text/html"), io.BytesIO(page.encode()))


class FakeOpener:
    """Returns (or raises) scripted responses in order and records every request."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests = []

    def open(self, request, timeout=None):
        self.requests.append(SimpleNamespace(url=request.full_url, range=request.get_header("Range")))
        item = self.responses.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


VIRUS_PAGE = """<!DOCTYPE html><html><head><title>Google Drive - Virus scan warning</title></head><body>
<p>Google Drive can't scan this file for viruses.</p>
<form id="download-form" action="https://drive.usercontent.google.com/download" method="get">
<input type="submit" id="uc-download-link" value="Download anyway"/>
<input type="hidden" name="id" value="%s"><input type="hidden" name="export" value="download">
<input type="hidden" name="confirm" value="t"><input type="hidden" name="uuid" value="abc-123">
</form></body></html>""" % FILE_ID

OLD_VIRUS_PAGE = """<html><body>Google Drive can't scan this file.
<a id="uc-download-link" href="/uc?export=download&amp;confirm=Xy12&amp;id=%s">Download anyway</a></body></html>""" % FILE_ID

SIGN_IN_PAGE = "<html><head><title>Google Drive: Sign-in</title></head><body>ServiceLogin</body></html>"
QUOTA_PAGE = ("<html><title>Google Drive - Quota exceeded</title><body>Too many users have viewed or downloaded "
              "this file recently. Please try accessing the file again later.</body></html>")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.out = self.dir / "job" / "source.mp4"
        self.logs = []

    def tearDown(self):
        self.tmp.cleanup()

    def fetcher(self, opener, **kw):
        kw.setdefault("disk_usage", lambda _p: SimpleNamespace(free=10 ** 12))
        return df.DriveFetcher(opener=opener, sleep=lambda _s: None, log=self.logs.append, chunk_size=4096, **kw)

    def download(self, opener, source=FILE_ID, probe=None, **kw):
        fetcher = self.fetcher(opener, **{k: kw.pop(k) for k in list(kw) if k in {"disk_usage", "max_retries"}})
        return fetcher.download(source, self.out, repo_root=self.dir / "not-a-repo",
                                probe=probe or (lambda _p: {"checked_with": "test"}), **kw)

    def leftovers(self):
        return list(self.out.parent.glob("*.part")) if self.out.parent.exists() else []


class LinkParsingTests(unittest.TestCase):
    def test_share_link_variants(self):
        variants = [
            f"https://drive.google.com/file/d/{FILE_ID}/view?usp=sharing",
            f"https://drive.google.com/file/d/{FILE_ID}/view?usp=drive_link",
            f"https://drive.google.com/file/d/{FILE_ID}/preview",
            f"https://drive.google.com/file/d/{FILE_ID}",
            f"https://drive.google.com/open?id={FILE_ID}",
            f"https://drive.google.com/uc?id={FILE_ID}&export=download",
            f"https://drive.google.com/a/example.edu/uc?id={FILE_ID}&export=download",
            f"https://drive.usercontent.google.com/download?id={FILE_ID}&export=download&confirm=t",
            f"drive.google.com/file/d/{FILE_ID}/view",
            f"  <https://drive.google.com/file/d/{FILE_ID}/view?usp=sharing>  ",
            FILE_ID,
        ]
        for value in variants:
            with self.subTest(value=value):
                self.assertEqual(df.parse_link(value).file_id, FILE_ID)

    def test_resource_key_is_kept_in_download_url(self):
        link = df.parse_link(f"https://drive.google.com/file/d/{FILE_ID}/view?usp=sharing&resourcekey=0-AbC")
        self.assertEqual(link.resource_key, "0-AbC")
        query = urllib.parse.parse_qs(urllib.parse.urlparse(df.download_url(link)).query)
        self.assertEqual(query, {"id": [FILE_ID], "export": ["download"], "resourcekey": ["0-AbC"]})

    def test_folder_links_are_rejected_clearly(self):
        for value in (f"https://drive.google.com/drive/folders/{FILE_ID}?usp=sharing",
                      f"https://drive.google.com/drive/u/0/folders/{FILE_ID}",
                      f"https://drive.google.com/folderview?id={FILE_ID}"):
            with self.subTest(value=value), self.assertRaises(df.DriveFolderError) as ctx:
                df.parse_link(value)
            self.assertIn("папк", str(ctx.exception))

    def test_bad_links(self):
        with self.assertRaises(df.DriveLinkError):
            df.parse_link("https://example.com/file/d/" + FILE_ID)
        with self.assertRaises(df.DriveLinkError):
            df.parse_link("https://drive.google.com/drive/my-drive")
        with self.assertRaises(df.DriveLinkError):
            df.parse_link("")
        with self.assertRaises(df.DriveNotVideoError):
            df.parse_link(f"https://docs.google.com/document/d/{FILE_ID}/edit")


class DownloadTests(Base):
    def test_small_file_direct_download(self):
        opener = FakeOpener(file_response())
        result = self.download(opener, f"https://drive.google.com/file/d/{FILE_ID}/view?usp=sharing")
        self.assertEqual(self.out.read_bytes(), VIDEO)
        self.assertEqual(result.size_bytes, len(VIDEO))
        self.assertEqual(result.sha256, hashlib.sha256(VIDEO).hexdigest())
        self.assertEqual(result.original_name, "clip.mp4")
        self.assertFalse(result.resumed)
        self.assertEqual(self.leftovers(), [])
        url = urllib.parse.urlparse(opener.requests[0].url)
        self.assertEqual(url.hostname, "drive.usercontent.google.com")
        self.assertEqual(urllib.parse.parse_qs(url.query), {"id": [FILE_ID], "export": ["download"]})
        self.assertIsNone(opener.requests[0].range)

    def test_large_file_virus_scan_confirm_form(self):
        opener = FakeOpener(html_response(VIRUS_PAGE), file_response())
        self.download(opener)
        self.assertEqual(self.out.read_bytes(), VIDEO)
        confirm = urllib.parse.urlparse(opener.requests[1].url)
        self.assertEqual(confirm.hostname, "drive.usercontent.google.com")
        query = urllib.parse.parse_qs(confirm.query)
        self.assertEqual(query["confirm"], ["t"])
        self.assertEqual(query["uuid"], ["abc-123"])
        self.assertEqual(query["id"], [FILE_ID])
        self.assertTrue(any("перевірки на віруси" in line for line in self.logs))

    def test_old_style_confirm_link(self):
        opener = FakeOpener(html_response(OLD_VIRUS_PAGE, url="https://drive.google.com/uc?id=x"), file_response())
        self.download(opener)
        confirm = urllib.parse.urlparse(opener.requests[1].url)
        self.assertEqual(confirm.hostname, "drive.google.com")
        self.assertEqual(urllib.parse.parse_qs(confirm.query)["confirm"], ["Xy12"])

    def test_confirm_form_to_foreign_host_is_not_followed(self):
        page = VIRUS_PAGE.replace("https://drive.usercontent.google.com/download", "https://evil.example/download")
        opener = FakeOpener(html_response(page))
        with self.assertRaises(df.DriveNotPublicError):
            self.download(opener)
        self.assertEqual(len(opener.requests), 1)

    def test_confirm_loop_is_bounded(self):
        opener = FakeOpener(*[html_response(VIRUS_PAGE) for _ in range(df.MAX_CONFIRM_HOPS + 1)])
        with self.assertRaises(df.DriveNotPublicError):
            self.download(opener)
        self.assertEqual(len(opener.requests), df.MAX_CONFIRM_HOPS + 1)

    def test_retry_on_server_error(self):
        opener = FakeOpener(http_error(503), file_response())
        self.download(opener)
        self.assertEqual(self.out.read_bytes(), VIDEO)

    def test_existing_output_needs_overwrite(self):
        self.out.parent.mkdir(parents=True)
        self.out.write_bytes(b"old")
        with self.assertRaises(df.DriveOutputError):
            self.download(FakeOpener(file_response()))
        self.download(FakeOpener(file_response()), overwrite=True)
        self.assertEqual(self.out.read_bytes(), VIDEO)


class HtmlInsteadOfFileTests(Base):
    def assert_error(self, response, error, *phrases):
        with self.assertRaises(error) as ctx:
            self.download(FakeOpener(response))
        for phrase in phrases:
            self.assertIn(phrase, str(ctx.exception))
        self.assertFalse(self.out.exists())
        self.assertEqual(self.leftovers(), [])
        return ctx.exception

    def test_not_shared_sign_in_redirect(self):
        self.assert_error(html_response(SIGN_IN_PAGE, url="https://accounts.google.com/ServiceLogin?continue=x"),
                          df.DriveNotPublicError, "Усі, хто має посилання", "Поділитися")

    def test_not_shared_http_403_and_404(self):
        self.assert_error(http_error(403), df.DriveNotPublicError, "Усі, хто має посилання")
        self.assert_error(http_error(404), df.DriveNotPublicError, "не знайшов", "Усі, хто має посилання")

    def test_quota_exceeded(self):
        self.assert_error(html_response(QUOTA_PAGE), df.DriveQuotaError, "ліміт", "Створити копію")

    def test_folder_landing_page(self):
        self.assert_error(html_response("<html>folder</html>", url=f"https://drive.google.com/drive/folders/{FILE_ID}"),
                          df.DriveFolderError, "папку")

    def test_html_body_with_wrong_content_type_is_detected(self):
        response = FakeResponse(b"<!DOCTYPE html><html><body>Sign in</body></html>",
                                hdrs=headers(Content_Type="application/octet-stream"))
        self.assert_error(response, df.DriveNotPublicError, "Усі, хто має посилання")

    def test_error_message_is_redacted(self):
        opener = FakeOpener(html_response(SIGN_IN_PAGE, url="https://accounts.google.com/ServiceLogin"))
        fetcher = self.fetcher(opener)
        with self.assertRaises(df.DriveNotPublicError) as ctx:
            df.fetch(f"https://drive.google.com/file/d/{FILE_ID}/view", self.out, fetcher=fetcher,
                     repo_root=self.dir / "not-a-repo")
        self.assertNotIn(FILE_ID, str(ctx.exception))
        self.assertNotIn("https://", str(ctx.exception))
        self.assertIn(df.mask_id(FILE_ID), str(ctx.exception))
        self.assertEqual(df.redact("see https://x.y/z?confirm=abc uuid=123", "secretvalue"), "see [URL] uuid=[REDACTED]")


class ResumeAndIntegrityTests(Base):
    def test_resume_after_interruption_uses_range(self):
        cut = 30_000
        opener = FakeOpener(file_response(fail_after=cut), partial_response(VIDEO, cut))
        result = self.download(opener)
        self.assertEqual(self.out.read_bytes(), VIDEO)
        self.assertEqual(opener.requests[1].range, f"bytes={cut}-")
        self.assertTrue(result.resumed)
        self.assertEqual(result.sha256, hashlib.sha256(VIDEO).hexdigest())

    def test_resume_leftover_part_from_previous_run(self):
        cut = 50_000
        self.out.parent.mkdir(parents=True)
        df.part_path(self.out, FILE_ID).write_bytes(VIDEO[:cut])
        opener = FakeOpener(html_response(VIRUS_PAGE), partial_response(VIDEO, cut))
        result = self.download(opener)
        self.assertEqual(self.out.read_bytes(), VIDEO)
        self.assertEqual([r.range for r in opener.requests], [f"bytes={cut}-", f"bytes={cut}-"])
        self.assertTrue(result.resumed)
        self.assertEqual(self.leftovers(), [])

    def test_part_of_another_file_is_never_resumed(self):
        self.assertNotEqual(df.part_path(self.out, FILE_ID), df.part_path(self.out, FILE_ID[::-1]))

    def test_server_ignoring_range_restarts_cleanly(self):
        self.out.parent.mkdir(parents=True)
        df.part_path(self.out, FILE_ID).write_bytes(b"garbage" * 100)
        result = self.download(FakeOpener(file_response()))
        self.assertEqual(self.out.read_bytes(), VIDEO)
        self.assertFalse(result.resumed)

    def test_network_failure_keeps_part_for_next_run(self):
        drops = [file_response(fail_after=10_000)] + [ConnectionResetError("down")] * 3
        with self.assertRaises(df.DriveNetworkError) as ctx:
            self.download(FakeOpener(*drops), max_retries=3)
        self.assertIn("з місця зупинки", str(ctx.exception))
        self.assertEqual(df.part_path(self.out, FILE_ID).stat().st_size, 10_000)
        self.assertFalse(self.out.exists())

    def test_more_bytes_than_announced(self):
        response = FakeResponse(VIDEO, hdrs=headers(Content_Type="video/mp4", Content_Length=1000))
        with self.assertRaises(df.DriveIntegrityError):
            self.download(FakeOpener(response))
        self.assertEqual(self.leftovers(), [])

    def test_unexpected_content_range(self):
        cut = 30_000
        bad = partial_response(VIDEO, cut + 5)
        with self.assertRaises(df.DriveIntegrityError):
            self.download(FakeOpener(file_response(fail_after=cut), bad))

    def test_size_change_between_attempts(self):
        cut = 30_000
        bigger = VIDEO + b"x" * 10
        with self.assertRaises(df.DriveIntegrityError):
            self.download(FakeOpener(file_response(fail_after=cut), partial_response(bigger, cut)))

    def test_empty_file(self):
        with self.assertRaises(df.DriveIntegrityError):
            self.download(FakeOpener(file_response(body=b"")))

    def test_not_a_video_is_rejected_and_removed(self):
        df_which = df.shutil.which
        df.shutil.which = lambda _name: None  # force the signature check
        try:
            with self.assertRaises(df.DriveNotVideoError):
                self.download(FakeOpener(file_response(body=b"PK\x03\x04" + b"\x00" * 5000)), probe=df.probe_video)
            self.download(FakeOpener(file_response()), probe=df.probe_video)
        finally:
            df.shutil.which = df_which
        self.assertEqual(self.out.read_bytes(), VIDEO)

    def test_free_space_checked_before_download(self):
        opener = FakeOpener(file_response())
        with self.assertRaises(df.DriveStorageError) as ctx:
            self.download(opener, disk_usage=lambda _p: SimpleNamespace(free=df.STORAGE_HEADROOM + 1000))
        self.assertIn("Недостатньо місця", str(ctx.exception))
        self.assertEqual(self.leftovers(), [])

    def test_max_size_limit(self):
        with self.assertRaises(df.DriveStorageError):
            self.download(FakeOpener(file_response()), max_bytes=1000)


class VideoCheckTests(unittest.TestCase):
    def test_signatures(self):
        self.assertEqual(df.sniff_video(VIDEO[:64]), "mp4")
        self.assertEqual(df.sniff_video(b"\x00\x00\x00\x14ftypqt  \x00\x00\x00\x00"), "mov")
        self.assertEqual(df.sniff_video(b"\x1aE\xdf\xa3\x9fB\x86\x81\x01B\xf7\x81\x01webm"), "webm")
        self.assertEqual(df.sniff_video(b"\x1aE\xdf\xa3\x9fB\x86\x81\x01matroska"), "mkv")
        self.assertEqual(df.sniff_video(b"RIFF\x00\x00\x00\x00AVI LIST"), "avi")
        self.assertEqual(df.sniff_video((b"\x47" + b"\x00" * 187) * 3), "ts")
        self.assertIsNone(df.sniff_video(b"\x00\x00\x00\x20ftypM4A \x00\x00\x00\x00"))  # audio only
        self.assertIsNone(df.sniff_video(b"%PDF-1.7 ..."))
        self.assertTrue(df.looks_like_html(b"  <!DOCTYPE html><html>"))

    def test_ffprobe_result(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "a.mp4"
            path.write_bytes(VIDEO)
            ok = '{"streams":[{"codec_type":"video"},{"codec_type":"audio"}],"format":{"duration":"12.5","format_name":"mov,mp4"}}'
            audio_only = '{"streams":[{"codec_type":"audio"}],"format":{}}'
            which = df.shutil.which
            df.shutil.which = lambda _name: "/usr/bin/ffprobe"
            try:
                info = df.probe_video(path, runner=lambda *a, **k: SimpleNamespace(returncode=0, stdout=ok))
                self.assertEqual((info["checked_with"], info["duration_seconds"], info["has_audio"]), ("ffprobe", 12.5, True))
                with self.assertRaises(df.DriveNotVideoError):
                    df.probe_video(path, runner=lambda *a, **k: SimpleNamespace(returncode=0, stdout=audio_only))
                with self.assertRaises(df.DriveNotVideoError):
                    df.probe_video(path, runner=lambda *a, **k: SimpleNamespace(returncode=1, stdout=""))
            finally:
                df.shutil.which = which


class OutputSafetyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name) / "repo"
        self.repo.mkdir()
        run = lambda *a: subprocess.run(["git", "-C", str(self.repo), *a], check=True, capture_output=True)
        run("init", "-q")
        (self.repo / ".gitignore").write_text("job/\n*.mp4\n", encoding="utf-8")
        (self.repo / "tracked.mp4").write_bytes(b"x")
        run("add", "-f", ".gitignore", "tracked.mp4")

    def tearDown(self):
        self.tmp.cleanup()

    def check(self, path):
        out = Path(path)
        df.ensure_private_output(out, self.repo, df.part_path(out, FILE_ID))

    def test_refuses_tracked_or_not_ignored_paths(self):
        for path in (self.repo / "tracked.mp4",           # tracked even though *.mp4 is ignored
                     self.repo / "notes" / "video.bin",    # not ignored at all
                     self.repo / "clip.mp4"):              # ignored, but its .part file would not be
            with self.subTest(path=path.name), self.assertRaises(df.DriveOutputError):
                self.check(path)

    def test_allows_ignored_folder_and_outside_repo(self):
        self.check(self.repo / "job" / "source.mp4")
        self.check(Path(self.tmp.name) / "elsewhere" / "source.mp4")

    def test_download_refuses_before_any_request(self):
        opener = FakeOpener()
        fetcher = df.DriveFetcher(opener=opener, sleep=lambda _s: None, log=lambda _m: None)
        with self.assertRaises(df.DriveOutputError):
            fetcher.download(FILE_ID, self.repo / "tracked.mp4", overwrite=True, repo_root=self.repo)
        self.assertEqual(opener.requests, [])

    def test_real_repository_default_output_is_ignored(self):
        df.ensure_private_output(df.DEFAULT_OUTPUT, df.REPO_ROOT, df.part_path(df.DEFAULT_OUTPUT, FILE_ID))
        with self.assertRaises(df.DriveOutputError):
            # A name the toolkit .gitignore does not cover (media extensions like .mp4/.part are ignored there).
            out = df.TOOLKIT_ROOT / "scripts" / "source.bin"
            df.ensure_private_output(out, df.REPO_ROOT, df.part_path(out, FILE_ID))


class CliTests(unittest.TestCase):
    def test_folder_link_exit_code_and_message(self):
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            code = df.main([f"https://drive.google.com/drive/folders/{FILE_ID}"])
        self.assertEqual(code, 2)
        self.assertIn("FOLDER_LINK", stderr.getvalue())

    def test_video_toolkit_has_fetch_drive_command(self):
        vt_spec = importlib.util.spec_from_file_location("video_toolkit_for_drive", SCRIPTS / "video_toolkit.py")
        vt = importlib.util.module_from_spec(vt_spec)
        vt_spec.loader.exec_module(vt)
        args = vt.build_parser().parse_args(["fetch-drive", FILE_ID, "--out", "VIDEO-EDITING-TOOLKIT/job/source.mp4"])
        self.assertEqual(args.func, vt.command_fetch_drive)
        bad = vt.build_parser().parse_args(["fetch-drive", "https://example.com/x"])
        with self.assertRaises(vt.ToolkitError):
            vt.command_fetch_drive(bad)


if __name__ == "__main__":
    unittest.main()
