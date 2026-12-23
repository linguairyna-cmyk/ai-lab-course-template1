#!/usr/bin/env python3
"""REEL AI STUDIO V2 — inserts (B-roll, memes, pictures from the user's files and links).

Main REEL AI STUDIO workflow (V2). V1 is not modified: this module imports the V1
toolkit and reuses its stable helpers (render lock, timeline, subtitles), then adds
one extra layer between the edited picture and the subtitles.

Commands:
  fetch   download one image/GIF/video from a link the user gave (direct file,
          a web page's preview image/video, or a social post via yt-dlp)
  meme    add top/bottom caption text to an image
  render  V1-equivalent render plus "inserts" and "effects" (Motion Effects on the final
          timeline: checklist, circle/square/bg-only/split interruptions and text effects, see effects.py)
          and "transitions" at cuts (dip, dissolve, whip, iris, zoom, strip, j-cut, l-cut …; see transitions.py) from the edit plan, subtitles on top,
          and the "look" layer (subtitle style, smooth zoom, colour, voice, whoosh/pop,
          Instagram safe-zone check) from look.py, and the approved sounds (plan.sfx)
          from the AI LAB sound library and its rules (sfx_library.py)
  pause-data / pause-apply  the review page's «Паузи» block: list the cut and remaining
          pauses, then apply the person's choice to the edit plan (pauses.py)
"""
from __future__ import annotations

import argparse
import html.parser
import importlib.util
import json
import mimetypes
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
V1_SCRIPT = HERE.parent / "scripts" / "video_toolkit.py"
_spec = importlib.util.spec_from_file_location("video_toolkit", V1_SCRIPT)
vt = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(vt)  # type: ignore[union-attr]
_lspec = importlib.util.spec_from_file_location("reel_look", HERE / "look.py")
look = importlib.util.module_from_spec(_lspec)
_lspec.loader.exec_module(look)  # type: ignore[union-attr]
_sspec = importlib.util.spec_from_file_location("reel_sfx_library", HERE / "sfx_library.py")
sfxlib = importlib.util.module_from_spec(_sspec)
_sspec.loader.exec_module(sfxlib)  # type: ignore[union-attr]
_cspec = importlib.util.spec_from_file_location("reel_cover", HERE / "cover.py")
cover = importlib.util.module_from_spec(_cspec)
_cspec.loader.exec_module(cover)  # type: ignore[union-attr]
_espec = importlib.util.spec_from_file_location("reel_effects", HERE / "effects.py")
effects = importlib.util.module_from_spec(_espec)
_espec.loader.exec_module(effects)  # type: ignore[union-attr]
_tspec = importlib.util.spec_from_file_location("reel_transitions", HERE / "transitions.py")
transitions = importlib.util.module_from_spec(_tspec)
_tspec.loader.exec_module(transitions)  # type: ignore[union-attr]
class _LazyRefText:
    """ref_text needs numpy; load it only when a ref-* command runs."""

    _mod = None

    def __getattr__(self, name):
        if _LazyRefText._mod is None:
            try:
                spec = importlib.util.spec_from_file_location("reel_ref_text", HERE / "ref_text.py")
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)  # type: ignore[union-attr]
            except ImportError as exc:
                raise SystemExit("ref-look/ref-motion/ref-compare need numpy: run "
                                 "bash VIDEO-EDITING-TOOLKIT/scripts/setup_cloud_environment.sh") from exc
            _LazyRefText._mod = mod
        return getattr(_LazyRefText._mod, name)


reftext = _LazyRefText()


class _LazyRefEdit:
    """ref_edit needs numpy; load it only when ref-edit / ref-edit-plan runs."""

    _mod = None

    def __getattr__(self, name):
        if _LazyRefEdit._mod is None:
            try:
                spec = importlib.util.spec_from_file_location("reel_ref_edit", HERE / "ref_edit.py")
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)  # type: ignore[union-attr]
            except ImportError as exc:
                raise SystemExit("ref-edit/ref-edit-plan need numpy and Pillow: run "
                                 "bash VIDEO-EDITING-TOOLKIT/scripts/setup_cloud_environment.sh") from exc
            _LazyRefEdit._mod = mod
        return getattr(_LazyRefEdit._mod, name)


refedit = _LazyRefEdit()
_fspec = importlib.util.spec_from_file_location("reel_subtitle_fit", HERE / "subtitle_fit.py")
subfit = importlib.util.module_from_spec(_fspec)
_fspec.loader.exec_module(subfit)  # type: ignore[union-attr]
_pspec = importlib.util.spec_from_file_location("reel_pauses", HERE / "pauses.py")
pauses = importlib.util.module_from_spec(_pspec)
_pspec.loader.exec_module(pauses)  # type: ignore[union-attr]
_ftspec = importlib.util.spec_from_file_location("reel_face_track", HERE / "face_track.py")
facetrack = importlib.util.module_from_spec(_ftspec)
_ftspec.loader.exec_module(facetrack)
_muspec = importlib.util.spec_from_file_location("reel_music", HERE / "music.py")
music = importlib.util.module_from_spec(_muspec)
_muspec.loader.exec_module(music)
_motion = None


def motion():
    """V1 Motion Effects, loaded on first use and sharing this module's video_toolkit."""
    global _motion
    if _motion is None:
        _motion = effects.load_motion(vt)
    return _motion

ToolkitError = vt.ToolkitError
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) reel-ai-studio-v2"
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".webm", ".mkv", ".gif"}
SOCIAL_HOSTS = ("instagram.com", "tiktok.com", "youtube.com", "youtu.be", "x.com", "twitter.com",
                "facebook.com", "fb.watch", "vimeo.com", "reddit.com", "threads.net")
MAX_BYTES = 200 * 1024 * 1024
MODES = {"card", "full", "pip"}

# Layout on the 1080x1920 canvas. Subtitles sit around the lower quarter, so the
# card and the pip stay in the upper part of the frame.
CARD_BOX = (960, 620, 230)   # max width, max height, top y
PIP_BOX = (400, 520, 230)    # max width, max height, top y (right aligned)
CARD_RADIUS, PIP_RADIUS = 36, 28
FADE = 0.2


# ---------------------------------------------------------------- fetch

class _MetaParser(html.parser.HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.meta: dict[str, str] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "meta":
            return
        a = {k.lower(): (v or "") for k, v in attrs}
        key = (a.get("property") or a.get("name") or "").lower()
        if key and a.get("content") and key not in self.meta:
            self.meta[key] = a["content"]


def page_media(html_text: str, base_url: str) -> tuple[str, str] | None:
    """Return (kind, absolute url) of a page's preview video or image, if declared."""
    parser = _MetaParser()
    parser.feed(html_text)
    for key, kind in (("og:video:secure_url", "video"), ("og:video:url", "video"), ("og:video", "video"),
                      ("twitter:player:stream", "video"), ("og:image:secure_url", "image"),
                      ("og:image", "image"), ("twitter:image", "image")):
        value = parser.meta.get(key)
        if value:
            return kind, urllib.parse.urljoin(base_url, value)
    return None


def is_social(url: str) -> bool:
    host = urllib.parse.urlparse(url).hostname or ""
    return any(host == h or host.endswith("." + h) for h in SOCIAL_HOSTS)


def safe_name(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "-", name).strip("-")[:40]
    if not cleaned:
        raise ToolkitError("Asset name must contain letters or digits")
    return cleaned


def _download(url: str, dest_stem: Path) -> tuple[Path, str]:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            ctype = (response.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            body = response.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as error:
        raise ToolkitError(f"The site refused the download (HTTP {error.code}); send another link or the file itself") from None
    except (urllib.error.URLError, TimeoutError) as error:
        raise ToolkitError(f"Could not reach the link: {getattr(error, 'reason', error)}") from None
    if len(body) > MAX_BYTES:
        raise ToolkitError("Linked file is larger than 200 MB")
    ext = Path(urllib.parse.urlparse(url).path).suffix.lower()
    if ctype.startswith(("image/", "video/")):
        ext = mimetypes.guess_extension(ctype) or ext
        if ctype == "image/jpeg":
            ext = ".jpg"
    path = dest_stem.with_suffix(ext or ".bin")
    path.write_bytes(body)
    return path, ctype


def _yt_dlp(url: str, dest_stem: Path) -> Path:
    exe = shutil.which("yt-dlp") or str(Path(sys.executable).with_name("yt-dlp"))
    if not Path(exe).exists() and not shutil.which(exe):
        raise ToolkitError("yt-dlp is not installed in this session (pip install yt-dlp)")
    template = str(dest_stem) + ".%(ext)s"
    result = subprocess.run([exe, "--no-playlist", "--no-progress", "-f", "mp4/bestvideo*+bestaudio/best",
                             "--max-filesize", "200M", "-o", template, url],
                            text=True, capture_output=True)
    if result.returncode != 0:
        tail = (result.stderr or result.stdout).strip().splitlines()[-1:] or ["unknown error"]
        raise ToolkitError(f"Social download failed: {tail[0]}")
    found = sorted(dest_stem.parent.glob(dest_stem.name + ".*"))
    if not found:
        raise ToolkitError("Social download produced no file")
    return found[0]


def classify(path: Path) -> str:
    info = vt.probe_video(path) if path.suffix.lower() in VIDEO_EXT else None
    if path.suffix.lower() in IMAGE_EXT:
        return "image"
    if info is not None:
        return "video"
    raise ToolkitError(f"Unsupported media type: {path.suffix or 'unknown'}")


def fetch(url: str, out_dir: Path, name: str) -> dict[str, Any]:
    if urllib.parse.urlparse(url).scheme not in {"http", "https"}:
        raise ToolkitError("Only http(s) links are supported")
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = out_dir / safe_name(name)
    for old in out_dir.glob(stem.name + ".*"):
        old.unlink()
    method = "direct"
    if is_social(url):
        path, method = _yt_dlp(url, stem), "yt-dlp"
    else:
        path, ctype = _download(url, stem)
        if ctype in {"text/html", "application/xhtml+xml"}:
            found = page_media(path.read_text(encoding="utf-8", errors="replace"), url)
            path.unlink()
            if not found:
                raise ToolkitError("The page declares no preview image or video; send a direct file link")
            path, _ = _download(found[1], stem)
            method = f"page-{found[0]}"
    kind = classify(path)
    meta = {"name": stem.name, "path": str(path), "kind": kind, "source_url": url, "method": method,
            "rights": "provided by the user; rights not verified by Claude"}
    if kind == "video":
        info = vt.probe_video(path)
        meta.update(duration=info["duration_seconds"], width=info["video"].get("width"), height=info["video"].get("height"))
    (out_dir / f"{stem.name}.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return meta


# ---------------------------------------------------------------- meme

def meme(image: Path, output: Path, top: str, bottom: str, font: Path) -> Path:
    vt.require_tool("ffmpeg")
    if not font.is_file():
        raise ToolkitError(f"Font file is missing: {font}")
    with tempfile.TemporaryDirectory(prefix="v2-meme-") as tmp:
        filters = ["scale='min(1080,iw)':-2"]
        for index, (text, y) in enumerate(((top, "h*0.04"), (bottom, "h-text_h-h*0.04"))):
            if not text.strip():
                continue
            text_file = Path(tmp) / f"t{index}.txt"
            text_file.write_text(text.upper(), encoding="utf-8")
            filters.append(f"drawtext=textfile='{vt.ffmpeg_escape_path(text_file)}':fontfile='{vt.ffmpeg_escape_path(font)}':"
                           f"fontsize=h/11:fontcolor=white:borderw=5:bordercolor=black:x=(w-text_w)/2:y={y}")
        output.parent.mkdir(parents=True, exist_ok=True)
        vt.run(["ffmpeg", "-hide_banner", "-y", "-i", str(image), "-vf", ",".join(filters), "-frames:v", "1", "-update", "1", str(output)])
    return output


# ---------------------------------------------------------------- render

def validate_inserts(inserts: list[dict[str, Any]], output_duration: float) -> list[dict[str, Any]]:
    checked = []
    spans: list[tuple[float, float]] = []
    for index, item in enumerate(inserts, start=1):
        start, end = float(item.get("start", -1)), float(item.get("end", -1))
        if start < 0 or end <= start or end > output_duration + 1e-6:
            raise ToolkitError(f"Insert {index} has invalid final-timeline times")
        if end - start < 0.5:
            raise ToolkitError(f"Insert {index} is shorter than 0.5 s")
        mode = item.get("mode", "card")
        if mode not in MODES:
            raise ToolkitError(f"Insert {index} has unsupported mode '{mode}' (use card, full or pip)")
        path = Path(str(item.get("path", ""))).expanduser().resolve()
        if not path.is_file():
            raise ToolkitError(f"Insert {index} file not found: {path}")
        if any(start < e and s < end for s, e in spans):
            raise ToolkitError(f"Insert {index} overlaps another insert")
        spans.append((start, end))
        kind = "image" if path.suffix.lower() in IMAGE_EXT else "video"
        box = item.get("box")
        if box is not None:
            if mode == "full":
                raise ToolkitError(f"Insert {index}: a box is only for card or pip")
            try:
                bx, by, bw, bh = (float(box[k]) for k in ("x", "y", "w", "h"))
            except (KeyError, TypeError, ValueError):
                raise ToolkitError(f"Insert {index}: box needs numeric x, y, w, h (fractions of the frame)") from None
            if not (0 <= bx and 0 <= by and bw >= 0.1 and bh >= 0.06 and bx + bw <= 1.001 and by + bh <= 1.001):
                raise ToolkitError(f"Insert {index}: box must lie inside the frame and be at least 10% wide")
            box = {"x": bx, "y": by, "w": bw, "h": bh}
        checked.append({**item, "start": start, "end": end, "mode": mode, "path": path, "kind": kind,
                        "box": box, "clip_start": float(item.get("clip_start", 0.0))})
    return checked


def rounded_alpha(radius: int) -> str:
    r = radius
    inside = f"lte(hypot(abs(X-W/2)-(W/2-{r}),abs(Y-H/2)-(H/2-{r})),{r})"
    corner = f"gt(abs(X-W/2),W/2-{r})*gt(abs(Y-H/2),H/2-{r})"
    return f"geq=r='r(X,Y)':g='g(X,Y)':b='b(X,Y)':a='if({corner},if({inside},255,0),255)'"


def insert_filters(item: dict[str, Any], input_index: int, label: str, width: int, height: int, fps: int) -> tuple[list[str], str]:
    """Filters that turn one insert input into a positioned, faded RGBA layer.

    Returns (filter chains, overlay position expression "x:y")."""
    dur = item["end"] - item["start"]
    frames = max(1, round(dur * fps))
    parts: list[str] = []
    src = f"[{input_index}:v]"
    if item["kind"] == "video":
        base = (f"{src}trim=start={item['clip_start']:.3f}:duration={dur:.3f},setpts=PTS-STARTPTS,fps={fps},")
    else:
        base = f"{src}fps={fps},"
    mode = item["mode"]
    if mode == "full":
        chain = base + f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height}"
        if item["kind"] == "image":
            chain += (f",scale=ceil(iw*1.08/2)*2:-2,zoompan=z='min(1+0.06*on/{frames},1.06)':"
                      f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s={width}x{height}:fps={fps}")
        chain += ",format=rgba"
        position = "0:0"
    else:
        max_w, max_h, top = CARD_BOX if mode == "card" else PIP_BOX
        radius = CARD_RADIUS if mode == "card" else PIP_RADIUS
        box = item.get("box")
        if box:
            bx, by = round(box["x"] * width), round(box["y"] * height)
            max_w, max_h = max(2, round(box["w"] * width) // 2 * 2), max(2, round(box["h"] * height) // 2 * 2)
            radius = max(8, min(radius, max_w // 8, max_h // 8))
        chain = (base + f"scale={max_w}:{max_h}:force_original_aspect_ratio=decrease,"
                 f"scale=ceil(iw/2)*2:ceil(ih/2)*2,format=rgba,{rounded_alpha(radius)}")
        if box:
            position = f"{bx}+({max_w}-w)/2:{by}+({max_h}-h)/2"
        else:
            x = "(W-w)/2" if mode == "card" else "W-w-48"
            position = f"{x}:{top}"
    chain += (f",fade=t=in:st=0:d={FADE}:alpha=1,fade=t=out:st={max(0.0, dur - FADE):.3f}:d={FADE}:alpha=1,"
              f"trim=duration={dur:.3f},setpts=PTS-STARTPTS+{item['start']:.3f}/TB[{label}]")
    parts.append(chain)
    return parts, position


def command_fetch(args: argparse.Namespace) -> None:
    meta = fetch(args.url, Path(args.out_dir).expanduser().resolve(), args.name)
    print(json.dumps(meta, ensure_ascii=False, indent=2))


def command_meme(args: argparse.Namespace) -> None:
    out = meme(Path(args.image).expanduser().resolve(), Path(args.output).expanduser().resolve(),
               args.top or "", args.bottom or "", Path(args.font))
    print(f"Meme: {out}")


def _clamped_out(cuts: list[dict[str, Any]]):
    """Map a source time to output time; times inside a cut snap to the cut edge."""
    spans = sorted((float(c["start"]), float(c["end"])) for c in cuts)

    def to_out(t: float, prefer_end: bool) -> float:
        for a, b in spans:
            if a < t < b:
                t = a if prefer_end else b
        return vt.map_time_to_output(t, cuts)
    return to_out


def read_look(plan: dict[str, Any]) -> dict[str, Any]:
    raw = plan.get("look") or {}
    preset = str(raw.get("subtitle_preset", look.DEFAULT_PRESET))
    if preset not in look.PRESETS:
        raise ToolkitError(f"Unknown subtitle style: {preset}. Use one of {', '.join(look.PRESETS)}")
    accent = str(raw.get("accent", "gold"))
    try:
        look.accent_colors(accent)
    except ValueError as exc:
        raise ToolkitError(str(exc)) from exc
    text_case = str(raw.get("text_case", "as_approved"))
    if text_case not in look.TEXT_CASES:
        raise ToolkitError(f"look.text_case must be one of {', '.join(look.TEXT_CASES)}")
    size = float(raw.get("subtitle_scale", 1.0))
    if not look.SCALE_RANGE[0] <= size <= look.SCALE_RANGE[1]:
        raise ToolkitError(f"look.subtitle_scale must be between {look.SCALE_RANGE[0]} and {look.SCALE_RANGE[1]}")
    shade = str(raw.get("shade", "none"))
    shade_strength = float(raw.get("shade_strength", 0.5))
    try:
        look.shade_alpha_expr(shade, shade_strength)
    except ValueError as exc:
        raise ToolkitError(f"look.shade: {exc}") from exc
    try:
        custom = look.custom_style(raw.get("custom")) if preset == "custom" else None
        words = look.word_styles(raw.get("word_styles"))
    except ValueError as exc:
        raise ToolkitError(f"look: {exc}") from exc
    b, c = float(raw.get("brightness", 1.0)), float(raw.get("contrast", 1.0))
    if not (0.5 <= b <= 1.5 and 0.5 <= c <= 1.5):
        raise ToolkitError("look.brightness and look.contrast must be between 0.5 and 1.5")
    grade = {k: float(raw.get(k, d)) for k, d in (("saturation", 1.0), ("warmth", 0.0), ("vignette", 0.0), ("grain", 0.0))}
    try:
        look.color_filter(b, c, grade["saturation"], grade["warmth"])
        look.finish_filter(grade["vignette"], grade["grain"])
    except ValueError as exc:
        raise ToolkitError(f"look: {exc}") from exc
    return {"subtitle_preset": preset, "text_case": text_case, "subtitle_scale": size, "accent": accent, "shade": shade, "shade_strength": shade_strength, "brightness": b, "contrast": c, **grade,
            "voice_clean": bool(raw.get("voice_clean", False)), "sfx": bool(raw.get("sfx", False)),
            "smooth_zoom": bool(raw.get("smooth_zoom", True)), "custom": custom, "word_styles": words}


def loudnorm_two_pass(path: Path) -> None:
    probe = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-af",
                            "loudnorm=I=-14:TP=-1.5:LRA=11:print_format=json", "-f", "null", "-"],
                           capture_output=True, text=True)
    match = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", probe.stderr)
    if probe.returncode != 0 or not match:
        raise ToolkitError("Loudness measurement failed")
    m = json.loads(match.group(0))
    af = (f"loudnorm=I=-14:TP=-1.5:LRA=11:measured_I={m['input_i']}:measured_TP={m['input_tp']}:"
          f"measured_LRA={m['input_lra']}:measured_thresh={m['input_thresh']}:offset={m['target_offset']}:linear=true")
    tmp = path.with_name(path.stem + ".loud" + path.suffix)
    vt.run(["ffmpeg", "-hide_banner", "-y", "-i", str(path), "-c:v", "copy", "-af", af + ",aresample=48000,aformat=channel_layouts=mono|stereo",
            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(tmp)])
    tmp.replace(path)


def person_matte_file(source: Path, workspace: str | None) -> str:
    """The cached person matte of this exact source (motion_effects.py matte), or a clear refusal."""
    me = motion()
    pm, _ = me._matte_modules()
    folder = Path(workspace).expanduser().resolve() if workspace else me.TOOLKIT_ROOT / "job"
    meta = pm.require_matte(source, folder)
    return str(Path(meta["dir"]) / meta.get("file", "matte.mkv"))


def subtitle_faces(source: Path, timeline: list[dict[str, float]], inserts: list[dict[str, Any]],
                   scenes: list[dict[str, Any]], smooth: list[tuple[float, float, float]], sampler=None,
                   anchored: bool = False):
    """faces_for(segment) for subtitle_fit: padded face boxes on the 1080x1920 canvas under one subtitle.
    Not checked (status skipped) during a full-screen insert or an effect that shows the speaker in a shape."""
    fd, why = motion()._face_module()
    covers = [(i["start"], i["end"], "повноекранна вставка") for i in inserts if i.get("mode") == "full"]
    covers += [(sc["start"], sc["end"], "ефект з мовцем у фігурі") for sc in scenes if sc["effect"] in effects.INTERRUPTS]

    def faces_for(seg: dict[str, Any]) -> dict[str, Any]:
        a, b = float(seg["start"]), float(seg["end"])
        for c0, c1, what in covers:
            if c0 < b and a < c1:
                return {"status": "skipped", "reason": what, "faces": []}
        if fd is None and sampler is None:
            return {"status": "unavailable", "reason": why or "face detector not installed", "faces": []}
        window = effects.source_window(timeline, a, b)
        if window is None:
            return {"status": "skipped", "reason": "немає кадру джерела", "faces": []}
        result = (sampler or fd.sample_faces)(source, window[0], window[1], subfit.FACE_SAMPLES)
        if result.get("status") != "ok":
            return {"status": result.get("status", "unavailable"), "reason": result.get("reason", ""), "faces": []}
        zoom = 1.0
        for seg_t in timeline:   # digital punch-in of this take (static zoom events)
            if seg_t["start"] <= window[0] < seg_t["end"]:
                zoom = float(seg_t.get("zoom", 1.0))
        zoom = max([zoom] + [z for z0, z1, z in smooth if z0 < b and a < z1])
        pad = fd.pad_face if fd is not None else (lambda f: f)
        boxes = [pad(f) for f in result["faces"]]
        if zoom > 1.0001 and anchored:   # zoom about the tracked face: the box grows about its own centre
            boxes = [{"x": f["x"] - f["w"] * (zoom - 1) / 2, "y": f["y"] - f["h"] * (zoom - 1) / 2,
                      "w": f["w"] * zoom, "h": f["h"] * zoom} for f in boxes]
        elif zoom > 1.0001:
            boxes = [fd.zoom_box(f, zoom) if fd is not None else f for f in boxes]
        return {"status": "ok", "faces": [{k: float(f[k]) for k in ("x", "y", "w", "h")} for f in boxes]}
    return faces_for


REVIEW_MAX = 36       # tiles on one review sheet
REVIEW_MERGE = 0.25   # moments closer than this share one tile


def review_moments(duration: float, kept: list[tuple[float, float]], inserts: list[dict[str, Any]],
                   scenes: list[dict[str, Any]], trans: list[dict[str, Any]], titles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Output-timeline moments where a reel most often goes visibly wrong: the start, every join after a cut,
    every transition, insert, effect and title, and the end. One frame of each goes on the review sheet."""
    raw: list[tuple[float, str]] = [(0.1, "початок")]
    at = 0.0
    for a, b in kept[:-1]:
        at += b - a
        raw.append((at + 0.12, "склейка"))
    raw += [(sum(transitions.window(tr)) / 2 if tr["type"] in transitions.SPLIT else float(tr["at"]), f"перехід {tr['type']}")
            for tr in trans]
    raw += [((i["start"] + i["end"]) / 2, "вставка") for i in inserts]
    raw += [((s["start"] + s["end"]) / 2, f"ефект {s['effect']}") for s in scenes]
    raw += [((float(t["start"]) + float(t["end"])) / 2, "заголовок") for t in titles]
    raw.append((duration - 0.3, "кінець"))
    moments: list[dict[str, Any]] = []
    for t, label in sorted((round(min(max(0.05, t), max(0.05, duration - 0.05)), 3), label) for t, label in raw):
        if moments and t - moments[-1]["at"] < REVIEW_MERGE:
            if label not in moments[-1]["what"]:
                moments[-1]["what"].append(label)
        else:
            moments.append({"at": t, "what": [label]})
    return moments


def review_sheet(video: Path, moments: list[dict[str, Any]], out_png: Path, font: Path) -> dict[str, Any]:
    """One frame of the finished reel per moment, labelled with time and what happens there, in a grid."""
    shown = moments[:REVIEW_MAX]
    if not shown:
        raise ToolkitError("No moments for the review sheet")
    cols, (tw, th) = 4, (360, 640)
    with tempfile.TemporaryDirectory(prefix="review-sheet-") as tmp:
        temp = Path(tmp)
        for n, m in enumerate(shown, start=1):
            vf = f"scale={tw}:{th}:force_original_aspect_ratio=decrease,pad={tw}:{th}:(ow-iw)/2:(oh-ih)/2:color=black"
            if font.is_file():
                label = temp / f"l{n:03d}.txt"
                label.write_text(f"{n}  {m['at']:.2f} с\n" + " + ".join(m["what"]), encoding="utf-8")
                vf += (f",drawbox=x=0:y=0:w=iw:h=58:color=black@0.7:t=fill,drawtext=fontfile='{vt.ffmpeg_escape_path(font)}':"
                       f"textfile='{vt.ffmpeg_escape_path(label)}':fontsize=20:line_spacing=4:fontcolor=white:x=10:y=8")
            vt.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{m['at']:.3f}", "-i", str(video),
                    "-frames:v", "1", "-vf", vf, str(temp / f"t-{n:03d}.png")])
        for n in range(len(shown) + 1, -(-len(shown) // cols) * cols + 1):  # fill the last row
            vt.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    f"color=c=0x202020:s={tw}x{th}", "-frames:v", "1", str(temp / f"t-{n:03d}.png")])
        rows = -(-len(shown) // cols)
        out_png.parent.mkdir(parents=True, exist_ok=True)
        vt.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-framerate", "1", "-i", str(temp / "t-%03d.png"),
                "-vf", f"tile={cols}x{rows}:padding=8:color=0x202020", "-frames:v", "1", "-update", "1", str(out_png)])
    if not out_png.is_file():
        raise ToolkitError("The review sheet was not written")
    return {"file": str(out_png), "tiles": len(shown), "skipped": len(moments) - len(shown)}


def command_render(args: argparse.Namespace) -> None:
    vt.require_tool("ffmpeg")
    source = Path(args.input).expanduser().resolve()
    source_info = vt.probe_video(source)
    if not source_info["has_audio"]:
        raise ToolkitError("An original audio stream is required so that speech is preserved")
    plan = vt.load_json(Path(args.plan).expanduser().resolve())
    if plan.get("version") != 1:
        raise ToolkitError("edit_plan.json must have version: 1")
    subtitle_path = Path(args.subtitles).expanduser().resolve() if args.subtitles else None
    subtitles = vt.check_render_lock(source, Path(args.approval).expanduser().resolve(), subtitle_path)
    if getattr(args, "clean_preview", False):
        # same lock as a normal render (the approved subtitles must be given and match); they are only left unburned so
        # the review page can draw its live subtitle preview on a clean copy of the same cut
        if subtitles is None:
            raise ToolkitError("--clean-preview needs the approved subtitles (--subtitles)")
        subtitles = None
        print("Clean preview copy: approved subtitles checked, not burned in (for the review page only, not a delivery)")
    transcript = vt.load_json(Path(args.transcript).expanduser().resolve()) if args.transcript else None
    style = read_look(plan)
    if subtitles is not None:
        missing = look.missing_fonts(look.required_fonts(style["subtitle_preset"], style["custom"], style["word_styles"]))
        if missing:
            raise ToolkitError("Fonts for this subtitle style are not installed: " + ", ".join(missing)
                               + ". Run: bash VIDEO-EDITING-TOOLKIT/v2/setup_fonts.sh")

    cuts, zoom_events = plan.get("cuts", []), plan.get("zoom_events", [])
    track = None
    if getattr(args, "face_track", None):   # frame-by-frame face track: zooms stay on the face, 16:9 is reframed
        try:
            track = facetrack.Track(facetrack.load(Path(args.face_track).expanduser().resolve(), source))
        except (facetrack.TrackError, OSError, ValueError) as exc:
            raise ToolkitError(f"Face track: {exc}") from exc
    music_plan = None
    if plan.get("music"):
        try:
            music_plan = music.validate_plan(plan["music"])
        except music.MusicError as exc:
            raise ToolkitError(str(exc)) from exc
    quiet = None
    if transcript:   # «жодне слово не вирізано»: shown before the render; check-words is the gate
        try:
            quiet = _silences(source, vt.resolve_noise_db("auto", source)[0], 0.1)
        except ToolkitError:
            quiet = None
        print(words_report(check_words(cuts, transcript, quiet)))
    if style["smooth_zoom"]:
        timeline = vt.make_timeline(float(source_info["duration_seconds"]), cuts, [])
        to_out = _clamped_out(cuts)
        smooth = []
        for z in zoom_events:
            a, b = to_out(float(z["start"]), False), to_out(float(z["end"]), True)
            if b > a:
                smooth.append((a, b, float(z.get("zoom", 1.0)), z.get("ramp")))
        zoom_expr = look.smooth_zoom_expr(smooth)
    else:
        smooth = []
        timeline = vt.make_timeline(float(source_info["duration_seconds"]), cuts, zoom_events)
        zoom_expr = "1"
    output_duration = sum(s["end"] - s["start"] for s in timeline)
    trans = transitions.validate(plan.get("transitions", []), timeline, float(source_info["duration_seconds"]),
                                 output_duration, ToolkitError)
    splits = [tr for tr in trans if tr["type"] in transitions.SPLIT]
    if any(not tr["lips_ok"] for tr in splits):   # picture and voice must match: never show lips saying other words
        if transcript is None:
            raise ToolkitError("J-cut / L-cut needs --transcript: the render checks that the shown picture is not a person "
                               "saying other words")
        spoken = [w for seg in transcript.get("segments", []) for w in (seg.get("words") or [seg])]
        lips = transitions.lip_problems(splits, spoken, lambda a, b: _sound(a, b, quiet or []))
        if lips:
            raise ToolkitError("Картинка й голос не збігатимуться — нічого не змонтовано:\n  " + "\n  ".join(lips)
                               + "\nЗменш duration, прибери цей перехід або постав \"lips_ok\": true, лише якщо в цьому кадрі "
                               "не видно губ мовця (інший ракурс, руки, екран) і людина це погодила.")
    punch = transitions.zoom_terms(trans)
    if punch:
        zoom_expr = zoom_expr + "+" + "+".join(punch)
    zoom_chain = look.zoom_filter(zoom_expr, track.zoom_anchor(timeline) if track is not None and zoom_expr != "1" else None)
    # the approved cover as the first frames: same check as V1 (exact PNG approval, never hides the first subtitle)
    cover_job = vt.check_cover_for_render(plan, args, subtitles, cuts, output_duration)
    inserts = validate_inserts(plan.get("inserts", []), output_duration)
    scenes = effects.validate_effects(plan.get("effects", []), output_duration, inserts, motion(), timeline) if plan.get("effects") else []
    transitions.conflicts(trans, scenes, inserts, effects.INTERRUPTS, ToolkitError)
    split_matte = None
    if any(sc["effect"] == "split" for sc in scenes):
        split_matte = person_matte_file(source, getattr(args, "workspace", None))
    missing_fx = look.missing_fonts(sorted(effects.required_fonts(scenes)))
    if missing_fx:
        raise ToolkitError("Fonts for the text effects are not installed: " + ", ".join(missing_fx)
                           + ". Run: bash VIDEO-EDITING-TOOLKIT/v2/setup_fonts.sh")
    titles = plan.get("titles", [])
    for index, title in enumerate(titles, start=1):
        start, end = float(title.get("start", -1)), float(title.get("end", -1))
        if start < 0 or end <= start or end > output_duration:
            raise ToolkitError(f"Title event {index} has invalid output-timeline times")
    try:  # AI LAB library sounds by name (sfx_library.py), checked against the approved rules
        library_sfx = sfxlib.resolve_events(plan.get("sfx", []), output_duration)
        spans = []
        if library_sfx and subtitles is not None:
            spans = sfxlib.emphasis_spans(look.word_timings(subtitles, transcript), lambda t: vt.map_time_to_output(t, cuts))
        rule_problems = sfxlib.check_rules(library_sfx, spans)
    except sfxlib.SfxError as exc:
        raise ToolkitError(str(exc)) from exc
    if rule_problems:
        raise ToolkitError("Sounds break the approved rules «коли який звук»:\n  " + "\n  ".join(rule_problems)
                           + "\nMove or remove them, or mark one with \"rule_ok\": true only after the person approved it.")
    if library_sfx and style["sfx"]:
        raise ToolkitError("Use either library sounds (plan.sfx) or the generated whoosh/pop (look.sfx), not both: "
                           "they would double on the same moments")
    fps = int(plan.get("fps", 30))
    config = vt.load_json(Path(args.config).expanduser().resolve()) if args.config else vt.load_json(vt.DEFAULT_CONFIG)
    width, height = 1080, 1920

    output = Path(args.output).expanduser().resolve()
    if output == source:
        raise ToolkitError("Output path must not overwrite the source video")
    output.parent.mkdir(parents=True, exist_ok=True)
    warnings: list[str] = []
    fit_log: list[str] = []
    fitted = None
    safe_issues = look.safe_zone_report(style["subtitle_preset"], config, inserts, titles, style["subtitle_scale"], style["custom"])
    if subtitles is None:
        safe_issues = [i for i in safe_issues if not i.startswith("Субтитри")]
    track_sampler = track.sampler() if track is not None else None
    face_notes = [effects.place(scene, source, timeline, motion(), track_sampler) for scene in scenes]
    if scenes:
        sub_rect = look.subtitle_area(style["subtitle_preset"], config, style["subtitle_scale"], style["custom"]) if subtitles is not None else None
        safe_issues += effects.layout_issues(scenes, motion(), look, sub_rect)
    with tempfile.TemporaryDirectory(prefix="v2-render-") as temp_name:
        temp = Path(temp_name)
        parts, labels = [], []
        inputs = ["-i", str(source)]

        def piece_picture(start: float, end: float, zoom: float) -> str:
            """Scale, 9:16 crop, punch-in and frame rate of one source range."""
            frame_crop, seg_zoom = f"crop={width}:{height}", f"crop={width}:{height}"
            if track is not None:   # the 9:16 window and a static punch-in follow the tracked face
                ex = track.segment_exprs(start, end, f"(t+{start:.3f})")
                if track.reframe:
                    frame_crop = f"crop={width}:{height}:x='clip({ex['crop_x']},0,iw-ow)':y='clip({ex['crop_y']},0,ih-oh)'"
                if zoom > 1.0001:
                    seg_zoom = (f"crop={width}:{height}:x='clip(({ex['face_x']})*{zoom:.4f}-({ex['face_x']}),0,iw-ow)':"
                                f"y='clip(({ex['face_y']})*{zoom:.4f}-({ex['face_y']}),0,ih-oh)'")
            return (f"scale={width}:{height}:force_original_aspect_ratio=increase,{frame_crop},"
                    f"scale=ceil(iw*{zoom:.4f}/2)*2:ceil(ih*{zoom:.4f}/2)*2,{seg_zoom},fps={fps}:start_time=0,setsar=1")

        # The picture is timed from the exact cut (not from its first frame), like the voice: a cut between two frames
        # would otherwise pull the picture up to one frame ahead of the voice.
        for index, seg in enumerate(timeline):
            parts.append(f"[0:v]trim=start={seg['start']:.3f}:end={seg['end']:.3f},setpts=PTS-{seg['start']:.3f}/TB,"
                         f"{piece_picture(seg['start'], seg['end'], float(seg['zoom']))}[v{index}]")
            parts.append(f"[0:a]atrim=start={seg['start']:.3f}:end={seg['end']:.3f},asetpts=PTS-STARTPTS[a{index}]")
        pictures = [f"v{index}" for index in range(len(timeline))]
        for n, tr in enumerate(splits):   # J-cut / L-cut: only the picture of one piece changes; the voice is untouched
            new = transitions.split_index(timeline, tr)
            shown, under = (new - 1, new) if tr["type"] == "j-cut" else (new, new - 1)
            start, end = transitions.split_shown(tr)
            patch = inputs.count("-i")
            inputs += ["-ss", f"{start:.3f}", "-t", f"{end - start + 0.2:.3f}", "-i", str(source)]
            parts.append(f"[{patch}:v]{piece_picture(start, end, float(timeline[shown]['zoom']))}[sp{n}src]")
            under_seg = timeline[under]
            parts += transitions.split_overlay(tr, f"sp{n}src", pictures[under], f"sp{n}", under_seg["end"] - under_seg["start"], fps)
            pictures[under] = f"sp{n}"
        for index, picture in enumerate(pictures):
            labels += [f"[{picture}]", f"[a{index}]"]
        parts.append("".join(labels) + f"concat=n={len(timeline)}:v=1:a=1[vcat][acat]")
        base = [zoom_chain]
        color = look.color_filter(style["brightness"], style["contrast"], style["saturation"], style["warmth"])
        if color:
            base.append(color)
        base += transitions.main_filters(trans)
        base.append("format=yuv420p,setsar=1")
        parts.append(f"[vcat]{','.join(base)}[vbase]")
        video = "vbase"

        alpha = look.shade_alpha_expr(style["shade"], style["shade_strength"])
        if alpha:  # one gradient frame, made once, overlaid under inserts, titles and subtitles
            shade_png = temp / "shade.png"
            vt.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    f"color=c=black:s={width}x{height}:d=1,format=rgba", "-vf",
                    f"geq=r=0:g=0:b=0:a='{alpha}'", "-frames:v", "1", "-update", "1", str(shade_png)])
            shade_input = inputs.count("-i")
            inputs += ["-loop", "1", "-t", f"{output_duration + 0.5:.3f}", "-i", str(shade_png)]
            parts.append(f"[{shade_input}:v]format=rgba[shade];[{video}][shade]overlay=0:0:shortest=1,format=yuv420p[vshade]")
            video = "vshade"
        offset = inputs.count("-i") - 1  # input numbers of inserts shift past the J/L-cut reads and the shade frame
        for index, item in enumerate(inserts, start=1):
            if item["kind"] == "image" and item["mode"] == "full":
                inputs += ["-i", str(item["path"])]  # one frame; zoompan makes the motion
            elif item["kind"] == "image":
                inputs += ["-loop", "1", "-t", f"{item['end'] - item['start'] + 0.5:.3f}", "-i", str(item["path"])]
            else:
                inputs += ["-stream_loop", "-1", "-i", str(item["path"])]
            chains, position = insert_filters(item, index + offset, f"ins{index}", width, height, fps)
            parts += chains
            parts.append(f"[{video}][ins{index}]overlay={position}:eof_action=pass:"
                         f"enable='between(t,{item['start']:.3f},{item['end']:.3f})'[vi{index}]")
            video = f"vi{index}"
            for title in titles:
                if item["mode"] != "full" and float(title["start"]) < item["end"] and item["start"] < float(title["end"]):
                    warnings.append(f"Insert at {item['start']:.2f}s overlaps title '{title.get('text', '')}'")

        for index, scene in enumerate(scenes):  # above inserts, below titles and subtitles
            if scene["effect"] == "checklist":
                parts.append(f"[{video}]{','.join(effects.draw_filters(scene, temp, motion()))}[vfx{index}]")
            elif scene["effect"] in effects.INTERRUPTS:
                fx_input = inputs.count("-i")  # a second read of the same take, so the main stream is not buffered
                inputs += ["-ss", f"{scene['source_start']:.3f}", "-t", f"{scene['end'] - scene['start'] + 0.3:.3f}",
                           "-i", str(source)]
                if scene["effect"] == "split":
                    inputs += effects.split_inputs(scene, split_matte)
                inputs += effects.image_inputs(scene)
                parts += effects.interrupt_chain(scene, fx_input, f"fxl{index}", fps, color)
                parts.append(f"[{video}][fxl{index}]overlay=0:0:eof_action=pass:"
                             f"enable='between(t,{scene['start']:.3f},{scene['end']:.3f})'[vfx{index}]")
            else:
                continue
            video = f"vfx{index}"
        neg_ass = effects.negative_mask_ass(scenes, vt.ass_time, vt.ass_escape)
        if neg_ass:  # «Негатив у літерах»: the picture in negative colours inside the letters
            neg_path = temp / "negative-mask.ass"
            neg_path.write_text(neg_ass, encoding="utf-8")
            parts += effects.negative_chain(video, "vneg", vt.ffmpeg_escape_path(neg_path), width, height, fps, output_duration)
            video = "vneg"
        for index, tr in enumerate(trans):  # transitions that need the source read again around the cut
            reads = transitions.needs_inputs(tr)
            if not reads:
                continue
            first = inputs.count("-i")
            for start, length in reads:
                inputs += ["-ss", f"{max(0.0, start):.3f}", "-t", f"{length + 0.1:.3f}", "-i", str(source)]
            parts += transitions.overlay_chain(tr, list(range(first, first + len(reads))), f"tr{index}", fps, color)
            a, b = transitions.window(tr)
            parts.append(f"[{video}][tr{index}]overlay=0:0:eof_action=pass:enable='between(t,{a:.3f},{b:.3f})'[vtr{index}]")
            video = f"vtr{index}"
        finish = look.finish_filter(style["vignette"], style["grain"])
        if finish:  # vignette / grain over picture, inserts and transitions; text and subtitles stay clean
            parts.append(f"[{video}]{finish},format=yuv420p[vfinish]")
            video = "vfinish"
        fx_ass = effects.text_ass(scenes, look.accent_colors(style["accent"])["hex"], vt.ass_time, vt.ass_escape)
        if fx_ass:
            fx_path = temp / "effects.ass"
            fx_path.write_text(fx_ass, encoding="utf-8")
            parts.append(f"[{video}]ass='{vt.ffmpeg_escape_path(fx_path)}'[vfxtext]")
            video = "vfxtext"
        for scene in scenes:
            for title in titles:
                if float(title["start"]) < scene["end"] and scene["start"] < float(title["end"]):
                    warnings.append(f"Effect at {scene['start']:.2f}s overlaps title '{title.get('text', '')}'")

        font = Path(config.get("graphics", {}).get("font_file", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"))
        for index, title in enumerate(titles):
            text_path = temp / f"title-{index}.txt"
            text_path.write_text(str(title.get("text", "")), encoding="utf-8")
            if not str(title.get("text", "")).strip():
                continue
            y_expr = {"top": "220", "center": "(h-text_h)/2", "bottom": "h-text_h-560"}.get(title.get("position", "top"))
            if y_expr is None:
                raise ToolkitError("Unsupported title position")
            color_value = str(title.get("color", "white"))
            if not all(ch.isalnum() or ch in "#@" for ch in color_value):
                raise ToolkitError(f"Unsafe title color value: {color_value}")
            parts.append(
                f"[{video}]drawtext=textfile='{vt.ffmpeg_escape_path(text_path)}':fontfile='{vt.ffmpeg_escape_path(font)}':"
                f"fontsize={int(title.get('font_size', 70))}:fontcolor={color_value}:borderw=4:bordercolor=black@0.75:"
                f"x=(w-text_w)/2:y={y_expr}:enable='between(t,{float(title['start']):.3f},{float(title['end']):.3f})'[vt{index}]")
            video = f"vt{index}"

        if subtitles is not None:
            ass_path = temp / "captions.ass"
            subtitles = look.apply_case(subtitles, style["text_case"])  # display only; lock already checked
            vt.map_subtitles(subtitles, cuts)  # same validation as V1 (times inside cuts, overlaps)
            ass_text = look.subtitle_preset_ass(style["subtitle_preset"], subtitles, transcript, config,
                                                lambda t: vt.map_time_to_output(t, cuts), vt.ass_time, vt.ass_escape,
                                                accent=style["accent"], scale=style["subtitle_scale"],
                                                auto_caps=style["text_case"] != "lower",
                                                custom=style["custom"], words=style["word_styles"], fps=fps)
            if style["subtitle_preset"] not in look.LIBRARY:
                ass_text = look.scale_ass(ass_text, style["subtitle_scale"])
            # every subtitle measured as drawn: kept inside the frame, out of the Instagram zones and off the face
            segments = [{"start": s["start"], "end": s["end"], "text": " ".join(w["t"] for w in s["words"])}
                        for s in look.preview_segments(subtitles, transcript, lambda t: vt.map_time_to_output(t, cuts))]
            try:
                fitted = subfit.fit(ass_text, segments, temp, look.SAFE_ZONES, look.ZONE_NAMES,
                                    subtitle_faces(source, timeline, inserts, scenes, smooth,
                                                   getattr(args, "face_sampler", None) or track_sampler,
                                                   anchored=track is not None))
            except subfit.FitError as exc:
                raise ToolkitError(str(exc)) from exc
            if getattr(args, "subtitle_fit_report", None):
                Path(args.subtitle_fit_report).expanduser().write_text(json.dumps(
                    {k: fitted[k] for k in ("subtitles", "issues", "notes", "face_status")}, ensure_ascii=False, indent=2),
                    encoding="utf-8")
            if fitted["issues"] and not getattr(args, "allow_subtitle_issues", False):
                raise ToolkitError("Subtitles do not fit even after moving and shrinking to 70 % — nothing was rendered:\n  "
                                   + "\n  ".join(fitted["issues"])
                                   + "\nShorten or split these approved subtitles (new approval), pick a smaller size or another "
                                   "style, or render with --allow-subtitle-issues only after the person accepted it.")
            fit_log = subfit.summary_lines(fitted) + [f"SUBTITLE NOTE: {n}" for n in fitted["notes"]] \
                + [f"SUBTITLE ACCEPTED BY PERSON: {i}" for i in fitted["issues"]]
            safe_issues = [i for i in safe_issues if not i.startswith("Субтитри")]  # measured check replaces the estimate
            ass_path.write_text(fitted["ass"], encoding="utf-8")
            parts.append(f"[{video}]ass='{vt.ffmpeg_escape_path(ass_path)}'[vsub]")
            video = "vsub"

        voice = (look.VOICE_CLEAN + ",") if style["voice_clean"] else ""
        sfx = look.sfx_events(inserts, titles) if style["sfx"] else []
        if music_plan is not None:   # the requested background track, ducked under the voice (music.py)
            mono = int((source_info.get("audio") or {}).get("channels") or 2) == 1
            to_stereo = "pan=stereo|c0=c0|c1=c0" if mono else "aformat=channel_layouts=stereo"
            parts.append(f"[acat]{voice}aresample=48000,{to_stereo}[avoicepre]")
            m_index = inputs.count("-i")
            inputs += music.input_args(music_plan, output_duration)
            parts += music.mix_chain("avoicepre", m_index, music_plan, output_duration, "acatm")
            voice = ""
            acat = "acatm"
        else:
            acat = "acat"
        if sfx or library_sfx:
            # a mono voice is copied to both channels at full level (the default up-mix would lower it by 3 dB)
            mono = int((source_info.get("audio") or {}).get("channels") or 2) == 1
            to_stereo = "pan=stereo|c0=c0|c1=c0" if mono else "aformat=channel_layouts=stereo"
            parts.append(f"[{acat}]{voice}aresample=48000,{to_stereo}[avoice]")
            mix = ["[avoice]"]
            first_extra = inputs.count("-i")
            for n, (kind, at) in enumerate(sfx):
                inputs += ["-f", "lavfi", "-i", look.WHOOSH_SRC if kind == "whoosh" else look.POP_SRC]
                ms = int(round(at * 1000))
                vol = 0.30 if kind == "whoosh" else 0.40
                parts.append(f"[{first_extra + n}:a]volume={vol},adelay={ms}|{ms}[sfx{n}]")
                mix.append(f"[sfx{n}]")
            for n, event in enumerate(library_sfx):
                index = inputs.count("-i")
                inputs += ["-i", str(event["path"])]
                ms = int(round(event["at"] * 1000))
                cut = ""
                if event["length"]:  # e.g. keyboard for exactly as long as the text types; soft end
                    fade = min(0.12, event["length"] / 3)
                    cut = f"atrim=end={event['length']:.3f},afade=t=out:st={event['length'] - fade:.3f}:d={fade:.3f},"
                parts.append(f"[{index}:a]aresample=48000,aformat=channel_layouts=stereo,asetpts=PTS-STARTPTS,{cut}"
                             f"volume={event['volume']:.4f},adelay={ms}|{ms}[lib{n}]")
                mix.append(f"[lib{n}]")
            # normalize=0 keeps the voice at its level; the limiter only catches peaks (same contract as V1)
            parts.append("".join(mix) + f"amix=inputs={len(mix)}:duration=first:dropout_transition=0:normalize=0,"
                         f"alimiter=limit={vt.SFX_LIMIT}:level=0:latency=1[aout]")
        else:
            parts.append(f"[{acat}]{voice}aresample=48000[aout]")

        if cover_job:  # on top of everything for its first seconds; added last so the other input indexes stay put
            cover_index = inputs.count("-i")
            inputs += ["-loop", "1", "-t", f"{cover_job['duration']:.3f}", "-i", str(cover_job["image"])]
            parts.append(f"[{cover_index}:v]scale={width}:{height}:force_original_aspect_ratio=increase,"
                         f"crop={width}:{height},fps={fps},setsar=1,format=yuva420p[coverimg]")
            parts.append(f"[{video}][coverimg]overlay=0:0:eof_action=pass[vcover]")
            video = "vcover"

        vt.run(["ffmpeg", "-hide_banner", "-y", *inputs, "-filter_complex", ";".join(parts),
                "-map", f"[{video}]", "-map", "[aout]", "-t", f"{output_duration:.3f}",
                "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(output)])
    if args.loudnorm:
        loudnorm_two_pass(output)
    for warning in warnings:
        print(f"WARNING: {warning}")
    for issue in safe_issues:
        print(f"SAFE ZONE: {issue}")
    if args.safe_zone_report:
        Path(args.safe_zone_report).expanduser().write_text(
            json.dumps({"ok": not safe_issues, "issues": safe_issues}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Rendered: {output}")
    for line in fit_log:
        print(line)
    if getattr(args, "subtitle_sheet", None):
        if fitted is None:
            print("Subtitle sheet: not made (no burned-in subtitles in this render)")
        else:
            try:
                sheet = subfit.contact_sheet(output, fitted, Path(args.subtitle_sheet).expanduser().resolve(), str(font), look.SAFE_ZONES)
            except subfit.FitError as exc:
                raise ToolkitError(f"Subtitle sheet failed: {exc}") from exc
            extra = f"; {sheet['skipped']} later subtitle(s) not on the sheet" if sheet["skipped"] else ""
            print(f"Subtitle sheet: {sheet['file']} ({sheet['tiles']} frame(s) of the rendered reel{extra}) — "
                  "send it with the version and look at it by eye: red = Instagram zones, orange = subtitle, green = face")
    if getattr(args, "review_sheet", None):
        kept = vt.remove_intervals(float(source_info["duration_seconds"]), cuts)
        moments = review_moments(output_duration, kept, inserts, scenes, trans, titles)
        sheet = review_sheet(output, moments, Path(args.review_sheet).expanduser().resolve(), font)
        extra = f"; {sheet['skipped']} later moment(s) not on the sheet — look at them in the MP4" if sheet["skipped"] else ""
        print(f"Review sheet: {sheet['file']} ({sheet['tiles']} frame(s): start, joins, transitions, inserts, effects, "
              f"titles, end{extra}) — look at it yourself before sending the version")
    if style["word_styles"] and style["subtitle_preset"] in look.LIBRARY:
        print(f"WARNING: word styles ({len(style['word_styles'])}) are not drawn in library style {style['subtitle_preset']}; tell the person")
    elif style["word_styles"]:
        print(f"Word styles: {len(style['word_styles'])} word(s) restyled (display only)")
    print(f"Look: subtitles={style['subtitle_preset']}/{style['accent']}@{style['subtitle_scale']:.2f}/{style['text_case']} shade={style['shade']}:{style['shade_strength']} brightness={style['brightness']} contrast={style['contrast']} "
          f"voice_clean={style['voice_clean']} sfx={len(sfx)} sounds={len(library_sfx)} smooth_zoom={style['smooth_zoom']}")
    for event in library_sfx:
        extra = f" {event['length']:.2f}s" if event["length"] else ""
        print(f"Sound: {event['at']:.2f}s {event['sound']} {event['db']:+.0f} dB{extra}")
        if event.get("credit"):
            print(f"Credit: {event['sound']}: {event['credit']}")
    if track is not None:
        d = track.data
        print(f"Face track: {d['frames_with_face']}/{d['frame_count']} frames with a face ({d['fps']:g} fps); "
              + ("the take is reframed to 9:16 around the face; " if track.reframe else "")
              + "zooms scale about the face — check the review sheet by eye")
    if music_plan is not None:
        print(music.render_note(music_plan))
    for scene, note in zip(scenes, face_notes):
        what = f"{len(scene['params']['items'])} items" if "items" in scene["params"] else scene["params"].get("text", scene["params"].get("color", ""))
        print(f"Effect: {scene['effect']} {scene['start']:.2f}-{scene['end']:.2f}s ({what}). {note}")
    for tr in trans:
        print(f"Transition: {tr['type']} at {tr['at']:.2f}s")
        if tr["type"] in transitions.SPLIT:
            a, b = transitions.window(tr)
            print(f"  only the picture moves: {a:.2f}-{b:.2f}s shows the other shot; voice, subtitles and length unchanged; "
                  + ("lips NOT CHECKED (lips_ok): look at this moment" if tr["lips_ok"] else "no words are spoken in the shown picture"))
    print(f"Inserts: {len(inserts)}; effects: {len(scenes)}; transitions: {len(trans)}; duration after cuts: {output_duration:.2f}s")


def command_cover_spec(args: argparse.Namespace) -> None:
    """state/cover from the page -> job/cover.json for V1 `cover` (PNG, grid checks) and `cover-approve`."""
    page = vt.load_json(Path(args.page).expanduser().resolve())
    source = Path(args.source).expanduser().resolve()
    plan = vt.load_json(Path(args.plan).expanduser().resolve()) if args.plan else {}
    info = vt.probe_video(source)
    timeline = vt.make_timeline(float(info["duration_seconds"]), plan.get("cuts", []), [])
    photo = Path(args.photo).expanduser().resolve() if args.photo else None
    try:
        spec = cover.page_to_spec(page, source, timeline, photo)
    except cover.CoverPageError as exc:
        raise ToolkitError(str(exc)) from exc
    missing = sorted({t["font"] for t in spec["texts"] if not Path(t["font"]).is_file()})
    if missing:
        raise ToolkitError("Cover fonts are not installed: " + ", ".join(missing) + ". Run: bash VIDEO-EDITING-TOOLKIT/v2/setup_fonts.sh")
    out = Path(args.out).expanduser().resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(spec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Cover spec: {out} ({spec['background']['type']}, {len(spec['texts'])} text block(s)); "
          f"next: video_toolkit.py cover --spec {out}")


def command_preview_data(args: argparse.Namespace) -> None:
    """Write approved subtitles on the output timeline (with word times) for the page's live preview."""
    subtitles = vt.load_json(Path(args.subtitles).expanduser().resolve())
    plan = vt.load_json(Path(args.plan).expanduser().resolve()) if args.plan else {}
    cuts = plan.get("cuts", [])
    vt.map_subtitles(subtitles, cuts)
    transcript = vt.load_json(Path(args.transcript).expanduser().resolve()) if args.transcript else None
    segments = look.preview_segments(subtitles, transcript, lambda t: vt.map_time_to_output(t, cuts))
    out = Path(args.output).expanduser().resolve()
    out.write_text(json.dumps({"segments": segments}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"Preview data: {out} ({len(segments)} segments)")


def command_style_preview(args: argparse.Namespace) -> None:
    """The four library styles laid out on the approved subtitles, for the style picker page (state/styles).

    Same layout as the render (look.library_styles), so what the person picks is what the reel shows."""
    subtitles = vt.load_json(Path(args.subtitles).expanduser().resolve())
    plan = vt.load_json(Path(args.plan).expanduser().resolve()) if args.plan else {}
    cuts = plan.get("cuts", [])
    vt.map_subtitles(subtitles, cuts)
    transcript = vt.load_json(Path(args.transcript).expanduser().resolve()) if args.transcript else None
    to_out = lambda t: vt.map_time_to_output(t, cuts)
    shown = look.apply_case(subtitles, args.text_case)
    styles = {}
    for name in look.library_styles.STYLES:
        blocks = look.library_styles.layout(name, look.word_timings(shown, transcript), to_out, args.scale,
                                            auto_caps=args.text_case != "lower")
        styles[name] = look.library_styles.preview(blocks)
    out = Path(args.output).expanduser().resolve()
    out.write_text(json.dumps({"version": 1, "styles": styles}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"Style preview: {out} ({', '.join(f'{k}: {len(v)} blocks' for k, v in styles.items())})")


PAGE_CLEAN_MAX_BYTES = 20 * 1024 * 1024


def command_page_data(args: argparse.Namespace) -> None:
    """Everything the review page needs for one version, in one run, so no part is forgotten.

    Writes into --out-dir: clean.mp4 (the same cut without burned-in subtitles, 540x960, for the live preview only),
    subtitles.json (state/subtitles), styles.json (state/styles), cuts.json (state/cuts), source-audio.m4a (the sound of
    the source before any cut, mono 64 kbps, so «Що вирізано» can play a cut edge before it is given back) and
    page-data.json, the list of what to upload and which page document each file goes to."""
    out_dir = Path(args.out_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    plan = vt.load_json(Path(args.plan).expanduser().resolve())
    text_case = read_look(plan)["text_case"]
    full = out_dir / "clean.full.mp4"
    command_render(argparse.Namespace(
        input=args.input, plan=args.plan, approval=args.approval, subtitles=args.subtitles, config=args.config,
        output=str(full), transcript=args.transcript, loudnorm=args.loudnorm, safe_zone_report=None,
        cover_approval=args.cover_approval, clean_preview=True, workspace=args.workspace, subtitle_fit_report=None,
        subtitle_sheet=None, allow_subtitle_issues=False))
    clean = out_dir / "clean.mp4"
    for crf in (28, 32, 36):   # the page takes at most 20 MiB per asset
        vt.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(full), "-vf", "scale=540:960",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf), "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(clean)])
        if clean.stat().st_size <= PAGE_CLEAN_MAX_BYTES:
            break
    else:
        raise ToolkitError(f"Clean preview copy is still over 20 MiB ({clean.stat().st_size} bytes)")
    full.unlink()
    common = argparse.Namespace(subtitles=args.subtitles, plan=args.plan, transcript=args.transcript)
    command_preview_data(argparse.Namespace(**vars(common), output=str(out_dir / "subtitles.json")))
    command_style_preview(argparse.Namespace(**vars(common), text_case=text_case, scale=1.0,
                                             output=str(out_dir / "styles.json")))
    command_cut_points(argparse.Namespace(input=args.input, plan=args.plan, transcript=args.transcript, output=str(out_dir / "cuts.json")))
    audio = out_dir / "source-audio.m4a"
    vt.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(Path(args.input).expanduser().resolve()),
            "-vn", "-ac", "1", "-c:a", "aac", "-b:a", "64k", "-movflags", "+faststart", str(audio)])
    if audio.stat().st_size > PAGE_CLEAN_MAX_BYTES:
        raise ToolkitError(f"Source audio copy is over 20 MiB ({audio.stat().st_size} bytes)")
    manifest = {
        "version": args.version,
        "upload": {"file": str(clean), "then": "state/video.clean = /_blob/<asset id>, written together with url and version"},
        "upload_audio": {"file": str(audio), "then": "state/cuts.audio = /_blob/<asset id>, added to cuts.json before writing it"},
        "write": {"state/subtitles": str(out_dir / "subtitles.json"), "state/styles": str(out_dir / "styles.json"),
                  "state/cuts": str(out_dir / "cuts.json")},
    }
    (out_dir / "page-data.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Page data for version {args.version}: {out_dir} (clean copy {clean.stat().st_size // 1024} KiB). "
          "Upload clean.mp4 and source-audio.m4a, then write state/video {url, version, note, clean} and the three state docs "
          "from page-data.json (state/cuts with audio)")


def command_style_samples(args: argparse.Namespace) -> None:
    """Short samples of the subtitle styles on the person's own video, for the style choice in chat.

    Every style is rendered with the approved subtitles (same render lock) and the accent colour from the person's
    design system, then cut to --length seconds from --at (reel timeline) at 540x960. Writes <style>.mp4, <style>.png
    (one frame), sheet.png (all frames side by side, in the order of samples.json) and samples.json. Review aid for
    the chat only, never a delivery; it stays in the gitignored job folder."""
    out_dir = Path(args.out_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    base = vt.load_json(Path(args.plan).expanduser().resolve())
    styles = args.styles.split(",") if args.styles else list(look.library_styles.STYLES)
    custom = None
    if getattr(args, "custom", None):
        custom = vt.load_json(Path(args.custom).expanduser().resolve())
    elif (base.get("look") or {}).get("custom"):
        custom = base["look"]["custom"]
    for st in styles:
        if st not in look.PRESETS or (st == "custom" and not custom):
            raise ToolkitError(f"Unknown subtitle style for samples: {st}" + (" (custom needs --custom or look.custom in the plan)" if st == "custom" else ""))
    if custom:
        try:
            custom = look.custom_style(custom)
        except ValueError as exc:
            raise ToolkitError(str(exc)) from exc
    try:
        look.accent_colors(args.accent)
    except ValueError as exc:
        raise ToolkitError(str(exc)) from exc
    done = []
    for st in styles:
        plan = json.loads(json.dumps(base))
        for key in ("cover", "effects", "inserts", "sfx", "transitions"):   # the sample shows the subtitles only
            plan.pop(key, None)
        plan["look"] = {**(plan.get("look") or {}), "subtitle_preset": st, "accent": args.accent}
        plan["look"].pop("custom", None)
        if st == "custom":
            plan["look"]["custom"] = custom
        tmp_plan = out_dir / f".{st}.plan.json"
        tmp_plan.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
        full = out_dir / f".{st}.full.mp4"
        command_render(argparse.Namespace(
            input=args.input, plan=str(tmp_plan), approval=args.approval, subtitles=args.subtitles, config=None,
            output=str(full), transcript=args.transcript, loudnorm=False, safe_zone_report=None, cover_approval=None,
            clean_preview=False, workspace=args.workspace, subtitle_fit_report=None, subtitle_sheet=None,
            allow_subtitle_issues=False))
        clip, still = out_dir / f"{st}.mp4", out_dir / f"{st}.png"
        vt.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{args.at:.3f}", "-i", str(full),
                "-t", f"{args.length:.3f}", "-vf", "scale=540:960", "-c:v", "libx264", "-preset", "veryfast", "-crf", "26",
                "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(clip)])
        vt.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{args.at + args.length * 0.6:.3f}",
                "-i", str(full), "-frames:v", "1", "-vf", "scale=540:960", str(still)])
        full.unlink()
        tmp_plan.unlink()
        done.append({"style": st, "name": look.PRESETS[st], "video": str(clip), "frame": str(still)})
    sheet = out_dir / "sheet.png"
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y"]
    for d in done:
        cmd += ["-i", d["frame"]]
    if len(done) > 1:
        cmd += ["-filter_complex", "".join(f"[{i}:v]scale=360:640[v{i}];" for i in range(len(done)))
                + "".join(f"[v{i}]" for i in range(len(done))) + f"hstack=inputs={len(done)}"]
    cmd += ["-frames:v", "1", str(sheet)]
    vt.run(cmd)
    (out_dir / "samples.json").write_text(json.dumps({"accent": args.accent, "at": args.at, "length": args.length,
                                                      "samples": done, "sheet": str(sheet)}, ensure_ascii=False, indent=2),
                                          encoding="utf-8")
    print(f"Style samples ({', '.join(d['style'] for d in done)}) in {out_dir}; sheet.png shows them left to right")


STYLE_DEMO_NAMES = {"case": "Кейс", "type_script": "Друк і рукопис", "stack": "Стос", "label_explain": "Мітка й пояснення",
                    "poster": "Афіша"}
STYLE_DEMO_SUBS = {"version": 1, "language": "uk", "segments": [
    {"start": 0.3, "end": 3.1, "parts": [{"text": "коли ти", "style": "normal"}, {"text": "вчиш роками", "style": "gold"},
                                         {"text": "а говорити страшно", "style": "normal"}]},
    {"start": 3.3, "end": 6.3, "parts": [{"text": "і все одно", "style": "normal"}, {"text": "без результату", "style": "script"},
                                         {"text": "чому?", "style": "gold"}]}]}


def command_style_demo(args: argparse.Namespace) -> None:
    """The ready subtitle styles in motion on one sheet (3 per row), with sample text and the given accent.

    For the style question in chat, right after the subtitle text is approved: no video of the person is needed.
    Drawn by the same code as the render (look.subtitle_preset_ass with library_styles); the text is a sample."""
    vt.require_tool("ffmpeg")
    out = Path(args.output).expanduser().resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        look.accent_colors(args.accent)
    except ValueError as exc:
        raise ToolkitError(str(exc)) from exc
    missing = look.missing_fonts(look.library_styles.required_fonts())
    if missing:
        raise ToolkitError("Fonts for the ready styles are not installed: " + ", ".join(missing)
                           + ". Run: bash VIDEO-EDITING-TOOLKIT/v2/setup_fonts.sh")
    label_font = subprocess.run(["fc-match", "-f", "%{file}", "Inter:semibold"], capture_output=True, text=True).stdout.strip()
    duration = 6.8
    with tempfile.TemporaryDirectory() as tmp:
        temp, tiles = Path(tmp), []
        for i, st in enumerate(STYLE_DEMO_NAMES):
            ass = look.subtitle_preset_ass(st, json.loads(json.dumps(STYLE_DEMO_SUBS)), None, {}, lambda t: t,
                                           vt.ass_time, vt.ass_escape, accent=args.accent)
            ass_path = temp / f"{st}.ass"
            ass_path.write_text(ass, encoding="utf-8")
            name = temp / f"{st}.txt"
            name.write_text(STYLE_DEMO_NAMES[st], encoding="utf-8")
            tile = temp / f"{st}.mp4"
            label = (f",drawtext=textfile='{vt.ffmpeg_escape_path(name)}':fontfile='{vt.ffmpeg_escape_path(Path(label_font))}':"
                     f"fontsize=24:fontcolor=white:x=16:y=16:box=1:boxcolor=black@0.45:boxborderw=10") if label_font else ""
            vt.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    f"gradients=s=1080x1920:c0=0x4a4d55:c1=0x1d1f24:x0=0:y0=0:x1=1080:y1=1920:d={duration}:r=30",
                    "-vf", f"ass='{vt.ffmpeg_escape_path(ass_path)}',scale=414:736{label}",
                    "-t", f"{duration}", "-c:v", "libx264", "-preset", "veryfast", "-crf", "24", "-pix_fmt", "yuv420p", str(tile)])
            tiles.append(tile)
        cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y"]
        for t in tiles:
            cmd += ["-i", str(t)]
        cells = [f"{(i % 3) * 414}_{(i // 3) * 736}" for i in range(len(tiles))]
        cmd += ["-filter_complex", "".join(f"[{i}:v]" for i in range(len(tiles)))
                + f"xstack=inputs={len(tiles)}:layout={'|'.join(cells)}:fill=white,pad=iw+12:ih+12:6:6:white[v]", "-map", "[v]", "-c:v", "libx264", "-preset", "veryfast", "-crf", "24",
                "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out)]
        vt.run(cmd)
    print(f"Style demo: {out} ({', '.join(STYLE_DEMO_NAMES.values())}; accent {args.accent}; sample text)")


CUT_REASONS = ("pause", "take", "mistake", "filler", "repeat")


def removed_pieces(cuts: list[dict[str, Any]], transcript: dict[str, Any] | None) -> list[dict[str, Any]]:
    """What each cut removed, for the page's «Що вирізано»: where it sits in the reel, how long it was,
    why (pause, take, mistake, filler, repeat) and the words that were in it, if any."""
    merged = vt.merge_cuts([{"start": float(c["start"]), "end": float(c["end"]),
                             "reason": str(c.get("reason") or "other")} for c in cuts if float(c["end"]) > float(c["start"])])
    words = []
    if transcript:
        for seg in transcript.get("segments", []):
            for w in seg.get("words") or []:
                words.append((float(w["start"]), float(w["end"]), str(w.get("text", "")).strip()))
    out, removed = [], 0.0
    for c in merged:
        start, end = c["start"], c["end"]
        said = [t for a, b, t in words if t and start <= (a + b) / 2 < end]
        reasons = [r if r in CUT_REASONS else "other" for r in c["reason"].split("+")]
        out.append({"at": round(start - removed, 2), "start": round(start, 3), "end": round(end, 3),
                    "length": round(end - start, 2), "reason": "+".join(dict.fromkeys(reasons)),
                    **({"words": " ".join(said)[:200]} if said else {})})
        removed += end - start
    return out


INTENTIONAL_CUTS = {"take", "mistake", "filler", "repeat"}   # the person chose to drop these words
WORD_TOLERANCE = 0.08   # seconds: speech-recognition word edges are not exact


def _sound(a: float, b: float, silences: list[tuple[float, float]]) -> float:
    """Seconds of [a, b] that are NOT silence (speech recognition stretches word edges over pauses)."""
    if b <= a:
        return 0.0
    quiet = sum(max(0.0, min(b, e) - max(a, s)) for s, e in silences)
    return max(0.0, (b - a) - quiet)


def check_words(cuts: list[dict[str, Any]], transcript: dict[str, Any],
                silences: list[tuple[float, float]] | None = None) -> dict[str, Any]:
    """«Жодне слово не вирізано»: every spoken word either stays whole or sits in a cut the person chose
    (take, mistake, filler, repeat). A word inside a pause or unlabelled cut is lost; a cut edge inside
    a word clips it. Both are FAIL: the reel must show 0.

    With `silences` (from the source audio) only the part of a word that has sound counts: a cut counts
    as touching a word only when the text AND the audio say so (word edges from recognition are loose)."""
    silences = sorted(silences or [])
    merged = vt.merge_cuts([{"start": float(c["start"]), "end": float(c["end"]), "reason": str(c.get("reason") or "other")}
                            for c in cuts if float(c["end"]) > float(c["start"])])
    lost, clipped, dropped = [], [], []
    for seg in transcript.get("segments", []):
        for w in seg.get("words") or []:
            a, b, text = float(w["start"]), float(w["end"]), str(w.get("text", "")).strip()
            if not text or b <= a:
                continue
            word_sound = _sound(a, b, silences)
            if word_sound <= WORD_TOLERANCE:   # the recognised word sits in silence: nothing audible to lose
                continue
            for c in merged:
                overlap = _sound(max(a, c["start"]), min(b, c["end"]), silences)
                if overlap <= WORD_TOLERANCE:
                    continue
                item = {"word": text, "start": round(a, 2), "end": round(b, 2), "cut": [round(c["start"], 2), round(c["end"], 2)],
                        "reason": c["reason"]}
                if overlap >= word_sound - WORD_TOLERANCE:
                    (dropped if set(c["reason"].split("+")) <= INTENTIONAL_CUTS else lost).append(item)
                else:
                    clipped.append(item)
                break
    return {"lost": lost, "clipped": clipped, "dropped_on_purpose": dropped, "audio_checked": bool(silences),
            "status": "PASS" if not lost and not clipped else "FAIL"}


def words_report(result: dict[str, Any]) -> str:
    bad = len(result["lost"]) + len(result["clipped"])
    lines = [f"Перевірка слів: {bad} слів вирізано випадково ({'PASS' if not bad else 'FAIL'}); "
             f"навмисно прибрано (дублі, помилки, «еее», повтори): {len(result['dropped_on_purpose'])}."]
    if not result.get("audio_checked"):
        lines.append("Звук не перевірявся (немає --input): межі слів із розпізнавання неточні, тож можливі хибні «ОБРІЗАНО».")
    for w in result["lost"]:
        lines.append(f"- ВТРАЧЕНО «{w['word']}» {w['start']:.2f}–{w['end']:.2f} с: склейка {w['cut'][0]:.2f}–{w['cut'][1]:.2f} ({w['reason']})")
    for w in result["clipped"]:
        lines.append(f"- ОБРІЗАНО «{w['word']}» {w['start']:.2f}–{w['end']:.2f} с: край склейки {w['cut'][0]:.2f}–{w['cut'][1]:.2f} всередині слова")
    if bad:
        lines.append("Пересунь склейку в паузу або познач її причину (take / mistake / filler / repeat), якщо людина сама вирішила прибрати ці слова.")
    return "\n".join(lines)


def command_check_words(args: argparse.Namespace) -> None:
    plan = vt.load_json(Path(args.plan).expanduser().resolve())
    transcript = vt.load_json(Path(args.transcript).expanduser().resolve())
    silences = None
    if args.input:
        source = Path(args.input).expanduser().resolve()
        noise_db, _ = vt.resolve_noise_db(args.noise_db, source)
        silences = _silences(source, noise_db, 0.1)
    result = check_words(plan.get("cuts", []), transcript, silences)
    if args.output:
        vt.write_json(Path(args.output).expanduser().resolve(), result)
    print(words_report(result))
    if result["status"] == "FAIL":
        raise SystemExit(1)


def command_cut_points(args: argparse.Namespace) -> None:
    """Cuts of the current version on the final timeline, for the page («Перебивки й переходи»)."""
    info = vt.probe_video(Path(args.input).expanduser().resolve())
    plan = vt.load_json(Path(args.plan).expanduser().resolve())
    timeline = vt.make_timeline(float(info["duration_seconds"]), plan.get("cuts", []), [])
    points = [round(c["at"], 2) for c in transitions.cut_points(timeline)]
    transcript = vt.load_json(Path(args.transcript).expanduser().resolve()) if getattr(args, "transcript", None) else None
    removed = removed_pieces(plan.get("cuts", []), transcript)
    Path(args.output).expanduser().resolve().write_text(
        json.dumps({"points": points, "removed": removed}, ensure_ascii=False), encoding="utf-8")
    print(f"Cut points: {len(points)}; removed pieces: {len(removed)} "
          f"({sum(r['length'] for r in removed):.2f} s) -> write them to the page as state/cuts")


# ---------------------------------------------------------------- «Хід монтажу»: one honest percentage for chat and page

# key, Ukrainian name, weight in the overall percentage (sum 100)
PROGRESS_STEPS = [("prep", "Підготовка відео", 20), ("hook", "Хук", 5), ("look", "Вигляд ролика", 10), ("editor", "Редактор", 10),
                  ("inserts", "Перебивки й ефекти", 15), ("sound", "Звук", 10), ("build", "Збірка ролика", 30)]


def progress_doc(step: str, step_percent: float = 0, status: str = "working", now: str = "", eta_min: float | None = None,
                 version: int | None = None, skipped: list[str] | None = None, frames: list[str] | None = None) -> dict[str, Any]:
    """The page's state/progress doc and the one-line chat status. 100 % only with status done."""
    keys = [k for k, _, _ in PROGRESS_STEPS]
    if step not in keys:
        raise ToolkitError("step must be one of: " + ", ".join(keys))
    if status not in ("working", "waiting", "done"):
        raise ToolkitError("status must be working, waiting or done")
    skipped = list(dict.fromkeys(skipped or []))
    if set(skipped) - set(keys) or step in skipped:
        raise ToolkitError("--skip takes step keys other than the current step")
    if not 0 <= step_percent <= 100:
        raise ToolkitError("--step-percent must be 0..100")
    idx = keys.index(step)
    name = PROGRESS_STEPS[idx][1]
    if status == "done":
        percent = 100
    else:
        before = sum(w for k, _, w in PROGRESS_STEPS[:idx])
        percent = min(99, int(before + PROGRESS_STEPS[idx][2] * step_percent / 100))
    shots = []
    for item in frames or []:
        key, _, url = item.partition("=")
        if key not in keys or not url.startswith("/_blob/"):
            raise ToolkitError("--frame must be STEP=/_blob/<asset id>")
        shots.append({"step": key, "url": url})
    doc: dict[str, Any] = {"status": status, "percent": percent, "step": step, "step_percent": round(step_percent),
                           "now": now.strip()[:120], "skipped": skipped, "frames": shots,
                           "updatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    if version is not None:
        doc["version"] = version
    if eta_min is not None and status == "working":
        doc["eta_min"] = max(1, round(eta_min))
    if status == "done":
        line = f"Версія {version} готова на сторінці «Перегляд ролика»." if version else "Версія готова на сторінці «Перегляд ролика»."
    elif status == "waiting":
        line = f"Монтаж {percent} % · " + (doc["now"] or "чекаю на твоє погодження")
    else:
        line = f"Монтаж {percent} % · {name.lower()}" + (f" · ~{doc['eta_min']} хв" if "eta_min" in doc else "")
    return {"doc": doc, "chat": line}


def command_progress(args: argparse.Namespace) -> None:
    out = progress_doc(args.step, args.step_percent, args.status, args.now or "", args.eta_min, args.version, args.skip, args.frame)
    if args.output:
        Path(args.output).expanduser().resolve().write_text(json.dumps(out["doc"], ensure_ascii=False), encoding="utf-8")
    print(json.dumps(out["doc"], ensure_ascii=False))
    print(out["chat"])


def _silences(source: Path, noise_db: float, min_silence: float) -> list[tuple[float, float]]:
    vt.require_tool("ffmpeg")
    result = vt.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(source), "-map", "0:a:0",
                     "-af", f"silencedetect=noise={noise_db}dB:d={min_silence}", "-f", "null", "-"], capture=True)
    return vt.parse_silencedetect(result.stderr or "")


def _pause_protect(args: argparse.Namespace) -> list[tuple[float, float]]:
    for name in ("subtitles", "transcript"):
        path = getattr(args, name, None)
        if path:
            data = vt.load_json(Path(path).expanduser().resolve())
            if vt.speech_segments(data):
                return vt.speech_segments(data)
    raise ToolkitError("Pauses need --subtitles (approved) or --transcript: without them a cut could land inside a phrase")


def command_pause_data(args: argparse.Namespace) -> None:
    """Pauses of the current version for the page's «Паузи» block (write the output as state/pauses_list)."""
    source = Path(args.input).expanduser().resolve()
    info = vt.probe_video(source)
    if not info["has_audio"]:
        raise ToolkitError("The video has no audio: pauses are found by listening to the sound")
    plan = vt.load_json(Path(args.plan).expanduser().resolve())
    duration = float(info["duration_seconds"])
    noise_db, noise_note = vt.resolve_noise_db(args.noise_db, source)
    print(f"Silence threshold: {noise_note}")
    data = pauses.build(duration, plan.get("cuts", []), _silences(source, noise_db, 0.2),
                        _pause_protect(args), padding=args.padding)
    Path(args.output).expanduser().resolve().write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    n_pause = sum(1 for r in data["removed"] if r["kind"] == "pause")
    print(f"Pauses: {n_pause} cut out ({len(data['removed']) - n_pause} other cuts), {len(data['kept'])} still in the video "
          f"-> write the file to the page as state/pauses_list")


def command_pause_apply(args: argparse.Namespace) -> None:
    """Apply the person's choice from the page (state/pauses) to the edit plan. Writes a new plan; renders nothing."""
    source = Path(args.input).expanduser().resolve()
    duration = float(vt.probe_video(source)["duration_seconds"])
    plan = vt.load_json(Path(args.plan).expanduser().resolve())
    data = vt.load_json(Path(args.pause_data).expanduser().resolve())
    choice = vt.load_json(Path(args.choice).expanduser().resolve())
    try:
        new_plan, notes = pauses.apply(plan, data, choice, duration, _pause_protect(args))
    except pauses.PauseError as error:
        raise ToolkitError(str(error)) from error
    vt.write_json(Path(args.output).expanduser().resolve(), new_plan)
    print(f"New edit plan: {args.output}")
    for note in notes:
        print("- " + note)


def command_suggest_effects(args: argparse.Namespace) -> None:
    """First-pass effect proposals from the transcript, on the final timeline. Proposals only."""
    transcript = vt.load_json(Path(args.transcript).expanduser().resolve())
    plan = vt.load_json(Path(args.plan).expanduser().resolve()) if args.plan else {}
    cuts = plan.get("cuts", [])
    duration = float(transcript.get("duration_seconds") or max(
        (float(s["end"]) for s in transcript.get("segments", [])), default=0.0))
    output_duration = duration - sum(float(c["end"]) - float(c["start"]) for c in cuts)

    def to_out(t: float) -> float | None:
        if any(float(c["start"]) <= t < float(c["end"]) for c in cuts):
            return None  # the word was cut out
        return vt.map_time_to_output(t, cuts)

    found = effects.suggest(transcript, to_out, output_duration, limit=args.limit)
    out = Path(args.output).expanduser().resolve()
    out.write_text(json.dumps({"proposals": found}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for item in found:
        print(f"PROPOSAL {item['start']:.2f}-{item['end']:.2f}s {item['type']}: {item['reason']}")
    print(f"Proposals: {len(found)} (review them; the person decides) -> {out}")


def command_effect_previews(args: argparse.Namespace) -> None:
    """«Примірка ефектів»: one short sample per page effect on a moment of the person's own video.

    Review aid only (never a delivery): the same render lock as `render`; subtitles are checked but not burned in."""
    source = Path(args.input).expanduser().resolve()
    info = vt.probe_video(source)
    plan = vt.load_json(Path(args.plan).expanduser().resolve())
    timeline = vt.make_timeline(float(info["duration_seconds"]), plan.get("cuts", []), [])
    try:
        final_start, source_start = effects.preview_window(timeline, float(args.at))
    except ValueError as exc:
        raise ToolkitError(str(exc)) from exc
    page_types = [e["id"] for e in effects.load_catalog() if e["where"] == "page"]
    kinds = args.types.split(",") if args.types else page_types
    unknown = [k for k in kinds if k not in effects.SUPPORTED and k not in transitions.TRANSITIONS]
    if unknown:
        raise ToolkitError("Unknown or not page-renderable effects: " + ", ".join(unknown))
    if set(kinds) & set(transitions.SPLIT):
        raise ToolkitError("j-cut and l-cut are heard, not only seen: the samples have no sound. Show them in a version of the reel")
    out_dir = Path(args.out_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    made, skipped, skipped_matte = [], [], []
    cut = transitions.preview_cut(timeline, float(args.at))
    for kind in kinds:
        sample_at = final_start
        if kind in transitions.TRANSITIONS:
            if cut is None:
                skipped.append(kind)
                continue
            sample_plan = transitions.preview_plan(plan, kind, cut, float(info["duration_seconds"]))
            sample_at = cut["at"]
        else:
            sample_plan = effects.preview_plan(plan, kind, source_start, float(info["duration_seconds"]))
            if kind == "split":
                try:
                    person_matte_file(source, args.workspace)
                except ToolkitError:
                    skipped_matte.append(kind)
                    continue
                card = out_dir / "split-sample.png"
                vt.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                        "color=c=0x8A8F98:s=470x700:d=1", "-vf",
                        "drawbox=x=40:y=40:w=390:h=620:color=0xB9BEC6:t=6", "-frames:v", "1", "-update", "1", str(card)])
                sample_plan["effects"][0]["path"] = str(card)
            elif kind in effects.IMAGED:  # grey placeholder pictures; the real ones come from the person
                (pw, ph), count = effects.PLACEHOLDER_SIZE[kind]
                pics = []
                for n in range(count):
                    pic = out_dir / f"{kind}-sample-{n + 1}.png"
                    shade = ("8A8F98", "A3A8B0", "6F747C")[n % 3]
                    vt.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                            f"color=c=0x{shade}:s={pw}x{ph}:d=1", "-vf",
                            f"drawbox=x=24:y=24:w={pw - 48}:h={ph // 6}:color=0xDADDE2:t=fill,"
                            f"drawbox=x=24:y={ph // 3}:w={pw - 48}:h={ph // 2}:color=0xC5C9CF:t=8",
                            "-frames:v", "1", "-update", "1", str(pic)])
                    pics.append(str(pic))
                if kind == "square-product":
                    sample_plan["effects"][0]["path"] = pics[0]
                else:
                    sample_plan["effects"][0]["paths"] = pics
        plan_path = out_dir / f"{kind}.plan.json"
        plan_path.write_text(json.dumps(sample_plan, ensure_ascii=False, indent=2), encoding="utf-8")
        full = out_dir / f"{kind}.full.mp4"
        command_render(argparse.Namespace(
            input=str(source), plan=str(plan_path), approval=args.approval, subtitles=args.subtitles, config=args.config,
            output=str(full), transcript=None, loudnorm=False, safe_zone_report=None, cover_approval=None,
            clean_preview=bool(args.subtitles), workspace=args.workspace))
        small = out_dir / f"{kind}.mp4"
        vt.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(full), "-vf", "scale=540:960",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "28", "-pix_fmt", "yuv420p", "-an",
                "-movflags", "+faststart", str(small)])
        full.unlink()
        made.append({"type": kind, "file": str(small), "at": sample_at, **effects.SAMPLES.get(kind, {})})
    (out_dir / "previews.json").write_text(json.dumps({"at": final_start, "previews": made, "skipped_no_cut": skipped,
                                                      "skipped_no_matte": skipped_matte},
                                                      ensure_ascii=False, indent=2), encoding="utf-8")
    if skipped_matte:
        print("«Спліт» skipped: no person matte for this source yet (motion_effects.py matte + QA sheet)")
    if skipped:
        print(f"Transitions skipped (no cut with 1.5 s on both sides): {', '.join(skipped)}")
    print(f"Effect previews: {len(made)} samples at {final_start:.2f}s of the current cut -> {out_dir} "
          "(review aid only, sample text is a placeholder)")


def command_face_track(args: argparse.Namespace) -> None:
    """Frame-by-frame face track of the take (face_track.py) + a contact sheet to check by eye."""
    source = Path(args.input).expanduser().resolve()
    out = Path(args.output).expanduser().resolve()
    try:
        doc = facetrack.track(source, args.fps, lambda p: print(f"face-track: {p * 100:.0f} %", flush=True))
    except facetrack.TrackError as exc:
        raise ToolkitError(f"Face track: {exc}") from exc
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    if doc["status"] != "ok":
        print(f"No face found in {doc['frame_count']} frames: render without --face-track (zooms about the centre)")
        return
    print(f"Wrote {out}: face in {doc['frames_with_face']}/{doc['frame_count']} frames "
          f"({doc['coverage'] * 100:.0f} %, {doc['fps']:g} fps)"
          + ("; the take is wider than 9:16 — render reframes it around the face" if doc["reframe"] else ""))
    if doc["coverage"] < 0.6:
        print("WARNING: the face is missing in many frames (turned away, covered, out of frame) — check the sheet")
    if args.sheet:
        sheet = facetrack.qa_sheet(source, doc, Path(args.sheet).expanduser().resolve())
        print(f"Sheet: {sheet['sheet']} ({sheet['tiles']} moments; green = face found, orange = filled in) — look at it by eye")


def command_music_scan(args: argparse.Namespace) -> None:
    try:
        doc = music.scan(Path(args.folder).expanduser().resolve())
    except music.MusicError as exc:
        raise ToolkitError(str(exc)) from exc
    for t in doc["tracks"]:
        ok, why = music.licence_ok(t)
        print(f"{t['file']}: {t['duration']:.0f}s, {t['bpm'] or '—'} BPM, {t['energy']}, moods {t['moods'] or '—'}, "
              + (f"licence {why}" if ok else f"NOT USED: {why}"))
    print(f"Wrote {Path(args.folder) / music.CATALOG}: fill in licence/credit/moods for new tracks")


def command_music_pick(args: argparse.Namespace) -> None:
    """Profile of the reel (mood, pace, tempo) -> Instagram search words and the best tracks from the folder."""
    transcript = vt.load_json(Path(args.transcript).expanduser().resolve()) if args.transcript else None
    subtitles = None
    if args.subtitles:
        raw = vt.load_json(Path(args.subtitles).expanduser().resolve())
        subtitles = raw.get("segments", raw) if isinstance(raw, dict) else raw
    duration, cuts_count = args.duration, 0
    if args.plan:
        plan = vt.load_json(Path(args.plan).expanduser().resolve())
        cuts_count = len(plan.get("cuts", []))
        if args.input and not duration:
            total = float(vt.probe_video(Path(args.input).expanduser().resolve())["duration_seconds"])
            duration = sum(b - a for a, b in vt.remove_intervals(total, plan.get("cuts", [])))
    if not duration and args.input:
        duration = float(vt.probe_video(Path(args.input).expanduser().resolve())["duration_seconds"])
    if not duration:
        raise ToolkitError("Give --input (and --plan) or --duration")
    try:
        prof = music.reel_profile(float(duration), music.words_of(transcript, subtitles), cuts_count, args.mood)
        result = music.pick(Path(args.folder).expanduser().resolve() if args.folder else None, prof)
    except music.MusicError as exc:
        raise ToolkitError(str(exc)) from exc
    if args.output:
        Path(args.output).expanduser().write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Reel: {prof['duration']:.1f}s, {prof['words_per_second']} words/s, mood «{prof['mood_name']}» ({prof['why']}), "
          f"tempo {prof['target_bpm'][0]}–{prof['target_bpm'][1]} BPM")
    print("Instagram library (best for Instagram, nothing burned in): search " + ", ".join(f"«{q}»" for q in prof["instagram_queries"]))
    for n, t in enumerate(result["tracks"], 1):
        print(f"{n}. {t['title']} — score {t['score']}: {'; '.join(t['why'])}. Licence {t['licence']}"
              + (f", credit: {t['credit']}" if t["credit"] else ""))
    for s_ in result["skipped"]:
        print(f"Not used: {s_['file']} — {s_['why']}")
    if args.folder and not result["tracks"]:
        print("No track in the folder can be used: add licences in music.json or take the Instagram library")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="REEL AI STUDIO V2: inserts, look layer and review-page renders")
    sub = parser.add_subparsers(dest="command", required=True)
    f = sub.add_parser("fetch", help="Download an image/GIF/video from the user's link")
    f.add_argument("--url", required=True)
    f.add_argument("--out-dir", required=True)
    f.add_argument("--name", required=True)
    f.set_defaults(func=command_fetch)
    m = sub.add_parser("meme", help="Add top/bottom caption text to an image")
    m.add_argument("--image", required=True)
    m.add_argument("--output", required=True)
    m.add_argument("--top")
    m.add_argument("--bottom")
    m.add_argument("--font", default="/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")
    m.set_defaults(func=command_meme)
    r = sub.add_parser("render", help="Render with inserts; same approval lock as V1")
    r.add_argument("--input", required=True)
    r.add_argument("--plan", required=True)
    r.add_argument("--approval", required=True)
    r.add_argument("--subtitles")
    r.add_argument("--config")
    r.add_argument("--output", required=True)
    r.add_argument("--transcript", help="Word-timed transcript for karaoke/pop/box subtitle styles")
    r.add_argument("--loudnorm", action="store_true", help="Two-pass loudness normalisation to -14 LUFS")
    r.add_argument("--safe-zone-report", help="Write the Instagram safe-zone check as JSON")
    r.add_argument("--cover-approval", help="cover-approval.json from V1 cover-approve; needed when the plan has a cover")
    r.add_argument("--workspace", help="Job workspace with the person matte cache (default VIDEO-EDITING-TOOLKIT/job)")
    r.add_argument("--subtitle-fit-report", help="Write the measured subtitle fit (moves, sizes, face check) as JSON")
    r.add_argument("--subtitle-sheet", help="PNG: one frame of the rendered reel per subtitle with zones, subtitle and face boxes")
    r.add_argument("--review-sheet", help="PNG: one frame of the rendered reel at the start, every join, transition, insert, "
                   "effect, title and the end, for a check by eye before sending")
    r.add_argument("--allow-subtitle-issues", action="store_true",
                   help="Render although a subtitle still leaves the frame, a zone or the face; only after the person accepted it")
    r.add_argument("--face-track", help="face-track.json from `face-track`: zooms stay on the face, a horizontal take is "
                   "reframed to 9:16 around the speaker, subtitles and effects avoid the face of every frame")
    r.add_argument("--clean-preview", action="store_true",
                   help="Review-page copy: check the subtitle lock as usual but do not burn the subtitles in")
    r.set_defaults(func=command_render)
    ft = sub.add_parser("face-track", help="Track the speaker's face on every frame (YuNet) -> face-track.json for render")
    ft.add_argument("--input", required=True)
    ft.add_argument("--output", required=True, help="face-track.json")
    ft.add_argument("--fps", type=float, help="frames per second to analyse (default: every frame of the take)")
    ft.add_argument("--sheet", help="PNG contact sheet of the reframed picture with the tracked face, to check by eye")
    ft.set_defaults(func=command_face_track)
    ms = sub.add_parser("music-scan", help="Measure the person's music folder (tempo, loudness) into music.json")
    ms.add_argument("--folder", required=True)
    ms.set_defaults(func=command_music_scan)
    mp = sub.add_parser("music-pick", help="Choose music for a reel automatically (only when the person asked for music)")
    mp.add_argument("--input", help="the take (for its length)")
    mp.add_argument("--plan", help="edit plan (cuts -> length after cuts, cut rate)")
    mp.add_argument("--duration", type=float, help="reel length in seconds, instead of --input")
    mp.add_argument("--transcript")
    mp.add_argument("--subtitles")
    mp.add_argument("--folder", help="the person's music folder with music.json (for a burned-in track)")
    mp.add_argument("--mood", choices=sorted(music.MOODS), help="the mood the person asked for")
    mp.add_argument("--output", help="write the choice as JSON (each track has a ready plan.music block)")
    mp.set_defaults(func=command_music_pick)
    cs = sub.add_parser("cover-spec", help="Turn the page's state/cover into a V1 cover spec")
    cs.add_argument("--page", required=True, help="state/cover document saved as JSON")
    cs.add_argument("--source", required=True)
    cs.add_argument("--plan", help="edit plan (its cuts map the page's frame time to the source)")
    cs.add_argument("--photo", help="the downloaded page asset when the background is the person's photo")
    cs.add_argument("--out", default="VIDEO-EDITING-TOOLKIT/job/cover.json")
    cs.set_defaults(func=command_cover_spec)
    sp = sub.add_parser("style-preview", help="The four library subtitle styles on the approved subtitles, for the style picker page")
    sp.add_argument("--subtitles", required=True, help="approved subtitles (the lock is checked at render time)")
    sp.add_argument("--transcript", help="transcript with word times")
    sp.add_argument("--plan", help="edit plan when cuts already exist (times then follow the final timeline)")
    sp.add_argument("--text-case", default="as_approved", choices=sorted(look.TEXT_CASES))
    sp.add_argument("--scale", type=float, default=1.0)
    sp.add_argument("--output", required=True)
    sp.set_defaults(func=command_style_preview)
    pv = sub.add_parser("preview-data", help="Subtitle data for the review page's live preview")
    pv.add_argument("--subtitles", required=True)
    pv.add_argument("--plan")
    pv.add_argument("--transcript")
    pv.add_argument("--output", required=True)
    pv.set_defaults(func=command_preview_data)
    ep = sub.add_parser("effect-previews", help="Short samples of every page effect on the person's own video")
    ep.add_argument("--input", required=True)
    ep.add_argument("--plan", required=True, help="edit plan of the current version (its cuts and look)")
    ep.add_argument("--approval", required=True)
    ep.add_argument("--subtitles", help="approved subtitles (checked by the lock, not burned in)")
    ep.add_argument("--config")
    ep.add_argument("--at", type=float, default=0.0, help="moment on the final timeline, from the page")
    ep.add_argument("--types", help="comma-separated effect ids (default: all page effects)")
    ep.add_argument("--out-dir", required=True)
    ep.add_argument("--workspace", help="Job workspace with the person matte cache (for «Спліт»)")
    ep.set_defaults(func=command_effect_previews)
    sd = sub.add_parser("style-demo", help="The four ready subtitle styles in motion on one sheet, for the style question in chat")
    sd.add_argument("--accent", default="gold", help="Accent colour from the person's design system: #RRGGBB (or gold/red/white)")
    sd.add_argument("--output", required=True)
    sd.set_defaults(func=command_style_demo)
    ss = sub.add_parser("style-samples", help="Short samples of the subtitle styles on the person's video, for the style choice in chat")
    ss.add_argument("--input", required=True)
    ss.add_argument("--plan", required=True)
    ss.add_argument("--approval", required=True)
    ss.add_argument("--subtitles", required=True)
    ss.add_argument("--transcript")
    ss.add_argument("--accent", required=True, help="Accent colour from the person's design system: #RRGGBB (or gold/red/white)")
    ss.add_argument("--styles", help="Comma-separated styles; default: the four library styles")
    ss.add_argument("--at", type=float, default=0.0, help="Start of the sample on the reel timeline, seconds")
    ss.add_argument("--length", type=float, default=5.0)
    ss.add_argument("--workspace")
    ss.add_argument("--custom", help="JSON file with a custom look (e.g. from ref-look/ref-motion) for the style custom")
    ss.add_argument("--out-dir", required=True)
    ss.set_defaults(func=command_style_samples)
    rl = sub.add_parser("ref-look", help="Measure the subtitle look of a reference frame and find the font: a custom look")
    rl.add_argument("--input", required=True, help="reference video (gitignored job/refs/)")
    rl.add_argument("--at", type=float, required=True, help="a moment the subtitle is fully visible and still")
    rl.add_argument("--box", required=True, help="x,y,w,h fractions of the frame around the subtitle block (small margin)")
    rl.add_argument("--empty-at", type=float, help="a moment with no subtitle in that box (better plate and shadow)")
    rl.add_argument("--text", help="the first line exactly as written in the reference: only to compare font shapes")
    rl.add_argument("--fonts", default="all", help="library | all | comma-separated Google Fonts families")
    rl.add_argument("--font-file", action="append", default=[], help="the person's own font file (licensed); repeatable")
    rl.add_argument("--out-dir", required=True)
    rl.set_defaults(func=command_ref_look)
    rm = sub.add_parser("ref-motion", help="Measure how the reference subtitle appears, moves and leaves: a keyframe curve")
    rm.add_argument("--input", required=True)
    rm.add_argument("--start", type=float, required=True, help="start of the stretch: a little before the text appears")
    rm.add_argument("--duration", type=float, required=True)
    rm.add_argument("--box", required=True, help="x,y,w,h fractions: the whole area the text moves in")
    rm.add_argument("--empty-at", type=float, help="moment with no text in the box (default: the start)")
    rm.add_argument("--steady-at", type=float, required=True, help="moment the text is fully in place (after the entrance)")
    rm.add_argument("--timing", choices=("speech", "fixed"), default="speech",
                    help="word unit: words appear when spoken (speech) or with the reference intervals (fixed)")
    rm.add_argument("--look", help="custom look JSON from ref-look: the curve is added to it")
    rm.add_argument("--out-dir", required=True)
    rm.set_defaults(func=command_ref_motion)
    rc = sub.add_parser("ref-compare", help="Same stretch of the reference and of the person's sample: curves and frames side by side")
    for side in ("ref", "sample"):
        rc.add_argument(f"--{side}", required=True)
        rc.add_argument(f"--{side}-start", type=float, required=True)
        rc.add_argument(f"--{side}-box", required=True)
        rc.add_argument(f"--{side}-empty-at", type=float)
        rc.add_argument(f"--{side}-steady-at", type=float, required=True)
    rc.add_argument("--duration", type=float, required=True)
    rc.add_argument("--frames", type=int, default=8)
    rc.add_argument("--out-dir", required=True)
    rc.set_defaults(func=command_ref_compare)
    re_ = sub.add_parser("ref-edit", help="Measure the editing of a reference: cuts and rhythm, transitions, zooms, "
                                         "cutaways and effects → edit.json, recipe.json, events.png")
    re_.add_argument("--input", required=True, help="reference video (gitignored job/refs/)")
    re_.add_argument("--start", type=float, default=0.0)
    re_.add_argument("--duration", type=float, help="seconds to analyse (default: to the end; at most 180)")
    re_.add_argument("--out-dir", required=True)
    re_.set_defaults(func=command_ref_edit)
    rp = sub.add_parser("ref-edit-plan", help="Put a reference recipe (from ref-edit) on the person's video: "
                                             "a proposed edit plan with transitions, zooms, interruptions, grade and insert slots")
    rp.add_argument("--recipe", required=True, help="recipe.json from ref-edit")
    rp.add_argument("--input", required=True, help="the person's source video")
    rp.add_argument("--plan", required=True, help="the person's current edit plan (its cuts are kept)")
    rp.add_argument("--transcript", help="transcript with word times: changes land on phrase ends")
    rp.add_argument("--no-grade", action="store_true", help="do not copy the reference colour")
    rp.add_argument("--output", required=True, help="proposed plan JSON (a proposal: show it, the person decides)")
    rp.set_defaults(func=command_ref_edit_plan)
    pd = sub.add_parser("page-data", help="Everything the review page needs for one version: clean copy, subtitles, styles, cuts")
    pd.add_argument("--input", required=True)
    pd.add_argument("--plan", required=True, help="edit plan of this version")
    pd.add_argument("--approval", required=True)
    pd.add_argument("--subtitles", required=True, help="approved subtitles (checked by the lock, not burned in)")
    pd.add_argument("--transcript")
    pd.add_argument("--config")
    pd.add_argument("--loudnorm", action="store_true", help="same as the version's render, so the clean copy sounds the same")
    pd.add_argument("--cover-approval")
    pd.add_argument("--workspace")
    pd.add_argument("--version", type=int, required=True)
    pd.add_argument("--out-dir", required=True)
    pd.set_defaults(func=command_page_data)
    cw = sub.add_parser("check-words", help="«Жодне слово не вирізано»: no spoken word lost or clipped by a cut (run before every render)")
    cw.add_argument("--plan", required=True)
    cw.add_argument("--transcript", required=True, help="word-timed transcript of the source")
    cw.add_argument("--input", help="source video: only the audible part of a word counts (recommended)")
    cw.add_argument("--noise-db", default="auto", help="Silence threshold in dB, or 'auto' (default)")
    cw.add_argument("--output", help="JSON result")
    cw.set_defaults(func=command_check_words)
    cp = sub.add_parser("cut-points",help="Cuts of the current version on the final timeline (for the page)")
    cp.add_argument("--input", required=True)
    cp.add_argument("--plan", required=True)
    cp.add_argument("--transcript", help="word-timed transcript: the page then shows the words each cut removed")
    cp.add_argument("--output", required=True)
    cp.set_defaults(func=command_cut_points)
    pd = sub.add_parser("pause-data", help="Pauses of the current version for the page's «Паузи» block")
    pd.add_argument("--input", required=True, help="source video")
    pd.add_argument("--plan", required=True, help="edit plan of the current version")
    pd.add_argument("--subtitles", help="approved subtitles: pauses inside a phrase are never offered")
    pd.add_argument("--transcript", help="transcript, when there are no subtitles")
    pd.add_argument("--noise-db", default="auto", help="Silence threshold in dB, or 'auto' (default): measured from the room noise")
    pd.add_argument("--padding", type=float, default=pauses.PADDING)
    pd.add_argument("--output", required=True)
    pd.set_defaults(func=command_pause_data)
    pa = sub.add_parser("pause-apply", help="Apply the page's pause choice (state/pauses) to the edit plan")
    pa.add_argument("--input", required=True, help="source video")
    pa.add_argument("--plan", required=True, help="edit plan of the current version")
    pa.add_argument("--pause-data", required=True, help="the pause-data JSON the page showed (state/pauses_list)")
    pa.add_argument("--choice", required=True, help="state/pauses from the page: {pace, restore, remove}")
    pa.add_argument("--subtitles", help="approved subtitles: no cut may touch a phrase")
    pa.add_argument("--transcript")
    pa.add_argument("--output", required=True, help="new edit plan")
    pa.set_defaults(func=command_pause_apply)
    pg = sub.add_parser("progress", help="«Хід монтажу»: the page's state/progress doc and the one-line chat status")
    pg.add_argument("--step", required=True, choices=[k for k, _, _ in PROGRESS_STEPS])
    pg.add_argument("--step-percent", type=float, default=0, help="how far the current step is, 0..100")
    pg.add_argument("--status", default="working", choices=["working", "waiting", "done"])
    pg.add_argument("--now", help="a few words on what is happening now, in Ukrainian")
    pg.add_argument("--eta-min", type=float, help="minutes left, if known")
    pg.add_argument("--version", type=int)
    pg.add_argument("--skip", action="append", help="a step this reel does not need (repeatable)")
    pg.add_argument("--frame", action="append", help="STEP=/_blob/<id>: a still of a finished step (repeatable)")
    pg.add_argument("--output", help="write the doc here as JSON")
    pg.set_defaults(func=command_progress)
    se = sub.add_parser("suggest-effects", help="Propose up to N effects from the word-timed transcript")
    se.add_argument("--transcript", required=True)
    se.add_argument("--plan", help="edit plan (its cuts map the words to the final timeline)")
    se.add_argument("--limit", type=int, default=3)
    se.add_argument("--output", required=True)
    se.set_defaults(func=command_suggest_effects)
    return parser


# ---------------------------------------------------------------- copy the subtitle look and motion of a reference

def _box_arg(text: str) -> list[float]:
    try:
        vals = [float(v) for v in text.split(",")]
    except ValueError as exc:
        raise ToolkitError("box must be x,y,w,h fractions, e.g. 0.1,0.6,0.8,0.15") from exc
    if len(vals) != 4:
        raise ToolkitError("box must be x,y,w,h fractions, e.g. 0.1,0.6,0.8,0.15")
    return vals


def _outer_ring(src: Path, t: float, box: list[float]) -> Any:
    """Pixels of a thin band just outside the box (or as close as the frame allows)."""
    x, y, w, h = box
    pad = 0.02
    big = [max(0.0, x - pad), max(0.0, y - pad), min(1 - max(0.0, x - pad), w + 2 * pad), min(1 - max(0.0, y - pad), h + 2 * pad)]
    arr = reftext.frame_at(src, t, big)
    ring = arr.copy()
    hh, ww = arr.shape[:2]
    band = max(2, int(min(hh, ww) * 0.08))
    return reftext.np.concatenate([arr[:band].reshape(-1, 3), arr[-band:].reshape(-1, 3),
                                   arr[:, :band].reshape(-1, 3), arr[:, -band:].reshape(-1, 3)])


def command_ref_look(args: argparse.Namespace) -> None:
    """Look of the reference subtitle on the 1080x1920 canvas: colours, outline, shadow, plate, size, place and font.

    Writes look.json (a custom look for look.custom), report.json (all measurements and the font ranking),
    crop.png (the measured block) and fonts.png (the reference line above the best fonts drawn the same size)."""
    src = Path(args.input).expanduser().resolve()
    out = Path(args.out_dir).expanduser().resolve(); out.mkdir(parents=True, exist_ok=True)
    box = _box_arg(args.box)
    try:
        info = reftext.probe(src)
        img = reftext.frame_at(src, args.at, box)
        empty = reftext.frame_at(src, args.empty_at, box) if args.empty_at is not None else None
        outer_img, outer_empty = _outer_ring(src, args.at, box), None
        if args.empty_at is not None:
            outer_empty = _outer_ring(src, args.empty_at, box)
        moving = outer_empty is not None and float(abs(outer_img.astype("float32") - outer_empty.astype("float32")).mean()) > 10
        m = reftext.measure_look(img, empty, outer_img, moving)
        if moving:
            m.setdefault("notes", []).append("the picture behind the subtitle moves: plate and shadow measured without the empty frame")
    except reftext.RefError as exc:
        raise ToolkitError(str(exc)) from exc
    masks = m.pop("_masks")
    k = 1920 / info["height"]            # reference pixels -> reel canvas pixels (height-based, 9:16 reel)
    bx = reftext.box_px(box, info["width"], info["height"])
    custom: dict[str, Any] = {"color": m["text_color"], "align": m.get("align", "center"),
                              "plate": "line" if m["plate"] else "none"}
    if m["plate"]:
        custom["plate_color"] = m["plate_color"]
        custom["plate_opacity"] = max(0.2, m.get("plate_opacity_estimate", 1.0))
    else:
        custom["outline_px"] = round(min(30, m["outline_px"] * k), 1)
        if m.get("outline_color"):
            custom["outline_color"] = m["outline_color"]
        sx, sy = m["shadow_offset_px"]
        if sx or sy:
            custom["shadow_x"], custom["shadow_y"] = round(sx * k, 1), round(sy * k, 1)
            custom["shadow_color"] = m.get("shadow_color") or m.get("outline_color", "#000000")
            if m.get("shadow_alpha") is not None:
                custom["shadow_alpha"] = m["shadow_alpha"]
    blk = m.get("block_px")
    if blk:
        cx = (bx[0] + (blk["left"] + blk["right"]) / 2) / info["width"]
        cy = (bx[1] + (blk["top"] + blk["bottom"]) / 2) / info["height"]
        if custom["align"] == "left":
            cx = (bx[0] + blk["left"]) / info["width"]
        custom["center"] = [round(min(0.99, max(0.01, cx)), 4), round(min(0.99, max(0.01, cy)), 4)]
    report: dict[str, Any] = {"measured": m, "scale_to_reel": round(k, 3), "fonts": []}
    reftext.Image.fromarray(img).save(out / "crop.png")
    if args.text:
        fill = masks["fill"]
        if blk and m["lines"] > 1:     # first line only
            rows = fill.any(1).nonzero()[0]
            first_end = next((int(r) for r, nxt in zip(rows, rows[1:]) if nxt - r > 2), int(rows[-1]))
            fill = fill[: first_end + 1]
        families = None if args.fonts in ("all", "library") else [f.strip() for f in args.fonts.split(",")]
        cands = reftext.candidates(google=args.fonts != "library", families=families,
                                   own=[Path(f).expanduser().resolve() for f in args.font_file])
        if m.get("outline_px"):
            # the soft edge pixels of the letters blend into the outline colour: give them back to the letters
            fill = reftext._shift_any(fill) & masks["text"] if hasattr(masks["text"], "shape") else fill
        ranked = reftext.match_font(fill, args.text, cands)
        report["fonts"] = [{k2: v for k2, v in r.items()} for r in ranked]
        if ranked:
            best = ranked[0]
            weight = best["weight"] or 400
            if best["source"] == "google" or best["source"] == "own":
                subprocess.run(["fc-cache", "-f", str(Path(best["file"]).parent)], capture_output=True, check=False)
            custom["family"] = best.get("name") or best["family"]
            custom["weight"] = int(weight)
            try:
                tmp = Path(tempfile.mkdtemp(prefix="cal-"))
                custom["size_px"] = reftext.calibrate_size(custom["family"], args.text,
                                                           m["line_height_px"] * k, tmp)
                if m.get("outline_px") and custom["plate"] == "none":
                    ol = reftext.calibrate_outline(custom["family"], int(custom["size_px"]), args.text, m["text_color"],
                                                   m.get("outline_color", "#000000"), m["outline_px"], tmp)
                    custom["outline_px"] = round(min(30, ol * k), 1)
                    report["outline_calibrated_px"] = ol
                shutil.rmtree(tmp, ignore_errors=True)
            except reftext.RefError as exc:
                report["notes"] = [f"size or outline not calibrated: {exc}"]
            # sheet: the reference line, then the best fonts at the same height
            line = reftext._crop(fill)
            rows_img = [reftext.Image.fromarray((~line).astype("uint8") * 255).convert("RGB")]
            for r in ranked[:3]:
                g = reftext._glyph_mask(args.text, r)
                rows_img.append(reftext.Image.fromarray((~g).astype("uint8") * 255).convert("RGB"))
            hh = 90
            rows_img = [im.resize((max(1, round(im.width * hh / im.height)), hh)) for im in rows_img]
            sheet = reftext.Image.new("RGB", (max(im.width for im in rows_img) + 20, (hh + 12) * len(rows_img) + 10), "white")
            for i, im in enumerate(rows_img):
                sheet.paste(im, (10, 10 + i * (hh + 12)))
            sheet.save(out / "fonts.png")
    else:
        report["notes"] = report.get("notes", []) + ["no --text: font not matched; give the first line to match the font"]
    try:
        custom = look.custom_style(custom)
    except ValueError as exc:
        raise ToolkitError(f"measured look is out of range: {exc}") from exc
    (out / "look.json").write_text(json.dumps(custom, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    best = report["fonts"][0] if report["fonts"] else None
    print(f"Look: text {custom['color']}, " + (f"plate {custom.get('plate_color')}" if custom["plate"] == "line"
          else f"outline {custom.get('outline_px', 0)} px {custom.get('outline_color', '')}")
          + (f", shadow {custom.get('shadow_x')},{custom.get('shadow_y')}" if custom.get("shadow_x") is not None else "")
          + f", {m['lines']} line(s), align {custom['align']}"
          + (f", font {custom.get('family')} (score {best['score']}), size {custom.get('size_px')}" if best else ""))
    print(f"Wrote {out / 'look.json'}, report.json, crop.png" + (", fonts.png" if best else "") + " — check crop.png and fonts.png by eye")


def _track_stretch(src: Path, start: float, duration: float, box: list[float], empty_at: float | None,
                   steady_at: float) -> tuple[dict[str, Any], Any, int]:
    stack, fps, _ = reftext.frames(src, start, duration, box)
    empty = reftext.frame_at(src, empty_at, box) if empty_at is not None else stack[0]
    steady_i = max(0, min(len(stack) - 1, round((steady_at - start) * fps)))
    lk = reftext.measure_look(stack[steady_i], empty)
    fill = [int(lk["text_color"][i:i + 2], 16) for i in (1, 3, 5)]
    tr = reftext.track(stack, empty, steady_i, fps, fill)
    mask = tr.pop("_steady_mask")
    spans = reftext.word_spans(mask, tr["text_height_px"])
    if len(spans) > 1 and lk.get("lines", 1) == 1:
        tr = reftext.track(stack, empty, steady_i, fps, fill, spans)
        tr.pop("_steady_mask", None)
    tr["lines"] = lk.get("lines", 1)
    return tr, stack, steady_i


def command_ref_motion(args: argparse.Namespace) -> None:
    """Keyframe curve of the reference subtitle: whole text and every word, enter and exit.

    Writes motion.json ({"curve": ...} for look.custom.motion), track.json (every frame) and, with --look,
    look-with-motion.json (the custom look with this motion, ready for style-samples --custom)."""
    src = Path(args.input).expanduser().resolve()
    out = Path(args.out_dir).expanduser().resolve(); out.mkdir(parents=True, exist_ok=True)
    try:
        info = reftext.probe(src)
        tr, _, steady_i = _track_stretch(src, args.start, args.duration, _box_arg(args.box), args.empty_at, args.steady_at)
    except reftext.RefError as exc:
        raise ToolkitError(str(exc)) from exc
    summ = reftext.summarize(tr, steady_i)
    k = 1920 / info["height"]
    curve: dict[str, Any] = {"unit": summ["unit"], "timing": args.timing, "enter": summ["enter"], "exit": summ["exit"],
                             "text_height": round(min(600, max(8, summ["text_height_px"] * k)), 1)}
    if summ["unit"] == "word":
        curve["word_enter"] = summ["word_enter"]
        curve["stagger_ms"] = summ["stagger"]["appear_ms"] if summ["stagger"] else None
    try:
        motion = look.motion.motion_style({"curve": curve, "note": f"{src.name} {args.start:.2f}–{args.start + args.duration:.2f} s"})
    except ValueError as exc:
        raise ToolkitError(f"measured motion is out of range: {exc}") from exc
    (out / "motion.json").write_text(json.dumps(motion, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "track.json").write_text(json.dumps(tr, ensure_ascii=False), encoding="utf-8")
    if args.look:
        lk = vt.load_json(Path(args.look).expanduser().resolve())
        lk["motion"] = motion
        (out / "look-with-motion.json").write_text(json.dumps(look.custom_style(lk), ensure_ascii=False, indent=2), encoding="utf-8")
    print(look.motion.describe(motion))
    print(f"Wrote {out / 'motion.json'}" + (", look-with-motion.json" if args.look else "") + ", track.json")


def command_ref_compare(args: argparse.Namespace) -> None:
    """Reference vs the person's sample over the same stretch: curve difference numbers and a frame sheet.

    compare.json: mean differences of opacity, offset (text heights), scale and rotation for enter and exit;
    compare.png: row 1 the reference, row 2 the sample, the same moments from the start of each stretch."""
    out = Path(args.out_dir).expanduser().resolve(); out.mkdir(parents=True, exist_ok=True)
    res: dict[str, Any] = {}
    curves, raw = {}, {}
    try:
        for side in ("ref", "sample"):
            src = Path(getattr(args, side)).expanduser().resolve()
            tr, _, steady_i = _track_stretch(src, getattr(args, f"{side}_start"), args.duration,
                                            _box_arg(getattr(args, f"{side}_box")), getattr(args, f"{side}_empty_at"),
                                            getattr(args, f"{side}_steady_at"))
            curves[side] = reftext.summarize(tr, steady_i)
            raw[side] = tr
    except reftext.RefError as exc:
        raise ToolkitError(str(exc)) from exc
    res["frames"] = reftext.compare_tracks(raw["ref"]["group"], raw["sample"]["group"], raw["ref"]["fps"])
    res["enter_ms"] = [reftext.length_ms(curves["ref"]["enter"]), reftext.length_ms(curves["sample"]["enter"])]
    res["exit_ms"] = [reftext.length_ms(curves["ref"]["exit"]), reftext.length_ms(curves["sample"]["exit"])]
    res["unit"] = [curves["ref"]["unit"], curves["sample"]["unit"]]
    res["lines"] = [raw["ref"].get("lines", 1), raw["sample"].get("lines", 1)]
    if res["lines"][0] != res["lines"][1]:
        res["note"] = ("different number of lines: offsets and word timing are not comparable; "
                       "compare with a text that fits the same number of lines, or judge the sheet by eye")
    f = res["frames"]
    geo = [v for v in (f["dx"], f["dy"], f["s"]) if v is not None]
    res["verdict"] = ("close" if f["o"] <= 0.08 and (max(geo) if geo else 0) <= 0.08 and abs(f["time_shift_ms"]) <= 1000 / raw["ref"]["fps"] + 1
                      and res["unit"][0] == res["unit"][1] else "differs")
    (out / "compare.json").write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    rows = []
    for side in ("ref", "sample"):
        src = Path(getattr(args, side)).expanduser().resolve()
        info = reftext.probe(src)
        x, y, w, h = reftext.box_px(_box_arg(getattr(args, f"{side}_box")), info["width"], info["height"])
        png = out / f".{side}-row.png"
        vt.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{getattr(args, side + '_start'):.3f}",
                "-t", f"{args.duration:.3f}", "-i", str(src), "-vf",
                f"crop={w}:{h}:{x}:{y},fps={args.frames}/{args.duration:.3f},scale=300:-2,"
                f"pad=304:ih+4:2:2:white,tile={args.frames}x1", "-frames:v", "1", str(png)])
        rows.append(png)
    vt.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(rows[0]), "-i", str(rows[1]), "-filter_complex",
            "[1:v][0:v]scale2ref[b][a];[a][b]vstack", "-frames:v", "1", str(out / "compare.png")])
    for r in rows:
        r.unlink(missing_ok=True)
    print(f"Per frame (mean difference): opacity {f['o']}, offset {f['dx']}/{f['dy']} text heights, scale {f['s']}, "
          f"turn {f['r']}°; time shift {f['time_shift_ms']} ms; enter {res['enter_ms']} ms, exit {res['exit_ms']} ms; "
          f"unit {res['unit']} — {res['verdict']}")
    if res.get("note"):
        print(f"Note: {res['note']} (lines {res['lines']})")
    print(f"Wrote {out / 'compare.json'}, compare.png (row 1 reference, row 2 sample)")


def command_ref_edit(args: argparse.Namespace) -> None:
    """Editing of a reference, measured: edit.json (every shot, transition, zoom, cutaway, effect), recipe.json
    (the style in numbers, input of ref-edit-plan) and events.png (frames around every event, check by eye)."""
    src = Path(args.input).expanduser().resolve()
    out = Path(args.out_dir).expanduser().resolve(); out.mkdir(parents=True, exist_ok=True)
    try:
        frames, fps = refedit.read_frames(src, args.start, args.duration)
        an = refedit.analyse_frames(frames, fps, src, args.start)
        rc = refedit.recipe(an)
        sheet = refedit.event_sheet(frames, an, out / "events.png")
    except refedit.RefEditError as exc:
        raise ToolkitError(str(exc)) from exc
    (out / "edit.json").write_text(json.dumps(an, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    (out / "recipe.json").write_text(json.dumps(rc, ensure_ascii=False, indent=2, default=float), encoding="utf-8")
    for line in refedit.describe(rc):
        print(line)
    print(f"Wrote {out / 'edit.json'}, recipe.json" + (", events.png (check every row by eye)" if sheet else ""))


def _phrase_ends(transcript: dict[str, Any] | None) -> tuple[list[float], list[float]]:
    """Source times between words: (phrase ends — punctuation or a pause of 0.25 s, every other gap between words)."""
    if not transcript:
        return [], []
    words = effects._words(transcript)
    ends, gaps = [], []
    for w, nxt in zip(words, words[1:]):
        mid = (float(w["e"]) + float(nxt["t"])) / 2
        (ends if w["stop"] or nxt["t"] - w["e"] >= 0.25 else gaps).append(mid)
    if words:
        ends.append(float(words[-1]["e"]))
    return ends, gaps


def command_ref_edit_plan(args: argparse.Namespace) -> None:
    """The reference recipe on the person's own timeline. Writes a proposed plan; renders nothing.

    Each change is checked with the same rules as the render (transitions on cuts, 1 s apart; interruptions inside
    one take; durations); what does not fit is left out and listed."""
    source = Path(args.input).expanduser().resolve()
    info = vt.probe_video(source)
    duration = float(info["duration_seconds"])
    plan = vt.load_json(Path(args.plan).expanduser().resolve())
    rc = vt.load_json(Path(args.recipe).expanduser().resolve())
    transcript = vt.load_json(Path(args.transcript).expanduser().resolve()) if args.transcript else None
    cuts = plan.get("cuts", [])
    timeline = vt.make_timeline(duration, cuts, [])
    output_duration = sum(s["end"] - s["start"] for s in timeline)
    cut_points = [c["at"] for c in transitions.cut_points(timeline)]
    to_out = _clamped_out(cuts)
    ends, gaps = _phrase_ends(transcript)
    phrase_out = sorted({round(to_out(t, True), 3) for t in ends})
    gaps_out = sorted({round(to_out(t, True), 3) for t in gaps})
    if not transcript:   # without word times any moment will do; say so
        gaps_out = [round(x * 0.25, 3) for x in range(int(output_duration / 0.25) + 1)]

    def to_source(t: float) -> float:
        offset = 0.0
        for seg in timeline:
            length = seg["end"] - seg["start"]
            if t <= offset + length + 1e-9:
                return seg["start"] + (t - offset)
            offset += length
        return timeline[-1]["end"]

    try:
        own = None if args.no_grade else refedit.sample_stats(source)
        prop = refedit.plan_from_recipe(rc, output_duration=output_duration, cut_points=cut_points, phrase_ends=phrase_out,
                                        to_source=to_source, own_look=own, word_gaps=gaps_out,
                                        interrupts_allowed=lambda a, b: effects.source_piece(timeline, a, b) is not None)
    except refedit.RefEditError as exc:
        raise ToolkitError(str(exc)) from exc
    skipped = list(prop["skipped"])
    if not transcript:
        skipped.append("no transcript: the changes are not tied to phrase ends; give --transcript for a calmer result")
    kept_tr = []
    for tr in prop["transitions"]:
        try:
            transitions.validate(kept_tr + [tr], timeline, duration, output_duration, ToolkitError)
            kept_tr.append(tr)
        except ToolkitError as exc:
            skipped.append(f"transition {tr['type']} at {tr['at']:.2f}s left out: {exc}")
    base_fx = list(plan.get("effects", []))
    kept_fx: list[dict[str, Any]] = []
    for fx in prop["effects"]:
        try:
            effects.validate_effects(base_fx + kept_fx + [fx], output_duration, [], motion(), timeline)
            kept_fx.append(fx)
        except ToolkitError as exc:
            skipped.append(f"{fx['type']} at {fx['start']:.2f}s left out: {exc}")
    new_plan = json.loads(json.dumps(plan))
    if plan.get("transitions"):
        skipped.append(f"the plan already had {len(plan['transitions'])} transitions: replaced by the reference rhythm")
    if plan.get("zoom_events"):
        skipped.append(f"the plan already had {len(plan['zoom_events'])} zoom events: replaced by the reference zooms")
    new_plan["transitions"] = kept_tr
    new_plan["zoom_events"] = prop["zoom_events"]
    new_plan["effects"] = base_fx + kept_fx
    new_plan["look"] = {**(plan.get("look") or {}), **prop["look"]}
    new_plan["ref_edit"] = {"recipe": rc.get("from", {}).get("name"), "insert_slots": prop["insert_slots"],
                            "every_s": prop["every_s"], "left_out": skipped}
    out = Path(args.output).expanduser().resolve()
    vt.write_json(out, new_plan)
    print(f"Rhythm: a change about every {prop['every_s']} s ({len(prop['moments'])} moments on the person's cuts and phrase ends)")
    print(f"Transitions: {len(kept_tr)} " + ", ".join(f"{t['type']}@{t['at']:.2f}" for t in kept_tr))
    print(f"Zoom events: {len(prop['zoom_events'])} ({'smooth' if prop['look'].get('smooth_zoom') else 'step'})")
    print(f"Interruptions: {len(kept_fx)} " + ", ".join(f"{e['type']}@{e['start']:.2f}" for e in kept_fx))
    print(f"Insert slots (the person's own photo/video): {len(prop['insert_slots'])} "
          + ", ".join(f"{s['start']:.2f}-{s['end']:.2f} {s['mode']}" for s in prop["insert_slots"]))
    grade = {k: v for k, v in prop["look"].items() if k != "smooth_zoom"}
    print("Look: " + (", ".join(f"{k} {v}" for k, v in grade.items()) if grade else "no colour change"))
    for note in skipped:
        print("- " + note)
    print(f"Proposed plan: {out} (a proposal: show it and a preview; the person decides)")


def main() -> int:
    args = build_parser().parse_args()
    try:
        args.func(args)
    except ToolkitError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
