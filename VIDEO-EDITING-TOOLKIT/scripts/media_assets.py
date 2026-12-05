"""User media import, validation, trimming, manifest and cleanup (Meme & GIF Studio).

Everything here is local and deterministic: no network access and no LLM. Provider downloads
(media_fetch.py) are staged into the store by the caller and registered here with the same
validation as user files.
Files are copied into a private asset store (the folder that holds manifest.json, normally
VIDEO-EDITING-TOOLKIT/job/assets/) and validated *as copied*, so the original is never touched
and cannot change between validation and use.

Safety rules:
- the input must be a regular, non-symlink file; the store must not be a symlink and, if it
  lies inside a Git work tree, must be git-ignored;
- formats are detected from file content (magic bytes), must match the extension and must be
  confirmed by FFprobe; GIF structure is parsed before any decoder runs;
- size, duration, dimensions, frame rate and GIF frame count are bounded; every file is fully
  decoded once to reject corruption;
- asset files are named only `ast_<12 hex>.<ext>` (derived from the SHA-256 of the content) and
  are resolved strictly inside the store; manifest entries cannot point anywhere else.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import unicodedata
import urllib.parse
from datetime import datetime, timezone
from fractions import Fraction
from hashlib import sha256 as _sha256
from pathlib import Path
from typing import Any

from media_errors import MediaError

E_SCHEMA = "E_SCHEMA"
E_INPUT_NOT_FOUND = "E_INPUT_NOT_FOUND"
E_PATH_UNSAFE = "E_PATH_UNSAFE"
E_UNSUPPORTED_FORMAT = "E_UNSUPPORTED_FORMAT"
E_FORMAT_MISMATCH = "E_FORMAT_MISMATCH"
E_FILE_TOO_LARGE = "E_FILE_TOO_LARGE"
E_DURATION_LIMIT = "E_DURATION_LIMIT"
E_DIMENSIONS_LIMIT = "E_DIMENSIONS_LIMIT"
E_FRAME_RATE_LIMIT = "E_FRAME_RATE_LIMIT"
E_CORRUPT_MEDIA = "E_CORRUPT_MEDIA"
E_RIGHTS_NOT_CONFIRMED = "E_RIGHTS_NOT_CONFIRMED"
E_UNKNOWN_ASSET = "E_UNKNOWN_ASSET"
E_ASSET_CHANGED = "E_ASSET_CHANGED"
E_TIMELINE_RANGE = "E_TIMELINE_RANGE"
E_FFMPEG_FAILED = "E_FFMPEG_FAILED"
E_CLEANUP = "E_CLEANUP"
E_APPROVAL_REQUIRED = "E_APPROVAL_REQUIRED"

MANIFEST_VERSION = 1
LIMITS = {
    "max_size_bytes": 500 * 1024 * 1024,
    "max_duration_seconds": 600.0,
    "max_dimension": 4096,
    "min_dimension": 16,
    "max_fps": 120.0,
    "max_gif_frames": 3000,
    "probe_timeout_seconds": 30,
    "decode_timeout_seconds": 300,
}

# container -> extensions, ffprobe format_name, allowed video codecs, media_type
FORMATS: dict[str, dict[str, Any]] = {
    "gif": {"extensions": {".gif"}, "probe_formats": {"gif"}, "codecs": {"gif"}, "media_type": "gif", "ext": "gif"},
    "png": {"extensions": {".png"}, "probe_formats": {"png_pipe", "image2"}, "codecs": {"png"}, "media_type": "image", "ext": "png"},
    "jpeg": {"extensions": {".jpg", ".jpeg"}, "probe_formats": {"jpeg_pipe", "image2"}, "codecs": {"mjpeg"}, "media_type": "image", "ext": "jpg"},
    "mp4": {"extensions": {".mp4", ".m4v"}, "probe_formats": {"mov,mp4,m4a,3gp,3g2,mj2"},
            "codecs": {"h264", "hevc", "av1", "vp9", "mpeg4"}, "media_type": "video", "ext": "mp4"},
    "mov": {"extensions": {".mov"}, "probe_formats": {"mov,mp4,m4a,3gp,3g2,mj2"},
            "codecs": {"h264", "hevc", "prores", "mpeg4"}, "media_type": "video", "ext": "mov"},
    "webm": {"extensions": {".webm"}, "probe_formats": {"matroska,webm"}, "codecs": {"vp8", "vp9", "av1"},
             "media_type": "video", "ext": "webm"},
}
ASSET_FILE_RE = re.compile(r"^ast_[0-9a-f]{12}\.(gif|png|jpg|mp4|mov|webm)$")
ASSET_ID_RE = re.compile(r"^ast_[0-9a-f]{12}$")
ALPHA_PIX_FMTS = {"rgba", "bgra", "argb", "abgr", "ya8", "ya16be", "ya16le", "rgba64be", "rgba64le", "yuva420p", "pal8"}
LICENSE_STATUSES = {"verified", "restricted", "unknown", "user_confirmed"}
PROVIDERS = {"user_upload"}
# Link classification for asset-add / link-check (domain or any subdomain of it).
DRIVE_HOSTS = {"drive.google.com", "drive.usercontent.google.com", "docs.google.com"}
SOCIAL_DOMAINS = {
    "youtube": ("youtube.com", "youtu.be", "youtube-nocookie.com"),
    "tiktok": ("tiktok.com",),  # incl. www., m., vm. and vt. short links
}
# Owner decision 2026-12-05: Instagram is not a supported source (neither posts nor CDN links).
REFUSED_DOMAINS = {"instagram": ("instagram.com", "instagr.am", "cdninstagram.com")}
SELF_DOWNLOAD_HINT = (
    "Якщо кліп твій або в тебе є дозвіл автора, збережи його сама/сам, завантаж у Google Drive з доступом "
    "«Усі, хто має посилання» і надішли посилання — або додай файл зі свого комп'ютера."
)
INSTAGRAM_REFUSAL = "Посилання з Instagram не завантажуються в AI LAB. " + SELF_DOWNLOAD_HINT


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def file_sha256(path: Path) -> str:
    digest = _sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


# ------------------------------------------------------------------ store & manifest


def _find_git_root(path: Path) -> Path | None:
    for candidate in (path, *path.parents):
        if (candidate / ".git").exists():
            return candidate
    return None


def ensure_ignored_output(path: Path) -> Path:
    """Refuse output paths inside a Git work tree unless Git ignores them (no private media in Git)."""
    path = Path(path).expanduser()
    if path.is_symlink():
        raise MediaError(E_PATH_UNSAFE, "The output path must not be a symbolic link")
    path.parent.mkdir(parents=True, exist_ok=True)
    resolved = path.parent.resolve() / path.name
    git_root = _find_git_root(resolved.parent)
    if git_root is None:
        return resolved
    git = shutil.which("git")
    if git is None:
        raise MediaError(E_PATH_UNSAFE, "The output is inside a Git work tree and Git is unavailable to confirm "
                                        "it is ignored; write it under VIDEO-EDITING-TOOLKIT/job/")
    result = subprocess.run([git, "-C", str(git_root), "check-ignore", "-q", str(resolved)],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if result.returncode != 0:
        raise MediaError(E_PATH_UNSAFE, f"Output {path.name} would not be ignored by Git and could be committed; "
                                        "write it under VIDEO-EDITING-TOOLKIT/job/ or dist/")
    return resolved


def ensure_store(store: Path) -> Path:
    """Create/validate the private asset store directory."""
    if store.is_symlink():
        raise MediaError(E_PATH_UNSAFE, "The asset store must not be a symbolic link")
    store.mkdir(parents=True, exist_ok=True, mode=0o700)
    resolved = store.resolve()
    if not resolved.is_dir():
        raise MediaError(E_PATH_UNSAFE, "The asset store path is not a directory")
    git_root = _find_git_root(resolved)
    if git_root is not None:
        git = shutil.which("git")
        if git is None:
            raise MediaError(E_PATH_UNSAFE, "The asset store is inside a Git work tree and Git is unavailable to "
                                            "confirm it is ignored; use VIDEO-EDITING-TOOLKIT/job/assets")
        probe = resolved / "ast_000000000000.mp4"
        result = subprocess.run([git, "-C", str(git_root), "check-ignore", "-q", str(probe)],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if result.returncode != 0:
            raise MediaError(E_PATH_UNSAFE, "The asset store is inside the Git repository but not git-ignored; "
                                            "media could be committed. Use VIDEO-EDITING-TOOLKIT/job/assets")
    return resolved


def empty_manifest() -> dict[str, Any]:
    return {"version": MANIFEST_VERSION, "assets": []}


def validate_manifest(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict) or data.get("version") != MANIFEST_VERSION or not isinstance(data.get("assets"), list):
        raise MediaError(E_SCHEMA, "Media manifest must be an object with version 1 and an 'assets' list")
    seen: set[str] = set()
    for index, entry in enumerate(data["assets"], start=1):
        if not isinstance(entry, dict):
            raise MediaError(E_SCHEMA, f"Manifest entry {index} must be an object")
        asset_id, name = entry.get("asset_id"), entry.get("file")
        if not isinstance(asset_id, str) or not ASSET_ID_RE.match(asset_id):
            raise MediaError(E_SCHEMA, f"Manifest entry {index} has an invalid asset_id")
        if asset_id in seen:
            raise MediaError(E_SCHEMA, f"Duplicate asset_id in manifest: {asset_id}")
        seen.add(asset_id)
        if not isinstance(name, str) or not ASSET_FILE_RE.match(name) or not name.startswith(asset_id + "."):
            raise MediaError(E_PATH_UNSAFE, f"Manifest entry {asset_id} has an unsafe or invalid file name")
        if not isinstance(entry.get("sha256"), str) or not re.fullmatch(r"[0-9a-f]{64}", entry["sha256"]):
            raise MediaError(E_SCHEMA, f"Manifest entry {asset_id} has an invalid sha256")
        if entry.get("status", "active") not in {"active", "deleted"}:
            raise MediaError(E_SCHEMA, f"Manifest entry {asset_id} has an invalid status")
        if entry.get("license_status") not in LICENSE_STATUSES:
            raise MediaError(E_SCHEMA, f"Manifest entry {asset_id} has an invalid license_status")
    return data


def load_manifest(manifest_path: Path, *, create: bool = False) -> dict[str, Any]:
    if manifest_path.is_symlink():
        raise MediaError(E_PATH_UNSAFE, "The manifest must not be a symbolic link")
    if not manifest_path.exists():
        if create:
            return empty_manifest()
        raise MediaError(E_INPUT_NOT_FOUND, f"Media manifest not found: {manifest_path.name}")
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise MediaError(E_SCHEMA, f"Media manifest is not valid JSON: {exc}") from exc
    return validate_manifest(data)


def save_manifest(manifest_path: Path, data: dict[str, Any]) -> None:
    validate_manifest(data)
    handle, temp_name = tempfile.mkstemp(prefix=".manifest-", suffix=".tmp", dir=str(manifest_path.parent))
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        os.replace(temp_name, manifest_path)
    except BaseException:
        Path(temp_name).unlink(missing_ok=True)
        raise


def asset_path(store: Path, entry: dict[str, Any]) -> Path:
    """Resolve an asset file strictly inside the store."""
    name = entry.get("file")
    if not isinstance(name, str) or not ASSET_FILE_RE.match(name):
        raise MediaError(E_PATH_UNSAFE, "Unsafe asset file name in manifest")
    candidate = store / name
    if candidate.is_symlink():
        raise MediaError(E_PATH_UNSAFE, f"Asset file {name} is a symbolic link")
    if candidate.resolve().parent != store.resolve():
        raise MediaError(E_PATH_UNSAFE, f"Asset file {name} resolves outside the asset store")
    return candidate


def find_entry(manifest: dict[str, Any], asset_id: str, *, active_only: bool = True) -> dict[str, Any]:
    if not isinstance(asset_id, str) or not ASSET_ID_RE.match(asset_id):
        raise MediaError(E_UNKNOWN_ASSET, f"Invalid asset id: {str(asset_id)[:40]}")
    for entry in manifest["assets"]:
        if entry["asset_id"] == asset_id and (not active_only or entry.get("status", "active") == "active"):
            return entry
    raise MediaError(E_UNKNOWN_ASSET, f"Asset {asset_id} is not in the manifest")


def verified_asset(manifest_path: Path, asset_id: str) -> tuple[dict[str, Any], Path]:
    """Entry point for later phases: the manifest entry and its file, after a fresh hash check."""
    manifest_path = Path(manifest_path)
    store = manifest_path.parent.resolve()
    manifest = load_manifest(manifest_path)
    entry = find_entry(manifest, asset_id)
    path = asset_path(store, entry)
    if not path.is_file():
        raise MediaError(E_INPUT_NOT_FOUND, f"File for asset {asset_id} is missing")
    if file_sha256(path) != entry["sha256"]:
        raise MediaError(E_ASSET_CHANGED, f"Asset {asset_id} changed on disk since import; re-import it")
    return entry, path


# ------------------------------------------------------------------ detection & probing


def sniff_container(path: Path) -> str:
    with path.open("rb") as handle:
        return sniff_bytes(handle.read(4096))


def sniff_bytes(head: bytes) -> str:
    """Container from the first bytes of a file (magic bytes); raises for unsupported types."""
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if head[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if head[:3] == b"\xff\xd8\xff":
        return "jpeg"
    if len(head) >= 12 and head[4:8] == b"ftyp":
        return "mov" if head[8:12] == b"qt  " else "mp4"
    if head[:4] == b"\x1a\x45\xdf\xa3":
        if b"webm" in head:
            return "webm"
        raise MediaError(E_UNSUPPORTED_FORMAT, "Matroska (.mkv) is not supported; export the clip as MP4, MOV or WebM")
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        raise MediaError(E_UNSUPPORTED_FORMAT, "WebP images are not supported (FFmpeg 6.1 cannot decode animated WebP); use GIF, PNG or WebM")
    raise MediaError(E_UNSUPPORTED_FORMAT, "Unsupported or unrecognised file type; use GIF, MP4, MOV, WebM, PNG or JPEG")


def parse_gif(path: Path) -> dict[str, Any]:
    """Walk the GIF block structure without decoding pixels.

    Returns logical size, frame count, transparency and trailer presence. Raises E_CORRUPT_MEDIA
    for truncated or malformed structure and E_DIMENSIONS_LIMIT / E_FRAME_RATE_LIMIT early for
    decompression-bomb style files.
    """
    data = path.read_bytes()
    size = len(data)

    def need(offset: int, count: int) -> None:
        if offset + count > size:
            raise MediaError(E_CORRUPT_MEDIA, "GIF is truncated or malformed")

    need(0, 13)
    width = int.from_bytes(data[6:8], "little")
    height = int.from_bytes(data[8:10], "little")
    _check_dimensions(width, height)
    packed = data[10]
    position = 13
    if packed & 0x80:
        table = 3 * (2 ** ((packed & 0x07) + 1))
        need(position, table)
        position += table
    frames = 0
    transparent = False
    trailer = False

    def skip_sub_blocks(offset: int) -> int:
        while True:
            need(offset, 1)
            block = data[offset]
            offset += 1
            if block == 0:
                return offset
            need(offset, block)
            offset += block

    while position < size:
        marker = data[position]
        position += 1
        if marker == 0x3B:
            trailer = True
            break
        if marker == 0x21:
            need(position, 1)
            label = data[position]
            position += 1
            if label == 0xF9:
                need(position, 6)
                if data[position] != 4:
                    raise MediaError(E_CORRUPT_MEDIA, "GIF has a malformed graphic control extension")
                if data[position + 1] & 0x01:
                    transparent = True
            position = skip_sub_blocks(position)
        elif marker == 0x2C:
            need(position, 9)
            frame_w = int.from_bytes(data[position + 4:position + 6], "little")
            frame_h = int.from_bytes(data[position + 6:position + 8], "little")
            if frame_w == 0 or frame_h == 0 or frame_w > LIMITS["max_dimension"] or frame_h > LIMITS["max_dimension"]:
                raise MediaError(E_DIMENSIONS_LIMIT, "GIF frame dimensions are invalid or too large")
            local = data[position + 8]
            position += 9
            if local & 0x80:
                table = 3 * (2 ** ((local & 0x07) + 1))
                need(position, table)
                position += table
            need(position, 1)
            position += 1  # LZW minimum code size
            position = skip_sub_blocks(position)
            frames += 1
            if frames > LIMITS["max_gif_frames"]:
                raise MediaError(E_FRAME_RATE_LIMIT, f"GIF has more than {LIMITS['max_gif_frames']} frames")
        else:
            raise MediaError(E_CORRUPT_MEDIA, "GIF contains an unknown block; the file is malformed")
    if frames == 0:
        raise MediaError(E_CORRUPT_MEDIA, "GIF contains no image frames")
    return {"width": width, "height": height, "frames": frames, "transparent": transparent, "trailer": trailer}


def _check_dimensions(width: Any, height: Any) -> None:
    if not isinstance(width, int) or not isinstance(height, int):
        raise MediaError(E_CORRUPT_MEDIA, "Could not read the media dimensions")
    if width > LIMITS["max_dimension"] or height > LIMITS["max_dimension"]:
        raise MediaError(E_DIMENSIONS_LIMIT, f"Media is {width}x{height}; maximum is {LIMITS['max_dimension']}px per side")
    if width < LIMITS["min_dimension"] or height < LIMITS["min_dimension"]:
        raise MediaError(E_DIMENSIONS_LIMIT, f"Media is {width}x{height}; minimum is {LIMITS['min_dimension']}px per side")


def _rate(value: Any) -> float | None:
    try:
        rate = Fraction(str(value))
    except (ValueError, ZeroDivisionError):
        return None
    return float(rate) if rate > 0 else None


def _float(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number and number > 0 else None  # excludes NaN and non-positive


def ffprobe(path: Path) -> dict[str, Any]:
    tool = shutil.which("ffprobe")
    if not tool:
        raise MediaError(E_FFMPEG_FAILED, "ffprobe is not installed; run scripts/setup_cloud_environment.sh")
    try:
        result = subprocess.run([tool, "-v", "error", "-show_entries",
                                 "format=format_name,duration:stream=index,codec_type,codec_name,width,height,pix_fmt,"
                                 "avg_frame_rate,r_frame_rate,nb_frames,duration:stream_tags=alpha_mode",
                                 "-of", "json", str(path)],
                                capture_output=True, text=True, timeout=LIMITS["probe_timeout_seconds"])
    except subprocess.TimeoutExpired as exc:
        raise MediaError(E_CORRUPT_MEDIA, "FFprobe timed out reading the file") from exc
    if result.returncode != 0:
        raise MediaError(E_CORRUPT_MEDIA, "FFprobe could not read the file; it is corrupted or not a media file")
    try:
        return json.loads(result.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise MediaError(E_CORRUPT_MEDIA, "FFprobe returned unreadable metadata") from exc


def decode_check(path: Path, container: str) -> None:
    """Decode every video frame once; any decoder error means the file is rejected."""
    tool = shutil.which("ffmpeg")
    if not tool:
        raise MediaError(E_FFMPEG_FAILED, "ffmpeg is not installed; run scripts/setup_cloud_environment.sh")
    command = [tool, "-hide_banner", "-nostdin", "-v", "error", "-xerror"]
    if container == "webm":
        command += ["-c:v", "libvpx-vp9"] if _is_vp9_alpha(path) else []
    command += ["-i", str(path), "-map", "0:v:0", "-f", "null", "-"]
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=LIMITS["decode_timeout_seconds"])
    except subprocess.TimeoutExpired as exc:
        raise MediaError(E_CORRUPT_MEDIA, "The file could not be decoded within the time limit") from exc
    if result.returncode != 0 or result.stderr.strip():
        detail = result.stderr.strip().replace(str(path), "<file>")[-300:]
        raise MediaError(E_CORRUPT_MEDIA, "The file has decoding errors (corrupted or truncated media)"
                         + (f": {detail}" if detail else ""))


def _is_vp9_alpha(path: Path) -> bool:
    probe = ffprobe(path)
    video = next((s for s in probe.get("streams", []) if s.get("codec_type") == "video"), {})
    return video.get("codec_name") == "vp9" and str((video.get("tags") or {}).get("alpha_mode", "")) == "1"


def inspect_media(path: Path, *, extension: str | None = None) -> dict[str, Any]:
    """Validate a file and return the technical metadata stored in the manifest."""
    size = path.stat().st_size
    if size == 0:
        raise MediaError(E_CORRUPT_MEDIA, "The file is empty")
    if size > LIMITS["max_size_bytes"]:
        raise MediaError(E_FILE_TOO_LARGE, f"The file is larger than {LIMITS['max_size_bytes'] // (1024 * 1024)} MB")
    container = sniff_container(path)
    spec = FORMATS[container]
    if extension is not None and extension.lower() not in spec["extensions"]:
        raise MediaError(E_FORMAT_MISMATCH, f"The file content is {container.upper()} but the extension is "
                                            f"'{extension or '(none)'}'; rename or re-export it")
    gif = parse_gif(path) if container == "gif" else None
    probe = ffprobe(path)
    format_name = (probe.get("format") or {}).get("format_name")
    if format_name not in spec["probe_formats"]:
        raise MediaError(E_FORMAT_MISMATCH, f"FFprobe reads this file as '{format_name}', not {container.upper()}")
    streams = probe.get("streams") or []
    videos = [s for s in streams if s.get("codec_type") == "video"]
    audios = [s for s in streams if s.get("codec_type") == "audio"]
    if not videos:
        raise MediaError(E_CORRUPT_MEDIA, "The file has no video/image stream")
    if len(videos) > 1:
        raise MediaError(E_UNSUPPORTED_FORMAT, "Files with more than one video stream are not supported")
    video = videos[0]
    codec = video.get("codec_name")
    if codec not in spec["codecs"]:
        raise MediaError(E_UNSUPPORTED_FORMAT, f"Video codec '{codec}' is not supported in {container.upper()}")
    width, height = video.get("width"), video.get("height")
    _check_dimensions(width, height)
    if gif and (gif["width"], gif["height"]) != (width, height):
        raise MediaError(E_CORRUPT_MEDIA, "GIF header and decoder disagree on the dimensions")

    media_type = spec["media_type"]
    if gif and gif["frames"] == 1:
        media_type = "image"  # a single-frame GIF is a still image
    warnings: list[str] = []
    if gif and not gif["trailer"]:
        warnings.append("gif_missing_trailer")
    duration = _float((probe.get("format") or {}).get("duration")) or _float(video.get("duration"))
    fps = None
    frame_count = gif["frames"] if gif else _int(video.get("nb_frames"))
    if media_type in {"gif", "video"}:
        if duration is None:
            raise MediaError(E_CORRUPT_MEDIA, "Could not determine a valid duration")
        if duration > LIMITS["max_duration_seconds"]:
            raise MediaError(E_DURATION_LIMIT, f"Duration {duration:.1f}s exceeds {LIMITS['max_duration_seconds']:.0f}s")
        fps = (frame_count / duration) if (gif and duration) else _rate(video.get("avg_frame_rate")) or _rate(video.get("r_frame_rate"))
        if fps is None:
            raise MediaError(E_CORRUPT_MEDIA, "Could not determine the frame rate")
        if fps > LIMITS["max_fps"]:
            raise MediaError(E_FRAME_RATE_LIMIT, f"Frame rate {fps:.1f} fps exceeds {LIMITS['max_fps']:.0f} fps")
    else:
        duration = None
    pix_fmt = video.get("pix_fmt")
    if gif:
        has_alpha = gif["transparent"]
    elif container == "webm":
        has_alpha = str((video.get("tags") or {}).get("alpha_mode", "")) == "1"
    elif container == "png":
        has_alpha = pix_fmt in ALPHA_PIX_FMTS
    else:
        has_alpha = False
    decode_check(path, container)
    return {
        "media_type": media_type,
        "container": container,
        "codec": codec,
        "pix_fmt": pix_fmt,
        "has_alpha": has_alpha,
        "has_audio": bool(audios),
        "audio_codec": audios[0].get("codec_name") if audios else None,
        "width": width,
        "height": height,
        "duration_seconds": round(duration, 3) if duration else None,
        "fps": round(fps, 3) if fps else None,
        "frame_count": frame_count,
        "size_bytes": size,
        "warnings": warnings,
        "ext": spec["ext"],
    }


def _int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------------ import


def sanitize_filename(name: str) -> str:
    base = os.path.basename(unicodedata.normalize("NFKC", name or "")).strip()
    base = "".join(ch for ch in base if unicodedata.category(ch)[0] != "C")
    base = re.sub(r"[^\w.\-]+", "_", base).strip("._") or "file"
    return base[:100]


def _clean_text(value: str | None, limit: int) -> str | None:
    if value is None:
        return None
    text = "".join(ch for ch in unicodedata.normalize("NFKC", value) if unicodedata.category(ch)[0] != "C").strip()
    return text[:limit] or None


def _validate_source_url(value: str | None) -> str | None:
    if not value:
        return None
    parts = urllib.parse.urlsplit(value)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        raise MediaError(E_SCHEMA, "--source-url must be an https:// page address (it is recorded, never fetched)")
    # Query strings can carry signed tokens and tracking ids; only YouTube's video id (v=) is kept.
    video = [(k, v) for k, v in urllib.parse.parse_qsl(parts.query) if k == "v"][:1]
    query = urllib.parse.urlencode(video)
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path, query, ""))[:500]


def _resolve_rights(license_status: str, confirm_rights: bool) -> tuple[str, str | None]:
    if license_status not in {"unknown", "restricted"}:
        raise MediaError(E_SCHEMA, "license status for user files must be 'unknown' or 'restricted'")
    if license_status == "restricted" and not confirm_rights:
        raise MediaError(E_RIGHTS_NOT_CONFIRMED, "This file is marked restricted; confirm you have the rights "
                                                 "(--confirm-rights) after the user confirms in chat")
    if confirm_rights:
        return ("user_confirmed" if license_status == "unknown" else "restricted"), now_iso()
    return "unknown", None


def _check_input_file(source: Path, store: Path) -> None:
    if source.is_symlink():
        raise MediaError(E_PATH_UNSAFE, "Symbolic links are not imported; pass the real file")
    if not source.exists():
        raise MediaError(E_INPUT_NOT_FOUND, f"Input file not found: {source.name}")
    if not source.is_file():
        raise MediaError(E_PATH_UNSAFE, "Input must be a regular file")
    if source.resolve().parent == store:
        raise MediaError(E_PATH_UNSAFE, "This file is already inside the asset store; it cannot be imported again")
    if source.stat().st_size > LIMITS["max_size_bytes"]:
        raise MediaError(E_FILE_TOO_LARGE, f"The file is larger than {LIMITS['max_size_bytes'] // (1024 * 1024)} MB")


def _copy_limited(source: Path, destination: Path) -> str:
    digest = _sha256()
    total = 0
    with source.open("rb") as reader, destination.open("xb") as writer:
        for chunk in iter(lambda: reader.read(1024 * 1024), b""):
            total += len(chunk)
            if total > LIMITS["max_size_bytes"]:
                raise MediaError(E_FILE_TOO_LARGE, "The file grew beyond the size limit while copying")
            digest.update(chunk)
            writer.write(chunk)
    os.chmod(destination, 0o600)
    return digest.hexdigest()


def _register(manifest_path: Path, store: Path, staged: Path, digest: str, metadata: dict[str, Any],
              record: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """Move a validated staged file into place and add/merge its manifest entry."""
    manifest = load_manifest(manifest_path, create=True)
    asset_id = "ast_" + digest[:12]
    for entry in manifest["assets"]:
        if entry["asset_id"] != asset_id:
            continue
        if entry["sha256"] != digest:
            raise MediaError(E_ASSET_CHANGED, f"Asset id collision for {asset_id}; refusing to overwrite")
        if entry.get("status", "active") == "active" and asset_path(store, entry).is_file():
            staged.unlink(missing_ok=True)
            return entry, True  # identical content already imported
        manifest["assets"].remove(entry)
        break
    name = f"{asset_id}.{metadata['ext']}"
    final = store / name
    if final.is_symlink():
        raise MediaError(E_PATH_UNSAFE, f"Refusing to replace symbolic link {name}")
    os.replace(staged, final)
    entry = {
        "asset_id": asset_id,
        "file": name,
        "status": "active",
        **{k: v for k, v in metadata.items() if k != "ext"},
        "sha256": digest,
        **record,
        "imported_at": now_iso(),
    }
    manifest["assets"].append(entry)
    save_manifest(manifest_path, manifest)
    return entry, False


def import_file(source: Path, manifest_path: Path, *, license_status: str = "unknown", confirm_rights: bool = False,
                source_url: str | None = None, attribution: str | None = None,
                provider: str = "user_upload") -> tuple[dict[str, Any], bool]:
    """Import a user-provided file. Returns (manifest entry, is_duplicate)."""
    if provider not in PROVIDERS:
        raise MediaError(E_SCHEMA, f"Provider '{provider}' cannot import files in this MVP (only user_upload)")
    source = Path(source)
    manifest_path = Path(manifest_path)
    store = ensure_store(manifest_path.parent)
    manifest_path = store / manifest_path.name
    load_manifest(manifest_path, create=True)  # fail early on a broken manifest
    _check_input_file(source, store)
    status, confirmed_at = _resolve_rights(license_status, confirm_rights)
    record = {
        "provider": provider,
        "provider_asset_id": None,
        "original_filename_sanitized": sanitize_filename(source.name),
        "source_page_url": _validate_source_url(source_url),
        "attribution": _clean_text(attribution, 300),
        "license_status": status,
        "rights_confirmed_at": confirmed_at,
        "parent_asset_id": None,
        "trim": None,
    }
    handle, staged_name = tempfile.mkstemp(prefix=".import-", suffix=".part", dir=str(store))
    os.close(handle)
    staged = Path(staged_name)
    staged.unlink()
    try:
        digest = _copy_limited(source, staged)
        metadata = inspect_media(staged, extension=source.suffix)
        return _register(manifest_path, store, staged, digest, metadata, record)
    finally:
        staged.unlink(missing_ok=True)


def register_download(staged: Path, manifest_path: Path, record: dict[str, Any], *,
                      extension: str) -> tuple[dict[str, Any], bool]:
    """Validate a provider download that the caller staged inside the store and register it.

    The same content checks as for user files apply. A failed check deletes the staged file.
    """
    manifest_path = Path(manifest_path)
    store = ensure_store(manifest_path.parent)
    manifest_path = store / manifest_path.name
    staged = Path(staged)
    try:
        if staged.is_symlink() or staged.resolve().parent != store:
            raise MediaError(E_PATH_UNSAFE, "A provider download must be staged inside the asset store")
        load_manifest(manifest_path, create=True)
        digest = file_sha256(staged)
        metadata = inspect_media(staged, extension=extension)
        full = {"provider_asset_id": None, "original_filename_sanitized": None, "source_page_url": None,
                "attribution": None, "license_status": "restricted", "rights_confirmed_at": None,
                "parent_asset_id": None, "trim": None, **record}
        full["source_page_url"] = _validate_source_url(full.get("source_page_url"))
        full["attribution"] = _clean_text(full.get("attribution"), 300)
        return _register(manifest_path, store, staged, digest, metadata, full)
    finally:
        staged.unlink(missing_ok=True)


def preview_sheet(manifest_path: Path, asset_id: str, output: Path, *, frames: int = 4) -> dict[str, Any]:
    """One PNG with up to `frames` evenly spaced frames of an asset, to show in the chat for approval."""
    output = ensure_ignored_output(Path(output))
    if output.suffix.lower() != ".png":
        raise MediaError(E_SCHEMA, "The preview must be a .png file")
    entry, path = verified_asset(Path(manifest_path), asset_id)
    tool = shutil.which("ffmpeg")
    if not tool:
        raise MediaError(E_FFMPEG_FAILED, "ffmpeg is not installed; run scripts/setup_cloud_environment.sh")
    frames = max(1, min(int(frames), 8))
    decoder = ["-c:v", "libvpx-vp9"] if entry["container"] == "webm" and entry.get("codec") == "vp9" \
        and entry.get("has_alpha") else []
    if entry["media_type"] in {"gif", "video"} and entry.get("duration_seconds"):
        rate = frames / float(entry["duration_seconds"])
        graph = f"fps={rate:.6f},scale=320:-2,tile={frames}x1:padding=8:color=white"
    else:
        graph = "scale=320:-2"
    command = [tool, "-hide_banner", "-nostdin", "-v", "error", "-y", *decoder, "-i", str(path),
               "-vf", graph, "-frames:v", "1", str(output)]
    result = subprocess.run(command, capture_output=True, text=True, timeout=LIMITS["decode_timeout_seconds"])
    if result.returncode != 0 or not output.is_file():
        raise MediaError(E_FFMPEG_FAILED, "FFmpeg could not build the preview: " + result.stderr.strip()[-500:])
    return {"asset_id": asset_id, "preview": str(output), "frames": frames,
            "attribution": entry.get("attribution"), "source_page_url": entry.get("source_page_url"),
            "license_status": entry.get("license_status")}


# ------------------------------------------------------------------ trim


GIF_MIN_DELAY = 0.02  # FFmpeg and browsers stretch GIF frame delays below 2 cs to 10 cs


def packet_times(path: Path) -> list[float]:
    """Sorted presentation times of the video packets (no decoding)."""
    tool = shutil.which("ffprobe")
    if not tool:
        raise MediaError(E_FFMPEG_FAILED, "ffprobe is not installed; run scripts/setup_cloud_environment.sh")
    try:
        result = subprocess.run([tool, "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time",
                                 "-of", "csv=p=0", str(path)], capture_output=True, text=True,
                                timeout=LIMITS["probe_timeout_seconds"])
    except subprocess.TimeoutExpired as exc:
        raise MediaError(E_CORRUPT_MEDIA, "FFprobe timed out reading frame times") from exc
    times = []
    for line in result.stdout.splitlines():
        try:
            value = float(line.split(",")[0])
        except ValueError:
            continue  # packets without a timestamp
        if value == value and value >= 0:
            times.append(value)
    if result.returncode != 0 or not times:
        raise MediaError(E_CORRUPT_MEDIA, "Could not read the frame times of the asset")
    return sorted(times)


def plan_trim(times: list[float], start: float, end: float, *, gif: bool,
              source_duration: float | None = None) -> dict[str, Any]:
    """Decide the exact frames and boundaries of a trim.

    GIF (each frame carries its own delay): output time t shows the source at start + t. The frame
    visible at `start` is kept and shortened, the last frame is shortened to end at `end`. A boundary
    that would leave a frame shorter than 2 cs is snapped to the neighbouring frame boundary inside the
    range, because shorter GIF delays are not played back faithfully.

    Video (constant frame rate is preserved): the range is widened to whole frames — from the start of
    the frame visible at `start` to the end of the frame visible just before `end` (at most one frame on
    each side). Audio is cut at exactly the same effective boundaries, so A/V stay in sync.
    """
    eps = 1e-6
    if not times:
        raise MediaError(E_CORRUPT_MEDIA, "The asset has no frames")
    first_index = max((i for i, t in enumerate(times) if t <= start + eps), default=0)
    if gif:
        effective_start, effective_end = float(start), float(end)
        if first_index + 1 < len(times) and times[first_index + 1] - effective_start < GIF_MIN_DELAY - eps \
                and times[first_index + 1] < effective_end - eps:
            first_index += 1
            effective_start = times[first_index]
        kept = [t for t in times[first_index:] if t < effective_end - eps]
        if len(kept) > 1 and effective_end - kept[-1] < GIF_MIN_DELAY - eps:
            effective_end = kept.pop()
        if not kept or effective_end - effective_start < GIF_MIN_DELAY - eps:
            raise MediaError(E_TIMELINE_RANGE, "The trim range is shorter than one playable GIF frame (2 cs)")
        marks = [effective_start, *kept[1:], effective_end]
        cs = [int(round((m - effective_start) * 100)) for m in marks]
        delays = [b - a for a, b in zip(cs, cs[1:])]
        return {"first_frame_time": kept[0], "effective_start": round(effective_start, 6),
                "effective_end": round(effective_end, 6), "frames": len(kept), "gif_delays_cs": delays}
    last_index = max((i for i, t in enumerate(times) if t < end - eps), default=first_index)
    if last_index + 1 < len(times):
        effective_end = times[last_index + 1]
    else:
        effective_end = float(source_duration) if source_duration else times[last_index] + (
            times[last_index] - times[last_index - 1] if last_index else 0.04)
    effective_start = times[first_index]
    if effective_end - effective_start <= eps:
        raise MediaError(E_TIMELINE_RANGE, "The trim range contains no complete frame")
    return {"first_frame_time": effective_start, "effective_start": round(effective_start, 6),
            "effective_end": round(effective_end, 6), "frames": last_index - first_index + 1, "gif_delays_cs": None}


def write_gif_delays(path: Path, delays_cs: list[int]) -> None:
    """Overwrite the per-frame delays of an encoded GIF with exactly planned values."""
    data = bytearray(path.read_bytes())
    position = 13
    if data[10] & 0x80:
        position += 3 * (2 ** ((data[10] & 0x07) + 1))
    gce_offsets: list[int] = []
    images = 0
    pending_gce: int | None = None

    def skip(offset: int) -> int:
        while data[offset]:
            offset += data[offset] + 1
        return offset + 1

    while position < len(data) and data[position] != 0x3B:
        marker = data[position]
        if marker == 0x21:
            if data[position + 1] == 0xF9:
                pending_gce = position + 4
            position = skip(position + 2)
        elif marker == 0x2C:
            if pending_gce is None:
                raise MediaError(E_FFMPEG_FAILED, "Encoded GIF frame has no graphic control extension")
            gce_offsets.append(pending_gce)
            pending_gce = None
            local = data[position + 9]
            position += 10 + (3 * (2 ** ((local & 0x07) + 1)) if local & 0x80 else 0)
            position = skip(position + 1)
            images += 1
        else:
            raise MediaError(E_FFMPEG_FAILED, "Encoded GIF has an unexpected block")
    if images != len(delays_cs):
        raise MediaError(E_FFMPEG_FAILED, f"Encoded GIF has {images} frames, expected {len(delays_cs)}")
    for offset, delay in zip(gce_offsets, delays_cs):
        data[offset:offset + 2] = int(delay).to_bytes(2, "little")
    path.write_bytes(bytes(data))


def _ffmpeg_trim_command(source: Path, entry: dict[str, Any], plan: dict[str, Any], output: Path) -> list[str]:
    tool = shutil.which("ffmpeg")
    if not tool:
        raise MediaError(E_FFMPEG_FAILED, "ffmpeg is not installed; run scripts/setup_cloud_environment.sh")
    base = [tool, "-hide_banner", "-nostdin", "-v", "error", "-y"]
    container = entry["container"]
    decoder = ["-c:v", "libvpx-vp9"] if container == "webm" and entry.get("codec") == "vp9" and entry.get("has_alpha") else []
    first, s, e = plan["first_frame_time"], plan["effective_start"], plan["effective_end"]
    # Frames are selected by their own timestamps: [first frame, effective_end).
    video = f"[0:v]trim=start={max(0.0, first - 0.0005):.6f}:end={e - 0.0005:.6f},setpts=PTS-STARTPTS"
    audio = f"[0:a:0]atrim=start={s:.6f}:end={e:.6f},asetpts=PTS-STARTPTS[a]"
    exact = ["-map_metadata", "-1", "-fflags", "+bitexact", "-flags:v", "+bitexact", "-flags:a", "+bitexact"]
    if container == "gif":
        graph = (video + ",split[x][y];[x]palettegen=reserve_transparent=1:stats_mode=full[p];"
                 "[y][p]paletteuse=alpha_threshold=128[v]")
        return [*base, "-i", str(source), "-filter_complex", graph, "-map", "[v]", "-fps_mode", "passthrough",
                "-loop", "0", *exact, "-f", "gif", str(output)]
    has_audio = bool(entry.get("has_audio"))
    graph = video + "[v]" + (";" + audio if has_audio else "")
    maps = ["-map", "[v]"] + (["-map", "[a]"] if has_audio else [])
    if container == "webm":
        pix = "yuva420p" if entry.get("has_alpha") else "yuv420p"
        return [*base, *decoder, "-i", str(source), "-filter_complex", graph, *maps,
                "-c:v", "libvpx-vp9", "-pix_fmt", pix, "-b:v", "0", "-crf", "30", "-auto-alt-ref", "0",
                "-row-mt", "0", "-threads", "1", *(["-c:a", "libopus", "-b:a", "128k"] if has_audio else []),
                # No +bitexact on libopus: newer FFmpeg then writes Opus packets its own decoder rejects.
                *exact[:-2], "-f", "webm", str(output)]
    return [*base, "-i", str(source), "-filter_complex", graph, *maps,
            "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p", "-threads", "1",
            *(["-c:a", "aac", "-b:a", "192k"] if has_audio else []), "-movflags", "+faststart", *exact,
            "-f", "mp4", str(output)]


def trim_asset(manifest_path: Path, asset_id: str, start: float, end: float) -> tuple[dict[str, Any], bool]:
    """Create a derived asset that shows the source from `start` to `end` (see plan_trim)."""
    manifest_path = Path(manifest_path)
    store = ensure_store(manifest_path.parent)
    manifest_path = store / manifest_path.name
    entry, path = verified_asset(manifest_path, asset_id)
    if entry["media_type"] not in {"gif", "video"}:
        raise MediaError(E_SCHEMA, "Only GIF and video assets can be trimmed")
    duration = float(entry["duration_seconds"])
    frame = 1.0 / float(entry["fps"])
    if not isinstance(start, (int, float)) or not isinstance(end, (int, float)):
        raise MediaError(E_TIMELINE_RANGE, "Trim start and end must be numbers")
    if start < 0 or end <= start or end > duration + 1e-6:
        raise MediaError(E_TIMELINE_RANGE, f"Trim range must satisfy 0 <= start < end <= {duration:.3f}s")
    if end - start < frame - 1e-6:
        raise MediaError(E_TIMELINE_RANGE, f"Trim range is shorter than one frame ({frame:.3f}s)")
    plan = plan_trim(packet_times(path), float(start), float(end), gif=entry["container"] == "gif",
                     source_duration=duration)
    ext = "gif" if entry["container"] == "gif" else ("webm" if entry["container"] == "webm" else "mp4")
    handle, staged_name = tempfile.mkstemp(prefix=".trim-", suffix=f".{ext}.part", dir=str(store))
    os.close(handle)
    staged = Path(staged_name)
    try:
        command = _ffmpeg_trim_command(path, entry, plan, staged)
        result = subprocess.run(command, capture_output=True, text=True, timeout=LIMITS["decode_timeout_seconds"])
        if result.returncode != 0:
            raise MediaError(E_FFMPEG_FAILED, "FFmpeg could not trim the asset: " + result.stderr.strip()[-500:])
        if plan["gif_delays_cs"] is not None:
            write_gif_delays(staged, plan["gif_delays_cs"])
        digest = file_sha256(staged)
        metadata = inspect_media(staged, extension="." + ext)
        record = {k: entry.get(k) for k in ("provider", "provider_asset_id", "original_filename_sanitized",
                                             "source_page_url", "attribution", "license_status", "rights_confirmed_at")}
        for key in ("retention", "source_platform", "source_method", "source_title", "source_uploader",
                    "source_license", "source_detail"):
            if entry.get(key):
                record[key] = entry[key]
        record.update({"parent_asset_id": entry["asset_id"],
                       "trim": {"start": round(float(start), 3), "end": round(float(end), 3),
                                "effective_start": plan["effective_start"], "effective_end": plan["effective_end"]}})
        return _register(manifest_path, store, staged, digest, metadata, record)
    finally:
        staged.unlink(missing_ok=True)


# ------------------------------------------------------------------ list / verify / cleanup


def list_assets(manifest_path: Path, *, verify: bool = False) -> dict[str, Any]:
    manifest_path = Path(manifest_path)
    store = manifest_path.parent.resolve()
    manifest = load_manifest(manifest_path)
    report = []
    for entry in manifest["assets"]:
        item = dict(entry)
        if verify and entry.get("status", "active") == "active":
            path = asset_path(store, entry)
            item["verified"] = path.is_file() and file_sha256(path) == entry["sha256"]
        report.append(item)
    return {"version": MANIFEST_VERSION, "assets": report}


def cleanup_assets(manifest_path: Path, *, asset_ids: list[str] | None = None, all_assets: bool = False,
                   confirm_delete: bool = False) -> dict[str, Any]:
    """Delete asset files from the store (never anything else). Without confirmation: dry run."""
    manifest_path = Path(manifest_path)
    store = manifest_path.parent.resolve()
    manifest = load_manifest(manifest_path)
    if bool(asset_ids) == bool(all_assets):
        raise MediaError(E_SCHEMA, "Choose either specific --asset ids or --all")
    targets = [e for e in manifest["assets"] if e.get("status", "active") == "active"] if all_assets \
        else [find_entry(manifest, asset_id) for asset_id in asset_ids or []]
    stray = sorted(p for p in store.iterdir() if p.name.endswith(".part") and p.is_file() and not p.is_symlink()) \
        if all_assets else []
    plan = {"would_delete": [t["file"] for t in targets] + [p.name for p in stray], "deleted": [], "errors": [],
            "dry_run": not confirm_delete}
    if not confirm_delete:
        return plan
    failures = []
    for entry in targets:
        path = asset_path(store, entry)
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            failures.append(entry["file"])
            plan["errors"].append({"file": entry["file"], "error": exc.__class__.__name__})
            continue
        entry["status"] = "deleted"
        entry["deleted_at"] = now_iso()
        plan["deleted"].append(entry["file"])
    for path in stray:
        try:
            path.unlink()
            plan["deleted"].append(path.name)
        except OSError as exc:
            plan["errors"].append({"file": path.name, "error": exc.__class__.__name__})
    save_manifest(manifest_path, manifest)
    if plan["errors"]:
        raise MediaError(E_CLEANUP, f"Could not delete: {', '.join(e['file'] for e in plan['errors'])}; "
                                    "those entries stay active")
    return plan


# ------------------------------------------------------------------ social links


def _domain_match(host: str, domains: tuple[str, ...]) -> bool:
    return any(host == domain or host.endswith("." + domain) for domain in domains)


def classify_url(url: str) -> dict[str, Any]:
    """Classify a link locally (no network): drive, social (youtube/tiktok), refused (instagram) or url."""
    if not isinstance(url, str) or len(url) > 2048:
        raise MediaError(E_SCHEMA, "Provide a URL up to 2048 characters")
    try:
        parts = urllib.parse.urlsplit(url.strip())
        parts.port  # noqa: B018 - raises ValueError for a malformed port
    except ValueError as exc:
        raise MediaError(E_SCHEMA, "The URL could not be parsed") from exc
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        raise MediaError(E_SCHEMA, "Provide an http(s) URL")
    host = parts.hostname.lower().rstrip(".")
    if host in DRIVE_HOSTS:
        source_type, platform = "drive", "google_drive"
    else:
        platform = next((name for name, domains in REFUSED_DOMAINS.items() if _domain_match(host, domains)), None)
        if platform:
            source_type = "refused"
        else:
            platform = next((name for name, domains in SOCIAL_DOMAINS.items() if _domain_match(host, domains)), None)
            source_type = "social" if platform else "url"
            platform = platform or "other"
    return {"scheme": parts.scheme, "host": host, "source_type": source_type, "platform": platform,
            "url": urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))}


LINK_MESSAGES = {
    "drive": ("Посилання Google Drive: файл можна додати командою asset-add, якщо доступ — «Усі, хто має "
              "посилання»."),
    "social": ("Посилання YouTube/TikTok: одне публічне відео можна спробувати додати командою asset-add. "
               "Умови YouTube і TikTok загалом забороняють завантаження сторонніми інструментами — "
               "відповідальність на учасникові; краще власний контент або дозвіл автора. "
               "Якщо платформа вимагає вхід або блокує запит, завантаження не відбудеться."),
    "refused": INSTAGRAM_REFUSAL,
    "url": ("Пряме посилання на файл (GIF, PNG, JPEG, MP4, MOV, WebM) можна додати командою asset-add. "
            "Якщо це вебсторінка, береться лише її оголошене прев'ю (og:video / og:image)."),
}


def link_check(url: str) -> dict[str, Any]:
    """Classify a link locally and say how it can be added. Never fetches anything."""
    info = classify_url(url)
    return {
        "url": info["url"],
        "platform": info["platform"],
        "source_type": info["source_type"],
        "supported": info["source_type"] != "refused",
        "editable_file": False,
        "downloaded": False,
        "next_step": None if info["source_type"] == "refused" else "asset-add",
        "message": LINK_MESSAGES[info["source_type"]],
    }
