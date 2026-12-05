"""Add an overlay asset from one of four sources (Meme & GIF Studio, `asset-add`).

Sources, detected from the argument:
1. a local file path (whatever reached the cloud session: an attached file, a Remote Control
   folder, a file Claude saved) -> media_assets.import_file, exactly like `asset-import`;
2. a Google Drive "Anyone with the link" file link -> drive_fetch (kind="media": video, GIF,
   PNG or JPEG), then the normal validation;
3. a YouTube or TikTok link to ONE public video -> yt-dlp (optional dependency, pinned in
   requirements-social.txt), then FFmpeg to MP4 (H.264/AAC), then the normal validation;
4. any other https link -> direct file download through media_providers.SecureHttpClient
   (HTTPS only, public IP addresses only, every redirect re-validated, Content-Type and
   magic bytes, size cap). An HTML page is accepted only through its declared og:video /
   og:image preview (one hop; the preview itself must be a file).
Instagram links are refused (owner decision 2026-12-05).

Every download lands in the git-ignored asset store (normally VIDEO-EDITING-TOOLKIT/job/assets/)
as a `.part` file and is registered by media_assets.register_download with the same checks as a
participant's own file (magic bytes, FFprobe, full decode, limits, sha256, manifest).
Rights: without --confirm-rights the asset is `license_status: unknown` and export warns.

Social downloads: no login, no cookies or browser-cookie extraction, no passwords, no
impersonation or other bypassing of bot checks, private, age-restricted, live or DRM content;
single item only (no playlists, channels or profiles); duration and size caps.
"""
from __future__ import annotations

import html.parser
import os
import re
import secrets
import shutil
import socket
import subprocess
import tempfile
import urllib.parse
from pathlib import Path
from typing import Any, Callable

import drive_fetch
import media_assets
import media_providers
from media_errors import (E_DOWNLOAD_LIMIT, E_HOST_NOT_ALLOWED, E_PROVIDER_RATE_LIMIT, E_PROVIDER_RESPONSE,
                          E_PROVIDER_TIMEOUT, E_SCHEMA, MediaError)

E_SOURCE_NOT_SUPPORTED = "E_SOURCE_NOT_SUPPORTED"
E_SOURCE_NOT_A_FILE = "E_SOURCE_NOT_A_FILE"
E_SOURCE_FORBIDDEN = "E_SOURCE_FORBIDDEN"
E_SOURCE_NOT_FOUND = "E_SOURCE_NOT_FOUND"
E_SOCIAL_UNAVAILABLE = "E_SOCIAL_UNAVAILABLE"
E_SOCIAL_LOGIN_REQUIRED = "E_SOCIAL_LOGIN_REQUIRED"
E_SOCIAL_BLOCKED = "E_SOCIAL_BLOCKED"
E_SOCIAL_RESTRICTED = "E_SOCIAL_RESTRICTED"
E_SOCIAL_PLAYLIST = "E_SOCIAL_PLAYLIST"
E_SOCIAL_FAILED = "E_SOCIAL_FAILED"

MB = 1024 * 1024
DEFAULT_MAX_MB = 200
DEFAULT_MAX_SECONDS = 300
HTML_MAX_BYTES = 2 * MB
CHUNK = 64 * 1024
SNIFF_BYTES = 4096
DIRECT_ACCEPT = "image/gif, image/png, image/jpeg, video/mp4, video/quicktime, video/webm, text/html;q=0.5, */*;q=0.1"
FFMPEG_TIMEOUT = 900

HINT = media_assets.SELF_DOWNLOAD_HINT
SOCIAL_TERMS_NOTE = ("Умови YouTube і TikTok загалом забороняють завантаження сторонніми інструментами. "
                     "Відповідальність за використання кліпу — на учасникові: краще власний контент або "
                     "письмовий дозвіл автора.")

# Declared Content-Type -> containers that may carry it. Generic types rely on magic bytes only.
CTYPE_CONTAINERS = {
    "image/gif": {"gif"}, "image/png": {"png"}, "image/jpeg": {"jpeg"}, "image/jpg": {"jpeg"},
    "image/pjpeg": {"jpeg"}, "video/mp4": {"mp4", "mov"}, "video/x-m4v": {"mp4", "mov"},
    "video/quicktime": {"mov", "mp4"}, "video/webm": {"webm"},
}
GENERIC_CTYPES = {"", "application/octet-stream", "binary/octet-stream", "application/binary",
                  "application/force-download", "application/download", "application/x-download"}
HTML_CTYPES = {"text/html", "application/xhtml+xml"}


def _env_number(name: str, default: float) -> float:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise MediaError(E_SCHEMA, f"{name} must be a number") from exc
    if value <= 0:
        raise MediaError(E_SCHEMA, f"{name} must be positive")
    return value


def default_max_bytes() -> int:
    """AI_LAB_ASSET_MAX_MB (default 200 MB), never above the import limit."""
    value = int(_env_number("AI_LAB_ASSET_MAX_MB", DEFAULT_MAX_MB) * MB)
    return min(value, media_assets.LIMITS["max_size_bytes"])


def default_max_seconds() -> float:
    """AI_LAB_ASSET_MAX_SECONDS (default 300 s) for social videos, never above the import limit."""
    return min(_env_number("AI_LAB_ASSET_MAX_SECONDS", DEFAULT_MAX_SECONDS), media_assets.LIMITS["max_duration_seconds"])


# --------------------------------------------------------------------------- detection

_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.\-]*:")
_BARE_HOST_RE = re.compile(r"^(?:www\.|m\.|vm\.|vt\.)?(?:drive\.google\.com|docs\.google\.com|youtube\.com|youtu\.be|"
                           r"tiktok\.com|instagram\.com)(?:/|$)", re.I)


def detect_source(value: str) -> dict[str, Any]:
    """Return {"source_type": local|drive|social|url, ...}. Raises for refused or malformed links."""
    if not isinstance(value, str) or not value.strip():
        raise MediaError(E_SCHEMA, "Вкажи шлях до файлу або посилання")
    text = value.strip().strip("<>\"'")
    if _BARE_HOST_RE.match(text):
        text = "https://" + text
    if not _SCHEME_RE.match(text) or re.match(r"^[A-Za-z]:[\\/]", text):  # also Windows drive letters
        return {"source_type": "local", "platform": "local", "path": text}
    scheme = text.split(":", 1)[0].lower()
    if scheme not in {"http", "https"}:
        raise MediaError(E_SCHEMA, "Підтримуються лише посилання https:// або шлях до файлу в сесії")
    info = media_assets.classify_url(text)
    if info["source_type"] == "refused":
        raise MediaError(E_SOURCE_NOT_SUPPORTED, media_assets.INSTAGRAM_REFUSAL)
    if info["source_type"] == "url" and scheme != "https":
        raise MediaError(E_HOST_NOT_ALLOWED, "Пряме посилання має починатися з https:// (незахищені http-посилання "
                                             "не завантажуються)")
    result = {"source_type": info["source_type"], "platform": info["platform"], "url": text}
    if info["source_type"] == "social":
        result["url"] = social_single_item_url(text, info["platform"])
    return result


_YT_ID = r"[A-Za-z0-9_-]{6,20}"


def social_single_item_url(url: str, platform: str) -> str:
    """Canonical URL of ONE video; playlists, channels and profiles are refused."""
    parts = urllib.parse.urlsplit(url)
    host = (parts.hostname or "").lower()
    path = parts.path.rstrip("/")
    query = urllib.parse.parse_qs(parts.query)
    refuse = MediaError(E_SOCIAL_PLAYLIST, "Можна додати лише одне конкретне відео (не плейлист, канал чи профіль). "
                                           "Відкрий потрібне відео й скопіюй посилання саме на нього.")
    if platform == "youtube":
        if host.endswith("youtu.be"):
            match = re.fullmatch(rf"/({_YT_ID})", path)
            if match:
                return f"https://youtu.be/{match.group(1)}"
            raise refuse
        if path == "/watch" and query.get("v") and re.fullmatch(_YT_ID, query["v"][0]):
            return f"https://www.youtube.com/watch?v={query['v'][0]}"
        match = re.fullmatch(rf"/(shorts|embed|live)/({_YT_ID})", path)
        if match:
            return f"https://www.youtube.com/{match.group(1)}/{match.group(2)}"
        raise refuse
    if platform == "tiktok":
        if re.fullmatch(r"/@[\w.\-]+/video/\d{5,25}", path):
            return f"https://www.tiktok.com{path}"
        if host.split(".")[0] in {"vm", "vt"} and re.fullmatch(r"/[A-Za-z0-9]{5,20}", path):
            return f"https://{host}{path}/"
        if re.fullmatch(r"/t/[A-Za-z0-9]{5,20}", path):
            return f"https://www.tiktok.com{path}/"
        raise refuse
    raise MediaError(E_SOURCE_NOT_SUPPORTED, "Ця соцмережа не підтримується. " + HINT)


# --------------------------------------------------------------------------- direct links


class _MetaParser(html.parser.HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.meta: dict[str, str] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "meta":
            return
        values = {k.lower(): (v or "") for k, v in attrs}
        key = (values.get("property") or values.get("name") or "").lower()
        if key and values.get("content") and key not in self.meta:
            self.meta[key] = values["content"].strip()


def page_media(html_text: str, base_url: str) -> tuple[str, str] | None:
    """(kind, absolute URL) of a page's declared preview video or image, if any."""
    parser = _MetaParser()
    try:
        parser.feed(html_text)
    except Exception:  # malformed HTML: use what was parsed so far
        pass
    for key, kind in (("og:video:secure_url", "video"), ("og:video:url", "video"), ("og:video", "video"),
                      ("twitter:player:stream", "video"), ("og:image:secure_url", "image"),
                      ("og:image:url", "image"), ("og:image", "image"), ("twitter:image", "image")):
        value = parser.meta.get(key)
        if value:
            return kind, urllib.parse.urljoin(base_url, value)
    return None


def _looks_like_html(head: bytes) -> bool:
    sample = head[:1024].lstrip().lower()
    return sample.startswith((b"<!doctype html", b"<html", b"<head", b"<meta", b"<!--", b"<?xml", b"<body", b"<script"))


class _SocialRedirect(Exception):
    def __init__(self, url: str, platform: str):
        super().__init__(url)
        self.url = url
        self.platform = platform


def _status_error(status: int, headers: Any) -> MediaError:
    if status in (401, 403):
        return MediaError(E_SOURCE_FORBIDDEN, f"Сайт не дає завантажити файл без входу або блокує запит (HTTP {status}). "
                                              + HINT)
    if status in (404, 410):
        return MediaError(E_SOURCE_NOT_FOUND, f"За посиланням нічого не знайдено (HTTP {status}). Перевір, що посилання "
                                              "скопійоване повністю.")
    if status == 429:
        return MediaError(E_PROVIDER_RATE_LIMIT, "Сайт тимчасово обмежив запити (HTTP 429). Спробуй пізніше або додай "
                                                 "файл через Google Drive.")
    return MediaError(E_PROVIDER_RESPONSE, f"Сайт відповів неочікувано (HTTP {status}). " + HINT)


def _read(response: Any, size: int) -> bytes:
    try:
        return response.read(size)
    except (TimeoutError, socket.timeout) as exc:
        raise MediaError(E_PROVIDER_TIMEOUT, "Сайт перестав відповідати під час завантаження. Спробуй ще раз.") from exc


def _guard_hop(url: str) -> None:
    """Runs before every request of a direct download (also after redirects); never contacts these hosts."""
    info = media_assets.classify_url(url)
    if info["source_type"] == "refused":
        raise MediaError(E_SOURCE_NOT_SUPPORTED, media_assets.INSTAGRAM_REFUSAL)
    if info["source_type"] == "social":
        raise _SocialRedirect(url, info["platform"])
    if info["source_type"] == "drive":
        raise MediaError(E_SOURCE_NOT_SUPPORTED, "Посилання веде на Google Drive — надішли саме посилання Google Drive "
                                                 "(«Поділитися» → «Копіювати посилання»).")


def fetch_direct(url: str, staged: Path, *, client: media_providers.SecureHttpClient, max_bytes: int,
                 allow_page: bool = True) -> dict[str, Any]:
    """Download a direct file link (or a page's og:video/og:image) to `staged`. Returns details."""
    status, response, final_url = client.open(url, accept=DIRECT_ACCEPT, before_request=_guard_hop)
    try:
        if not 200 <= status < 300:
            raise _status_error(status, getattr(response, "headers", None))
        headers = getattr(response, "headers", None) or {}
        ctype = ((headers.get("Content-Type") if hasattr(headers, "get") else "") or "").split(";")[0].strip().lower()
        length = headers.get("Content-Length") if hasattr(headers, "get") else None
        if length and str(length).isdigit() and int(length) > max_bytes and ctype not in HTML_CTYPES:
            raise MediaError(E_DOWNLOAD_LIMIT, f"Файл завеликий: {int(length) / MB:.0f} МБ, ліміт {max_bytes / MB:.0f} МБ.")
        head = _read(response, SNIFF_BYTES)
        if ctype in HTML_CTYPES or _looks_like_html(head):
            if not allow_page:
                raise MediaError(E_SOURCE_NOT_A_FILE, "Прев'ю сторінки веде на іншу вебсторінку, а не на файл. "
                                                      "Надішли пряме посилання на GIF/картинку/відео або сам файл.")
            body = head
            while len(body) < HTML_MAX_BYTES:
                chunk = _read(response, CHUNK)
                if not chunk:
                    break
                body += chunk
            found = page_media(body[:HTML_MAX_BYTES].decode("utf-8", "replace"), final_url)
            if not found:
                raise MediaError(E_SOURCE_NOT_A_FILE, "Це вебсторінка, а не файл, і вона не оголошує прев'ю-відео чи "
                                                      "картинку (og:video / og:image). Надішли пряме посилання на "
                                                      "файл (GIF, PNG, JPEG, MP4, MOV, WebM) або сам файл.")
            media_providers._close(response)
            details = fetch_direct(found[1], staged, client=client, max_bytes=max_bytes, allow_page=False)
            details.update({"method": f"page-og-{found[0]}", "page_url": final_url})
            return details
        if not head:
            raise MediaError(media_assets.E_CORRUPT_MEDIA, "Сайт повернув порожній файл.")
        if ctype not in GENERIC_CTYPES and not ctype.startswith(("image/", "video/")):
            raise MediaError(E_SOURCE_NOT_A_FILE, f"За посиланням не медіафайл (тип «{ctype[:60]}»). Підтримуються GIF, "
                                                  "PNG, JPEG, MP4, MOV і WebM.")
        container = media_assets.sniff_bytes(head)  # raises E_UNSUPPORTED_FORMAT for anything else
        if ctype in CTYPE_CONTAINERS and container not in CTYPE_CONTAINERS[ctype]:
            raise MediaError(media_assets.E_FORMAT_MISMATCH, f"Сайт називає файл «{ctype}», але вміст — "
                                                             f"{container.upper()}. Такий файл не додається.")
        total = 0
        with staged.open("xb") as sink:
            chunk = head
            while chunk:
                total += len(chunk)
                if total > max_bytes:
                    raise MediaError(E_DOWNLOAD_LIMIT, f"Файл більший за ліміт {max_bytes / MB:.0f} МБ.")
                sink.write(chunk)
                chunk = _read(response, CHUNK)
        os.chmod(staged, 0o600)
        return {"container": container, "content_type": ctype, "final_url": final_url, "size_bytes": total,
                "method": "direct", "page_url": None}
    finally:
        media_providers._close(response)


def _filename_from_url(url: str, container: str) -> str:
    name = Path(urllib.parse.unquote(urllib.parse.urlsplit(url).path)).name or f"link.{container}"
    return media_assets.sanitize_filename(name)


# --------------------------------------------------------------------------- social (yt-dlp)


def _default_ydl_factory(options: dict[str, Any]):
    try:
        import yt_dlp  # type: ignore[import-not-found]
    except ImportError as exc:
        raise MediaError(E_SOCIAL_UNAVAILABLE, "Завантажувач YouTube/TikTok (yt-dlp) не встановлений у цій сесії. "
                                               "Запусти bash VIDEO-EDITING-TOOLKIT/scripts/setup_cloud_environment.sh "
                                               "і команди через VIDEO-EDITING-TOOLKIT/.venv/bin/python. "
                                               + HINT) from exc
    return yt_dlp.YoutubeDL(options)


class _QuietLogger:
    def debug(self, msg: str) -> None:
        pass

    info = warning = debug

    def error(self, msg: str) -> None:
        pass


def ydl_options(workdir: Path, max_bytes: int) -> dict[str, Any]:
    """yt-dlp options. Nothing here logs in, reads cookies or bypasses a platform check."""
    return {
        "outtmpl": {"default": str(workdir / "download.%(ext)s")},
        "format": ("bv*[vcodec^=avc1][height<=1920]+ba[acodec^=mp4a]/b[vcodec^=avc1][ext=mp4][height<=1920]/"
                   "bv*[height<=1920]+ba/b[height<=1920]/b"),
        "merge_output_format": "mp4",
        "noplaylist": True,
        "max_filesize": max_bytes,
        "age_limit": 17,              # skip content marked 18+
        "cookiefile": None,
        "cookiesfrombrowser": None,
        "username": None,
        "password": None,
        "usenetrc": False,
        "allow_unplayable_formats": False,  # never DRM-protected formats
        "geo_bypass": False,
        "restrictfilenames": True,
        "overwrites": True,
        "continuedl": False,
        "writesubtitles": False,
        "writethumbnail": False,
        "writeinfojson": False,
        "socket_timeout": 30,
        "retries": 2,
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "logger": _QuietLogger(),
    }


LOGIN_MARKERS = ("sign in", "log in", "login", "logged-in", "cookies", "private", "authentication",
                 "members-only", "members only", "join this channel", "empty media response", "not granting access")
AGE_MARKERS = ("age-restricted", "confirm your age", "age restricted", "inappropriate for some users", "age limit")
BLOCK_MARKERS = ("429", "too many requests", "403", "forbidden", "blocked", "no video formats found",
                 "unable to download webpage", "unable to extract", "impersonat", "captcha", "not available in your",
                 "geo restrict", "unavailable", "timed out", "connection")


def classify_social_error(message: str, platform: str) -> MediaError:
    low = (message or "").lower()
    name = {"youtube": "YouTube", "tiktok": "TikTok"}.get(platform, platform)
    if "drm" in low:
        return MediaError(E_SOCIAL_RESTRICTED, f"Відео в {name} захищене (DRM) — такі відео не завантажуються. " + HINT)
    if any(marker in low for marker in AGE_MARKERS):
        return MediaError(E_SOCIAL_RESTRICTED, f"Відео в {name} має вікові обмеження — такі відео не завантажуються. "
                          + HINT)
    if any(marker in low for marker in LOGIN_MARKERS):
        return MediaError(E_SOCIAL_LOGIN_REQUIRED, f"{name} вимагає вхід в акаунт або перевірку «я не робот». AI LAB "
                          "не входить в акаунти й не використовує cookies. " + HINT)
    if "max-filesize" in low or "max_filesize" in low or "larger than" in low:
        return MediaError(E_DOWNLOAD_LIMIT, "Відео більше за ліміт розміру. Обріж його сама/сам або вибери коротше.")
    if "unsupported url" in low:
        return MediaError(E_SOURCE_NOT_SUPPORTED, f"Це посилання {name} не веде на одне відео. "
                          "Скопіюй посилання саме на відео.")
    if any(marker in low for marker in BLOCK_MARKERS):
        return MediaError(E_SOCIAL_BLOCKED, f"{name} заблокував завантаження з хмарної сесії. AI LAB не обходить такі "
                          "блокування. " + HINT)
    return MediaError(E_SOCIAL_FAILED, f"Не вдалося завантажити відео з {name}. " + HINT)


def check_social_info(info: Any, platform: str, max_seconds: float, max_bytes: int) -> dict[str, Any]:
    """Refuse anything that is not one public, finished, unrestricted video within the limits."""
    if not isinstance(info, dict):
        raise MediaError(E_SOCIAL_FAILED, "Платформа не повернула даних про відео. " + HINT)
    if info.get("_type") in {"playlist", "multi_video"} or info.get("entries") is not None:
        raise MediaError(E_SOCIAL_PLAYLIST, "За посиланням кілька відео (плейлист або добірка). Можна додати лише одне "
                                            "конкретне відео.")
    if info.get("is_live") or info.get("live_status") in {"is_live", "is_upcoming", "post_live"}:
        raise MediaError(E_SOCIAL_RESTRICTED, "Прямі ефіри й ще не оброблені трансляції не завантажуються. "
                                              "Спробуй пізніше, коли запис з'явиться як звичайне відео.")
    if info.get("availability") in {"private", "premium_only", "subscriber_only", "needs_auth"}:
        raise MediaError(E_SOCIAL_LOGIN_REQUIRED, "Відео приватне або доступне лише після входу — такі відео не "
                                                  "завантажуються. " + HINT)
    age = info.get("age_limit")
    if isinstance(age, (int, float)) and age >= 18:
        raise MediaError(E_SOCIAL_RESTRICTED, "Відео має вікові обмеження (18+) — такі відео не завантажуються. " + HINT)
    if info.get("_has_drm") or any(isinstance(f, dict) and f.get("has_drm") is True
                                   for f in info.get("requested_formats") or [info]):
        raise MediaError(E_SOCIAL_RESTRICTED, "Відео захищене (DRM) — такі відео не завантажуються. " + HINT)
    duration = info.get("duration")
    if isinstance(duration, (int, float)) and duration > max_seconds:
        raise MediaError(media_assets.E_DURATION_LIMIT, f"Відео триває {duration:.0f} с, ліміт {max_seconds:.0f} с. "
                                                        "Обери коротший фрагмент або обріж відео сама/сам.")
    size = info.get("filesize") or info.get("filesize_approx")
    if isinstance(size, (int, float)) and size > max_bytes:
        raise MediaError(E_DOWNLOAD_LIMIT, f"Відео завелике (≈{size / MB:.0f} МБ, ліміт {max_bytes / MB:.0f} МБ).")
    return {
        "title": info.get("title"),
        "uploader": info.get("uploader") or info.get("channel") or info.get("creator"),
        "webpage_url": info.get("webpage_url"),
        "video_id": info.get("id"),
        "license": info.get("license"),
        "duration": duration,
    }


def _downloaded_file(result: Any, workdir: Path) -> Path:
    candidates: list[Path] = []
    if isinstance(result, dict):
        for item in result.get("requested_downloads") or []:
            if isinstance(item, dict) and item.get("filepath"):
                candidates.append(Path(item["filepath"]))
        if result.get("filepath"):
            candidates.append(Path(result["filepath"]))
    candidates += sorted(p for p in workdir.iterdir()
                         if p.is_file() and not p.name.endswith((".part", ".ytdl", ".temp")) and ".part-Frag" not in p.name)
    for path in candidates:
        if path.is_file() and not path.is_symlink() and path.resolve().parent == workdir.resolve():
            return path
    raise MediaError(E_SOCIAL_FAILED, "Завантаження не створило файл. " + HINT)


def fetch_social(url: str, platform: str, workdir: Path, *, max_bytes: int, max_seconds: float,
                 ydl_factory: Callable[[dict[str, Any]], Any] | None = None) -> tuple[Path, dict[str, Any]]:
    factory = ydl_factory or _default_ydl_factory
    options = ydl_options(workdir, max_bytes)
    ydl = factory(options)
    try:
        with ydl:
            info = ydl.extract_info(url, download=False, process=True)
            meta = check_social_info(info, platform, max_seconds, max_bytes)
            result = ydl.process_ie_result(info, download=True)
    except MediaError:
        raise
    except Exception as exc:  # yt-dlp DownloadError/ExtractorError and network errors
        raise classify_social_error(str(exc), platform) from None
    path = _downloaded_file(result, workdir)
    if path.stat().st_size > max_bytes:
        raise MediaError(E_DOWNLOAD_LIMIT, f"Відео більше за ліміт {max_bytes / MB:.0f} МБ.")
    return path, meta


def _ffprobe_streams(path: Path) -> dict[str, Any]:
    import json
    tool = shutil.which("ffprobe")
    if not tool:
        raise MediaError(media_assets.E_FFMPEG_FAILED, "ffprobe is not installed; run scripts/setup_cloud_environment.sh")
    result = subprocess.run([tool, "-v", "error", "-show_entries", "stream=codec_type,codec_name,width,height",
                             "-of", "json", str(path)], capture_output=True, text=True, timeout=60)
    if result.returncode != 0:
        raise MediaError(media_assets.E_CORRUPT_MEDIA, "Завантажене відео не читається (пошкоджений файл).")
    return json.loads(result.stdout or "{}")


def to_mp4(source: Path, output: Path) -> dict[str, Any]:
    """Remux or transcode to MP4 with H.264 video (max 1920 px per side) and AAC audio."""
    tool = shutil.which("ffmpeg")
    if not tool:
        raise MediaError(media_assets.E_FFMPEG_FAILED, "ffmpeg is not installed; run scripts/setup_cloud_environment.sh")
    streams = _ffprobe_streams(source).get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if video is None:
        raise MediaError(media_assets.E_UNSUPPORTED_FORMAT, "У завантаженому файлі немає відеодоріжки.")
    big = max(int(video.get("width") or 0), int(video.get("height") or 0)) > 1920
    copy_video = video.get("codec_name") == "h264" and not big
    command = [tool, "-hide_banner", "-nostdin", "-v", "error", "-y", "-i", str(source), "-map", "0:v:0"]
    command += ["-map", "0:a:0"] if audio else []
    if copy_video:
        command += ["-c:v", "copy"]
    else:
        command += ["-vf", "scale=w='min(iw,1920)':h='min(ih,1920)':force_original_aspect_ratio=decrease:"
                           "force_divisible_by=2", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                    "-pix_fmt", "yuv420p"]
    if audio:
        command += ["-c:a", "copy"] if audio.get("codec_name") == "aac" else ["-c:a", "aac", "-b:a", "160k"]
    command += ["-map_metadata", "-1", "-movflags", "+faststart", "-f", "mp4", str(output)]
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=FFMPEG_TIMEOUT)
    except subprocess.TimeoutExpired as exc:
        raise MediaError(media_assets.E_FFMPEG_FAILED, "Перетворення відео в MP4 не встигло за відведений час.") from exc
    if result.returncode != 0 or not output.is_file():
        raise MediaError(media_assets.E_FFMPEG_FAILED, "FFmpeg не зміг перетворити відео в MP4: "
                         + result.stderr.strip()[-300:])
    return {"video": "copy" if copy_video else "libx264", "audio": (audio or {}).get("codec_name")}


# --------------------------------------------------------------------------- entry point


def _stage_name(store: Path, prefix: str) -> Path:
    return store / f".{prefix}-{secrets.token_hex(6)}.part"


def add_asset(source: str, manifest_path: Path, *, confirm_rights: bool = False, license_status: str = "unknown",
              attribution: str | None = None, start: float | None = None, end: float | None = None,
              max_bytes: int | None = None, max_seconds: float | None = None,
              http_client: media_providers.SecureHttpClient | None = None,
              ydl_factory: Callable[[dict[str, Any]], Any] | None = None,
              drive_fetcher: drive_fetch.DriveFetcher | None = None,
              repo_root: Path = drive_fetch.REPO_ROOT) -> dict[str, Any]:
    """Detect the source, fetch it into the asset store and import it like asset-import."""
    if (start is None) != (end is None):
        raise MediaError(E_SCHEMA, "Для обрізання вкажи і --start, і --end")
    max_bytes = int(max_bytes) if max_bytes else default_max_bytes()
    max_seconds = float(max_seconds) if max_seconds else default_max_seconds()
    if max_bytes <= 0 or max_seconds <= 0:
        raise MediaError(E_SCHEMA, "Ліміти розміру й тривалості мають бути додатними")
    detected = detect_source(source)
    manifest_path = Path(manifest_path).expanduser()
    notes: list[str] = []

    if detected["source_type"] == "local":
        entry, duplicate = media_assets.import_file(Path(detected["path"]).expanduser(), manifest_path,
                                                    license_status=license_status, confirm_rights=confirm_rights,
                                                    attribution=attribution)
        method = "local-file"
    else:
        # Fail early (before any network access) on an unsafe store or a broken manifest.
        store = media_assets.ensure_store(manifest_path.parent)
        manifest_path = store / manifest_path.name
        media_assets.load_manifest(manifest_path, create=True)
        status, confirmed_at = media_assets._resolve_rights(license_status, confirm_rights)
        stamp = media_assets.now_iso()
        record: dict[str, Any] = {"license_status": status, "rights_confirmed_at": confirmed_at,
                                  "attribution": attribution, "retention": "job", "fetched_at": stamp}
        if detected["source_type"] == "url":
            try:
                staged, extension, method, extra = _add_direct(detected["url"], store, max_bytes, http_client)
                record.update(extra)
            except _SocialRedirect as redirect:
                detected = {"source_type": "social", "platform": redirect.platform,
                            "url": social_single_item_url(redirect.url, redirect.platform)}
        if detected["source_type"] == "social":
            staged, extension, method, extra = _add_social(detected["url"], detected["platform"], store, max_bytes,
                                                           max_seconds, ydl_factory)
            record.update(extra)
            notes.append(SOCIAL_TERMS_NOTE)
        elif detected["source_type"] == "drive":
            staged, extension, method, extra = _add_drive(detected["url"], store, max_bytes, drive_fetcher, repo_root)
            record.update(extra)
        entry, duplicate = media_assets.register_download(staged, manifest_path, record, extension=extension)

    trimmed = None
    if start is not None:
        trimmed, _ = media_assets.trim_asset(manifest_path, entry["asset_id"], float(start), float(end))
    if entry["license_status"] in {"unknown", "restricted"}:
        notes.append("Права не підтверджені: перед публікацією учасник має підтвердити, що кліп власний або є дозвіл "
                     "(повтори з --confirm-rights лише після такої відповіді в чаті).")
    if entry.get("retention") == "job":
        notes.append("Файл зберігається лише в ігнорованій папці job/ для цього монтажу; видали його через asset-cleanup.")
    return {"status": "DUPLICATE" if duplicate else "IMPORTED", "source_type": detected["source_type"],
            "platform": detected["platform"], "method": method, "asset": entry, "trimmed": trimmed, "notes": notes}


def _add_direct(url: str, store: Path, max_bytes: int,
                client: media_providers.SecureHttpClient | None) -> tuple[Path, str, str, dict[str, Any]]:
    client = client or media_providers.SecureHttpClient(None, timeout=30.0, user_agent="ai-lab-video-toolkit/1 (asset-add)")
    staged = _stage_name(store, "link")
    try:
        details = fetch_direct(url, staged, client=client, max_bytes=max_bytes)
    except BaseException:
        staged.unlink(missing_ok=True)
        raise
    extension = "." + media_assets.FORMATS[details["container"]]["ext"]
    page = details.get("page_url")
    record = {"provider": "direct_link", "source_platform": "web", "source_method": details["method"],
              "source_page_url": page or details["final_url"],
              "original_filename_sanitized": _filename_from_url(details["final_url"], details["container"])}
    return staged, extension, details["method"], record


def _add_social(url: str, platform: str, store: Path, max_bytes: int, max_seconds: float,
                ydl_factory: Callable[[dict[str, Any]], Any] | None) -> tuple[Path, str, str, dict[str, Any]]:
    workdir = Path(tempfile.mkdtemp(prefix=".social-", dir=str(store)))
    staged = _stage_name(store, "social")
    try:
        downloaded, meta = fetch_social(url, platform, workdir, max_bytes=max_bytes, max_seconds=max_seconds,
                                        ydl_factory=ydl_factory)
        conversion = to_mp4(downloaded, staged)
        if staged.stat().st_size > max_bytes:
            raise MediaError(E_DOWNLOAD_LIMIT, f"Відео після перетворення більше за ліміт {max_bytes / MB:.0f} МБ.")
    except BaseException:
        staged.unlink(missing_ok=True)
        raise
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
    page = meta.get("webpage_url")
    page = page if isinstance(page, str) and page.startswith("https://") else url
    title = media_assets._clean_text(meta.get("title") if isinstance(meta.get("title"), str) else None, 200)
    uploader = media_assets._clean_text(meta.get("uploader") if isinstance(meta.get("uploader"), str) else None, 200)
    record = {"provider": "social_link", "source_platform": platform, "source_method": "yt-dlp",
              "source_page_url": page, "source_title": title, "source_uploader": uploader,
              "source_license": media_assets._clean_text(meta.get("license") if isinstance(meta.get("license"), str)
                                                         else None, 100),
              "provider_asset_id": str(meta.get("video_id"))[:100] if meta.get("video_id") else None,
              "original_filename_sanitized": media_assets.sanitize_filename(f"{platform}-{meta.get('video_id') or 'video'}.mp4"),
              "conversion": conversion}
    return staged, ".mp4", "yt-dlp", record


def _add_drive(url: str, store: Path, max_bytes: int, fetcher: drive_fetch.DriveFetcher | None,
               repo_root: Path) -> tuple[Path, str, str, dict[str, Any]]:
    output = store / f".drive-{secrets.token_hex(6)}.download"
    try:
        result = drive_fetch.fetch(url, output, max_bytes=max_bytes, fetcher=fetcher, repo_root=repo_root, kind="media")
        container = media_assets.sniff_container(result.path)
    except drive_fetch.DriveError as exc:
        output.unlink(missing_ok=True)
        raise MediaError(f"E_DRIVE_{exc.code}", str(exc)) from None
    except BaseException:
        output.unlink(missing_ok=True)
        raise
    file_id = drive_fetch.parse_link(url).file_id
    record = {"provider": "google_drive", "source_platform": "google_drive", "source_method": "drive-link",
              "source_page_url": None, "source_detail": f"google-drive:{drive_fetch.mask_id(file_id)}",
              "original_filename_sanitized": media_assets.sanitize_filename(result.original_name or f"drive.{container}")}
    return output, "." + media_assets.FORMATS[container]["ext"], "drive-link", record
