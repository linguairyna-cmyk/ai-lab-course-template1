#!/usr/bin/env python3
"""Download a video from a Google Drive share link ("Anyone with the link").

No Google account, OAuth or API key is needed: the participant sets the file's
sharing to "Anyone with the link" (Доступ → Усі, хто має посилання) and pastes
the normal share link. The file is fetched through Drive's public download
endpoint, which works through the cloud session's HTTPS proxy.

What this module does:

* accepts the usual link forms: ``/file/d/<id>/view?usp=sharing``,
  ``open?id=<id>``, ``uc?id=<id>``, ``drive.usercontent.google.com/download?id=<id>``
  and a bare file ID (``resourcekey`` is kept when present);
* follows the large-file "can't scan for viruses" page (confirm form/link);
* recognises when Google answers with an HTML page instead of the file
  (not shared publicly, download quota exceeded, folder link, Google Docs
  document, deleted file) and explains in Ukrainian what to change;
* streams to ``<out>.part`` in chunks, resumes an interrupted transfer with an
  HTTP ``Range`` request (also across runs: a leftover ``.part`` is resumed),
  checks the size Google announced, checks free disk space first, checks the
  result is a real video (ffprobe when available, otherwise file signature)
  and only then atomically renames it to ``<out>``;
* refuses to write into a Git-tracked path: private videos never go to GitHub.

Folders are out of scope: share each video file separately.
Only the Python standard library is used.
"""
from __future__ import annotations

import argparse
import errno
import hashlib
import html
import http.client
import http.cookiejar
import json
import os
import re
import shutil
import socket
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from email.message import Message
from pathlib import Path
from typing import Any, Callable, Optional

TOOLKIT_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = TOOLKIT_ROOT.parent
DEFAULT_OUTPUT = TOOLKIT_ROOT / "job" / "source.mp4"

DOWNLOAD_URL = "https://drive.usercontent.google.com/download"
ALLOWED_HOSTS = {"drive.google.com", "drive.usercontent.google.com", "docs.google.com"}
CHUNK_SIZE = 1024 * 1024
MAX_RETRIES = 5
TIMEOUT = 60.0
STORAGE_HEADROOM = 200 * 1024 * 1024  # keep room for transcription/render work files
MAX_CONFIRM_HOPS = 3
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) ai-lab-video-toolkit/1"

SHARE_HINT = (
    "Відкрий файл у Google Drive → «Поділитися» (Share) → «Загальний доступ» (General access) → "
    "«Усі, хто має посилання» (Anyone with the link), роль «Читач» (Viewer) → «Копіювати посилання» "
    "і надішли нове посилання сюди."
)


# --------------------------------------------------------------------------- errors

class DriveError(RuntimeError):
    """Participant-facing error. Messages never contain full file IDs or tokens."""

    code = "DRIVE_ERROR"


class DriveLinkError(DriveError):
    code = "BAD_LINK"


class DriveFolderError(DriveError):
    code = "FOLDER_LINK"


class DriveNotPublicError(DriveError):
    code = "NOT_SHARED_WITH_LINK"


class DriveQuotaError(DriveError):
    code = "DOWNLOAD_QUOTA_EXCEEDED"


class DriveNotVideoError(DriveError):
    code = "NOT_A_VIDEO"


class DriveNotMediaError(DriveError):
    code = "NOT_A_MEDIA_FILE"


class DriveStorageError(DriveError):
    code = "INSUFFICIENT_STORAGE"


class DriveIntegrityError(DriveError):
    code = "INTEGRITY_CHECK_FAILED"


class DriveNetworkError(DriveError):
    code = "NETWORK_ERROR"


class DriveOutputError(DriveError):
    code = "UNSAFE_OUTPUT_PATH"


class _Retryable(Exception):
    def __init__(self, status: int):
        super().__init__(f"HTTP {status}")
        self.status = status


# --------------------------------------------------------------------------- links

_ID_RE = re.compile(r"^[A-Za-z0-9_-]{20,}$")


def mask_id(file_id: str) -> str:
    return f"{file_id[:4]}…" if len(file_id) > 4 else "…"


def redact(text: str, *secrets: str) -> str:
    """Remove URLs, confirm/uuid tokens and the given values (e.g. the file ID)."""
    out = str(text)
    for secret in secrets:
        if secret and len(secret) >= 4:
            out = out.replace(secret, mask_id(secret))
    out = re.sub(r"https?://\S+", "[URL]", out)
    return re.sub(r"(?i)((?:confirm|uuid|at|resourcekey)=)[^&\s\"']+", r"\1[REDACTED]", out)


@dataclass(frozen=True)
class DriveLink:
    file_id: str
    resource_key: str = ""


def parse_link(value: str) -> DriveLink:
    """Return the file ID (and resourcekey) from a Drive share link or a bare ID."""
    value = (value or "").strip().strip("<>\"'")
    if _ID_RE.match(value):
        return DriveLink(value)
    if value.startswith(("drive.google.com", "docs.google.com", "drive.usercontent.google.com")):
        value = "https://" + value
    parsed = urllib.parse.urlparse(value)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in {"http", "https"} or host not in ALLOWED_HOSTS:
        raise DriveLinkError(
            "Це не схоже на посилання Google Drive. Надішли посилання виду "
            "https://drive.google.com/file/d/…/view?usp=sharing (кнопка «Копіювати посилання»)."
        )
    query = urllib.parse.parse_qs(parsed.query)
    resource_key = (query.get("resourcekey") or [""])[0]
    path = parsed.path
    if "/folders/" in path or path.rstrip("/").endswith("/folderview"):
        raise DriveFolderError(
            "Це посилання на папку, а папки не підтримуються. Відкрий папку, натисни на потрібне відео → "
            "«Поділитися» → «Копіювати посилання» і надішли посилання на сам файл (по одному на відео)."
        )
    if host == "docs.google.com" and re.search(r"/(document|spreadsheets|presentation|forms)/", path):
        raise DriveNotVideoError("Це посилання на документ Google Docs/Sheets/Slides, а не на відеофайл.")
    match = re.search(r"/(?:file/)?d/([A-Za-z0-9_-]{20,})", path)
    if match:
        return DriveLink(match.group(1), resource_key)
    ids = query.get("id")
    if ids and _ID_RE.match(ids[0]):
        return DriveLink(ids[0], resource_key)
    raise DriveLinkError(
        "У посиланні не знайдено ідентифікатор файлу. Скопіюй посилання ще раз через «Поділитися» → "
        "«Копіювати посилання» і надішли його повністю."
    )


def download_url(link: DriveLink) -> str:
    params = {"id": link.file_id, "export": "download"}
    if link.resource_key:
        params["resourcekey"] = link.resource_key
    return f"{DOWNLOAD_URL}?{urllib.parse.urlencode(params)}"


# --------------------------------------------------------------------------- HTML pages from Google

class _FormParser:
    """Tiny regex-based reader for the virus-scan confirm form (stdlib only)."""

    FORM_RE = re.compile(r"<form\b[^>]*>.*?</form>", re.I | re.S)
    ACTION_RE = re.compile(r"""\baction\s*=\s*["']([^"']+)["']""", re.I)
    INPUT_RE = re.compile(r"<input\b[^>]*>", re.I)
    ATTR_RE = re.compile(r"""\b(name|value)\s*=\s*["']([^"']*)["']""", re.I)
    HREF_RE = re.compile(r"""href\s*=\s*["']([^"']*confirm=[^"']*)["']""", re.I)

    @classmethod
    def confirm_url(cls, page: str, base_url: str, link: DriveLink) -> Optional[str]:
        for form in cls.FORM_RE.findall(page):
            action = cls.ACTION_RE.search(form)
            if not action:
                continue
            params: dict[str, str] = {}
            for tag in cls.INPUT_RE.findall(form):
                attrs = {k.lower(): html.unescape(v) for k, v in cls.ATTR_RE.findall(tag)}
                if attrs.get("name"):
                    params[attrs["name"]] = attrs.get("value", "")
            if "confirm" in params or "download" in html.unescape(action.group(1)):
                params.setdefault("id", link.file_id)
                params.setdefault("export", "download")
                params.setdefault("confirm", "t")
                target = urllib.parse.urljoin(base_url, html.unescape(action.group(1)))
                return f"{target.split('?')[0]}?{urllib.parse.urlencode(params)}"
        href = cls.HREF_RE.search(page)
        if href:
            return urllib.parse.urljoin(base_url, html.unescape(href.group(1)))
        return None


def classify_html(page: str, final_url: str, status: int, masked: str) -> DriveError:
    """Explain why Google answered with a page instead of the file."""
    low = page.lower()
    host = (urllib.parse.urlparse(final_url).hostname or "").lower()
    if "quota" in low or "too many users have viewed or downloaded" in low:
        return DriveQuotaError(
            f"Google тимчасово блокує завантаження файлу {masked}: ліміт завантажень перевищено "
            "(забагато переглядів/завантажень за добу). Варіанти: спробувати пізніше (зазвичай до 24 годин) "
            "або зробити копію файлу у своєму Drive («Створити копію»), відкрити доступ "
            "«Усі, хто має посилання» до копії й надіслати посилання на неї."
        )
    if "/folders/" in final_url:
        return DriveFolderError("Посилання веде на папку. Надішли посилання на сам відеофайл.")
    if host == "accounts.google.com" or "servicelogin" in low or "accounts.google.com" in low[:20000] \
            or status in (401, 403) or "you need access" in low or "request access" in low:
        return DriveNotPublicError(f"Файл {masked} не відкритий за посиланням (Google просить увійти в акаунт). {SHARE_HINT}")
    if status == 404:
        return DriveNotPublicError(
            f"Google не знайшов файл {masked} або доступ до нього обмежений. Перевір, що файл не видалений "
            f"і посилання скопійоване повністю. {SHARE_HINT}"
        )
    return DriveNotPublicError(
        f"Замість відео Google повернув вебсторінку (файл {masked}). Найчастіша причина — файл не відкритий "
        f"за посиланням. {SHARE_HINT}"
    )


# --------------------------------------------------------------------------- video checks

VIDEO_EXTENSIONS = {"mp4", "mov", "m4v", "mkv", "webm", "avi", "3gp", "mts", "ts"}


def sniff_video(head: bytes) -> Optional[str]:
    """Return a container name from the first bytes, or None if it is not a known video."""
    if len(head) >= 12 and head[4:8] == b"ftyp":
        brand = head[8:12]
        if brand.startswith(b"qt"):
            return "mov"
        if brand.startswith(b"3g"):
            return "3gp"
        if brand in {b"M4A ", b"M4B ", b"M4P "}:
            return None  # audio-only MPEG-4
        return "mp4"
    if len(head) >= 8 and head[4:8] in {b"moov", b"mdat", b"wide", b"free", b"skip"}:
        return "mov"
    if head[:4] == b"\x1aE\xdf\xa3":
        return "webm" if b"webm" in head[:64] else "mkv"
    if head[:4] == b"RIFF" and head[8:12] == b"AVI ":
        return "avi"
    if len(head) >= 377 and head[0] == 0x47 and head[188] == 0x47 and head[376] == 0x47:
        return "ts"
    if len(head) >= 197 and head[4] == 0x47 and head[196] == 0x47:
        return "mts"
    return None


def looks_like_html(head: bytes) -> bool:
    sample = head[:512].lstrip().lower()
    return sample.startswith((b"<!doctype html", b"<html", b"<head", b"<meta", b"<!--"))


def probe_video(path: Path, runner: Callable[..., Any] = subprocess.run) -> dict[str, Any]:
    """Validate with ffprobe when available, else with the file signature."""
    with path.open("rb") as handle:
        head = handle.read(4096)
    if looks_like_html(head):
        raise DriveNotPublicError(f"Замість відео завантажилась вебсторінка. {SHARE_HINT}")
    if shutil.which("ffprobe"):
        try:
            proc = runner(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type:format=duration,format_name",
                           "-of", "json", str(path)], capture_output=True, text=True, timeout=120)
        except (OSError, subprocess.TimeoutExpired):
            proc = None
        if proc is not None:
            if proc.returncode != 0:
                raise DriveNotVideoError("Файл завантажився, але ffprobe не може його прочитати як відео "
                                         "(пошкоджений або це не відеофайл).")
            data = json.loads(proc.stdout or "{}")
            kinds = {s.get("codec_type") for s in data.get("streams", [])}
            if "video" not in kinds:
                raise DriveNotVideoError("У файлі немає відеодоріжки. Надішли посилання саме на відеофайл.")
            fmt = data.get("format", {})
            return {"checked_with": "ffprobe", "container": fmt.get("format_name", ""),
                    "duration_seconds": float(fmt.get("duration") or 0), "has_audio": "audio" in kinds}
    container = sniff_video(head)
    if not container:
        raise DriveNotVideoError("Завантажений файл не схожий на відео (MP4/MOV/MKV/WebM/AVI). "
                                 "Надішли посилання саме на відеофайл.")
    return {"checked_with": "signature", "container": container}


def sniff_image(head: bytes) -> Optional[str]:
    """GIF/PNG/JPEG signature, or None."""
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if head[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if head[:3] == b"\xff\xd8\xff":
        return "jpeg"
    return None


def probe_media(path: Path, runner: Callable[..., Any] = subprocess.run) -> dict[str, Any]:
    """Mode for overlay assets (Meme & GIF Studio): a video OR a GIF/PNG/JPEG picture.

    Pictures are recognised by their signature here; the full format/decoder checks run later in
    media_assets.inspect_media. Everything else goes through the normal video check.
    """
    with path.open("rb") as handle:
        head = handle.read(4096)
    if looks_like_html(head):
        raise DriveNotPublicError(f"Замість файлу завантажилась вебсторінка. {SHARE_HINT}")
    image = sniff_image(head)
    if image:
        return {"checked_with": "signature", "container": image, "kind": "image"}
    try:
        info = probe_video(path, runner)
    except DriveNotVideoError:
        raise DriveNotMediaError("Файл не схожий ні на відео, ні на картинку (GIF/PNG/JPEG). "
                                 "Надішли посилання саме на медіафайл.") from None
    return {**info, "kind": "video"}


PROBES: dict[str, Callable[[Path], dict[str, Any]]] = {"video": probe_video, "media": probe_media}


# --------------------------------------------------------------------------- output safety

def part_path(output: Path, file_id: str) -> Path:
    """Partial download next to the output, tied to the file ID so another link never resumes it."""
    tag = hashlib.sha256(file_id.encode()).hexdigest()[:8]
    return output.with_name(f"{output.name}.{tag}.part")


def ensure_private_output(output: Path, repo_root: Path = REPO_ROOT, *extra: Path) -> None:
    """Refuse destinations inside the repository that Git does not ignore (tracked files included)."""
    repo = repo_root.resolve()
    for candidate in (Path(output), *extra):
        candidate = candidate.resolve()
        try:
            candidate.relative_to(repo)
        except ValueError:
            continue  # outside the repository checkout
        try:
            ignored = subprocess.run(["git", "-C", str(repo_root), "check-ignore", "-q", str(candidate)],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
        except OSError:
            ignored = "job" in candidate.parts or "dist" in candidate.parts
        if not ignored:
            raise DriveOutputError(
                f"Відмовляюсь зберігати відео у шлях, який може потрапити в Git: {candidate.name}. "
                "Використай ігноровану папку VIDEO-EDITING-TOOLKIT/job/."
            )


# --------------------------------------------------------------------------- downloader

@dataclass
class DownloadResult:
    path: Path
    original_name: str
    size_bytes: int
    sha256: str
    attempts: int
    resumed: bool
    video: dict[str, Any]

    def manifest(self, file_id: str) -> dict[str, Any]:
        return {
            "source": "google-drive-link",
            "file_id_masked": mask_id(file_id),
            "original_name": self.original_name,
            "size_bytes": self.size_bytes,
            "sha256": self.sha256,
            "attempts": self.attempts,
            "resumed": self.resumed,
            "video": self.video,
            "local_file": self.path.name,
        }


def _ssl_context() -> ssl.SSLContext:
    cafile = os.environ.get("SSL_CERT_FILE") or os.environ.get("REQUESTS_CA_BUNDLE")
    if cafile and Path(cafile).is_file():
        return ssl.create_default_context(cafile=cafile)
    return ssl.create_default_context()


def build_opener() -> urllib.request.OpenerDirector:
    # The default ProxyHandler honours HTTPS_PROXY of the cloud session; cookies keep the
    # confirm step of large files working.
    return urllib.request.build_opener(urllib.request.HTTPSHandler(context=_ssl_context()),
                                       urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))


def _filename(headers: Message) -> str:
    disposition = headers.get("Content-Disposition", "") or ""
    star = re.search(r"filename\*\s*=\s*(?:UTF-8|utf-8)''([^;]+)", disposition)
    if star:
        return urllib.parse.unquote(star.group(1)).strip('"')
    plain = re.search(r'filename\s*=\s*"?([^";]+)"?', disposition)
    return plain.group(1) if plain else ""


def _total_size(status: int, headers: Message, offset: int) -> Optional[int]:
    if status == 206:
        match = re.match(r"bytes (\d+)-\d+/(\d+)", headers.get("Content-Range", "") or "")
        if not match or int(match.group(1)) != offset:
            raise DriveIntegrityError("Google повернув неочікуваний діапазон байтів під час докачування.")
        return int(match.group(2))
    length = headers.get("Content-Length")
    return int(length) if length and length.isdigit() else None


class DriveFetcher:
    def __init__(self, *, opener: Optional[urllib.request.OpenerDirector] = None, chunk_size: int = CHUNK_SIZE,
                 max_retries: int = MAX_RETRIES, timeout: float = TIMEOUT, sleep: Callable[[float], None] = time.sleep,
                 disk_usage: Callable[[Path], Any] = shutil.disk_usage,
                 headroom: int = STORAGE_HEADROOM, log: Callable[[str], None] = lambda msg: print(msg, file=sys.stderr)):
        self.opener = opener or build_opener()
        self.chunk_size = chunk_size
        self.max_retries = max_retries
        self.timeout = timeout
        self.sleep = sleep
        self.disk_usage = disk_usage
        self.headroom = headroom
        self.log = log

    def _open(self, url: str, offset: int):
        headers = {"User-Agent": USER_AGENT, "Accept-Encoding": "identity"}
        if offset:
            headers["Range"] = f"bytes={offset}-"
        try:
            return self.opener.open(urllib.request.Request(url, headers=headers), timeout=self.timeout)
        except urllib.error.HTTPError as exc:
            if exc.code in {408, 429, 500, 502, 503, 504}:
                raise _Retryable(exc.code) from None
            if exc.code == 416 and offset:
                raise _Retryable(416) from None
            return exc  # 4xx pages carry the explanation; classified below

    def _check_space(self, folder: Path, needed: int) -> None:
        free = self.disk_usage(folder).free
        if free < needed + self.headroom:
            raise DriveStorageError(
                f"Недостатньо місця в хмарній сесії: потрібно ≈{(needed + self.headroom) / 1e9:.2f} ГБ "
                f"(файл + запас для монтажу), вільно {free / 1e9:.2f} ГБ. Видали старі файли з "
                "VIDEO-EDITING-TOOLKIT/job/ або почни нову сесію."
            )

    def download(self, source: str, output: Path, *, overwrite: bool = False, max_bytes: Optional[int] = None,
                 repo_root: Path = REPO_ROOT, probe: Callable[[Path], dict[str, Any]] = probe_video) -> DownloadResult:
        link = parse_link(source)
        masked = mask_id(link.file_id)
        output = Path(output)
        part = part_path(output, link.file_id)
        ensure_private_output(output, repo_root, part)
        if output.exists() and not overwrite:
            raise DriveOutputError(f"Файл {output.name} уже існує. Додай --overwrite або вкажи інший --out.")
        output.parent.mkdir(parents=True, exist_ok=True)
        self._check_space(output.parent, 0)
        written = part.stat().st_size if part.exists() else 0
        resumed = written > 0
        if resumed:
            self.log(f"Знайдено незавершене завантаження ({written} байт) — докачую.")

        url = download_url(link)
        hops = 0
        attempt = 0
        total: Optional[int] = None
        name = ""
        keep_part = False
        try:
            with part.open("ab") as handle:
                while True:
                    attempt += 1
                    try:
                        response = self._open(url, written)
                        with response:
                            status = getattr(response, "status", None) or response.getcode()
                            headers = response.headers
                            ctype = (headers.get("Content-Type", "") or "").lower()
                            first = response.read(self.chunk_size) if status < 400 else response.read(200_000)
                            if status >= 400 or "text/html" in ctype or looks_like_html(first):
                                page = (first + (response.read(200_000) if status < 400 else b"")).decode("utf-8", "replace")
                                final_url = response.geturl() if hasattr(response, "geturl") else url
                                confirm = _FormParser.confirm_url(page, final_url, link) if status < 400 else None
                                if confirm and hops < MAX_CONFIRM_HOPS and \
                                        (urllib.parse.urlparse(confirm).hostname or "") in ALLOWED_HOSTS:
                                    hops += 1
                                    self.log("Великий файл: Google показав сторінку перевірки на віруси — підтверджую завантаження.")
                                    url = confirm
                                    attempt -= 1
                                    continue
                                raise classify_html(page, final_url, status, masked)
                            if written and status == 200:
                                self.log("Сервер не підтримав докачування — починаю файл спочатку.")
                                handle.seek(0)
                                handle.truncate()
                                written, resumed = 0, False
                            if status == 206:
                                resumed = True
                            size = _total_size(status, headers, written)
                            if size is not None:
                                if total is not None and size != total:
                                    raise DriveIntegrityError("Розмір файлу змінився під час завантаження. Спробуй ще раз.")
                                total = size
                                if max_bytes is not None and size > max_bytes:
                                    raise DriveStorageError(
                                        f"Файл завеликий: {size / 1e6:.0f} МБ, ліміт {max_bytes / 1e6:.0f} МБ.")
                                self._check_space(output.parent, size - written)
                            name = name or _filename(headers)
                            chunk = first
                            while chunk:
                                if total is not None and written + len(chunk) > total:
                                    raise DriveIntegrityError("Google надіслав більше байтів, ніж заявлений розмір файлу.")
                                handle.write(chunk)
                                written += len(chunk)
                                chunk = response.read(self.chunk_size)
                            handle.flush()
                        if total is not None and written < total:
                            raise http.client.IncompleteRead(b"", total - written)
                        break
                    except _Retryable as exc:
                        if exc.status == 416:  # leftover .part is complete or stale: start over
                            handle.seek(0)
                            handle.truncate()
                            written = 0
                        if attempt > self.max_retries:
                            keep_part = True
                            raise DriveNetworkError(
                                f"Google Drive не відповідає (HTTP {exc.status}) після {self.max_retries} повторів. "
                                "Спробуй ще раз за кілька хвилин — завантаження продовжиться з місця зупинки.") from None
                        self._backoff(attempt)
                    except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError,
                            http.client.HTTPException) as exc:
                        handle.flush()
                        if attempt > self.max_retries:
                            keep_part = True
                            raise DriveNetworkError(
                                f"Зв'язок переривався забагато разів ({type(exc).__name__}); отримано {written} байт. "
                                "Запусти команду ще раз — завантаження продовжиться з місця зупинки.") from None
                        self.log(f"Зв'язок перервався на {written} байтах ({type(exc).__name__}) — продовжую.")
                        self._backoff(attempt)
                os.fsync(handle.fileno())

            actual = part.stat().st_size
            if actual == 0:
                raise DriveIntegrityError("Google повернув порожній файл.")
            if total is not None and actual != total:
                raise DriveIntegrityError(f"Розмір не збігається: очікувалось {total} байт, отримано {actual}.")
            video = probe(part)
            sha = hashlib.sha256()
            with part.open("rb") as handle:
                for block in iter(lambda: handle.read(self.chunk_size), b""):
                    sha.update(block)
            os.replace(part, output)
            return DownloadResult(output, name, actual, sha.hexdigest(), attempt, resumed, video)
        except OSError as exc:
            if exc.errno in (errno.ENOSPC, errno.EDQUOT):
                raise DriveStorageError("Під час завантаження закінчилось місце на диску хмарної сесії.") from None
            raise DriveError(f"Помилка запису файлу: {type(exc).__name__}") from None
        finally:
            if not keep_part and part.exists():
                part.unlink()

    def _backoff(self, attempt: int) -> None:
        self.sleep(min(2.0 ** (attempt - 1), 30.0))


def fetch(source: str, output: Path, *, overwrite: bool = False, max_bytes: Optional[int] = None,
          manifest: Optional[Path] = None, fetcher: Optional[DriveFetcher] = None,
          repo_root: Path = REPO_ROOT, kind: str = "video") -> DownloadResult:
    """High-level entry point: errors are redacted (no URLs, tokens or full file IDs).

    kind="video" (default, the source video of an edit) or kind="media" (an overlay asset:
    a video, GIF, PNG or JPEG).
    """
    if kind not in PROBES:
        raise ValueError(f"kind must be one of {sorted(PROBES)}")
    fetcher = fetcher or DriveFetcher()
    file_id = ""
    try:
        file_id = parse_link(source).file_id
        result = fetcher.download(source, output, overwrite=overwrite, max_bytes=max_bytes, repo_root=repo_root,
                                  probe=PROBES[kind])
    except DriveError as exc:
        raise type(exc)(redact(str(exc), file_id)) from None
    if manifest:
        ensure_private_output(Path(manifest), repo_root)
        manifest.parent.mkdir(parents=True, exist_ok=True)
        manifest.write_text(json.dumps(result.manifest(file_id), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result


# --------------------------------------------------------------------------- CLI

def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("link", help="Посилання Google Drive на файл (доступ «Усі, хто має посилання») або ID файлу")
    parser.add_argument("--out", default=str(DEFAULT_OUTPUT), help="Куди зберегти (лише ігнорована Git папка, типово job/source.mp4)")
    parser.add_argument("--manifest", help="JSON-звіт про завантаження (розмір, sha256, перевірка відео)")
    parser.add_argument("--overwrite", action="store_true", help="Перезаписати наявний файл")
    parser.add_argument("--max-size-mb", type=float, help="Не завантажувати файли, більші за цей розмір")


def run(args: argparse.Namespace) -> int:
    max_bytes = int(args.max_size_mb * 1_000_000) if args.max_size_mb else None
    result = fetch(args.link, Path(args.out), overwrite=args.overwrite, max_bytes=max_bytes,
                   manifest=Path(args.manifest) if args.manifest else None)
    info = result.video
    duration = f", {info['duration_seconds']:.1f} с" if info.get("duration_seconds") else ""
    print(f"OK: {result.path} — {result.size_bytes / 1e6:.1f} МБ{duration}, відео перевірено ({info['checked_with']}). "
          f"Оригінальна назва: {result.original_name or 'невідома'}.")
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Download a video from a Google Drive 'Anyone with the link' share link")
    add_arguments(parser)
    args = parser.parse_args(argv)
    try:
        return run(args)
    except DriveError as exc:
        print(f"ERROR [{exc.code}]: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
