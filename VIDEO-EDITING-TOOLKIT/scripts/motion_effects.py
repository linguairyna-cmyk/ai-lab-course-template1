#!/usr/bin/env python3
"""Motion Effects V1: matte-free scene effects rendered with FFmpeg.

Specification: 08-VIDEO-STUDIO/MOTION-EFFECTS-ENGINE-INTEGRATION.md

V1 implements only three of the 17 scene templates (digital-zoom, zoom-through-cut, checklist)
as small FFmpeg approximations. It does NOT include the upstream headless-Chrome renderer,
subject mattes or the other 14 effects; asking for them fails with a clear error.

Every command that writes video (preview, preview-all, compare, apply) goes through the same
Hard Render Lock as video_toolkit.py render: an approved subtitle version (or an explicit
no-subtitles decision) bound to the source and subtitle SHA-256.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import video_toolkit as vt  # noqa: E402  (shared helpers, errors and the render lock)
from video_toolkit import ToolkitError  # noqa: E402

TOOLKIT_ROOT = vt.ROOT
REPO_ROOT = TOOLKIT_ROOT.parent
FONT = Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")

WIDTH, HEIGHT, FPS = 1080, 1920, 30
# Conservative platform UI reserves on a 1080x1920 canvas (see the specification).
SAFE_TOP, SAFE_BOTTOM, SAFE_RIGHT = 220, 380, 140
DEFAULT_LEAD = 0.08        # trigger ~2-3 frames before the spoken word
ENTRANCE = 0.25            # within the 0.2-0.35 s guidance
EXIT = 0.2
PREVIEW_PAD = 1.0          # plain footage before/after the effect in a preview

# (id, name, matte required, typical use) — the 17 upstream scene templates.
EFFECTS: list[tuple[str, str, bool, str]] = [
    ("orbit", "Orbit", True, "3D ring of screenshot cards around speaker"),
    ("couch-wall", "Couch Wall", True, "Proof collage behind speaker"),
    ("ui-world", "UI World", False, "App UI acts out a spoken workflow"),
    ("frame-break", "Frame Break", True, "Speaker breaks out of a social post frame"),
    ("digital-zoom", "Digital Zoom", False, "Word-triggered punch-ins and captions"),
    ("phone-mockup", "Phone Mockup", False, "Floating 3D phone and app flow"),
    ("checklist", "Checklist", False, "Step-by-step animated checklist"),
    ("headline-wall", "Headline Wall", True, "Headlines and comments behind speaker"),
    ("zoom-through-cut", "Zoom-through Cut", False, "Zoom blur through a genuine cut"),
    ("chart-grow", "Chart Grow", True, "Animated line chart from verified metrics"),
    ("pull-back-reveal", "Pull-back Reveal", False, "Shot pulls back into app/window"),
    ("green-screen", "Green Screen", True, "Replace room with genuine product UI"),
    ("paper-cut", "Paper Cut", True, "Scrapbook/person sticker and marker text"),
    ("doodle-boil", "Doodle Boil", True, "Chalk outline and animated doodles"),
    ("vertigo", "Vertigo / Dolly Zoom", True, "Stretch room around a fixed speaker"),
    ("cover-story", "Cover Story", True, "Editorial magazine-cover intro"),
    ("glass-type", "Glass Type", True, "Refractive 3D theme letters behind speaker"),
]
EFFECT_INFO = {e[0]: e for e in EFFECTS}
IMPLEMENTED = ("digital-zoom", "zoom-through-cut", "checklist")
REQUIRED_FILTERS = ("zoompan", "drawtext", "drawbox", "gblur", "ass", "concat", "scale", "crop")

MANUAL_QA = [
    "Front-layer graphics do not cover the face (V1 has no face detection; check every preview by eye).",
    "Text is legible and inside the safe zones in the real platform preview.",
    "The trigger lands on the intended word; adjust --lead or --start if not.",
    "No two heavy effects back to back; leave ~1.5 s of plain talking between them.",
]


# ---------------------------------------------------------------------------
# Effect registry
# ---------------------------------------------------------------------------

def effect_status(effect_id: str) -> str:
    return "implemented (V1, FFmpeg approximation)" if effect_id in IMPLEMENTED else "not implemented"


def require_implemented(effect_id: str) -> str:
    if effect_id not in EFFECT_INFO:
        raise ToolkitError(f"Unknown effect '{effect_id}'. Run 'motion_effects.py list' to see all 17 IDs.")
    if effect_id not in IMPLEMENTED:
        _, name, matte, _ = EFFECT_INFO[effect_id]
        reason = "needs a subject matte and the upstream headless-Chrome renderer" if matte else "needs the upstream headless-Chrome renderer"
        raise ToolkitError(
            f"Effect '{effect_id}' ({name}) is not implemented in Motion Effects V1 ({reason}). "
            f"Ефект не реалізовано у V1. Available now: {', '.join(IMPLEMENTED)}."
        )
    return effect_id


def parse_effect_list(value: str) -> list[str]:
    ids = [item.strip() for item in value.split(",") if item.strip()]
    if not ids:
        raise ToolkitError("--effects needs at least one effect ID")
    return [require_implemented(i) for i in ids]


# ---------------------------------------------------------------------------
# Phrase -> time from the toolkit transcript (word timestamps)
# ---------------------------------------------------------------------------

def transcript_words(transcript: dict[str, Any]) -> list[dict[str, Any]]:
    words = []
    for segment in transcript.get("segments", []):
        for word in segment.get("words") or []:
            norm = vt._norm_word(str(word.get("text", "")))
            if norm and word.get("start") is not None:
                words.append({"norm": norm, "start": float(word["start"]), "end": float(word.get("end", word["start"])),
                              "text": str(word.get("text", "")).strip()})
    return words


def find_phrase(transcript: dict[str, Any], phrase: str) -> list[tuple[float, float]]:
    target = [w for w in (vt._norm_word(t) for t in phrase.split()) if w]
    if not target:
        raise ToolkitError("--at phrase is empty after normalisation")
    words = transcript_words(transcript)
    if not words:
        raise ToolkitError("The transcript has no word timestamps. Run video_toolkit.py transcribe first.")
    matches = []
    for i in range(len(words) - len(target) + 1):
        if [w["norm"] for w in words[i:i + len(target)]] == target:
            matches.append((words[i]["start"], words[i + len(target) - 1]["end"]))
    return matches


def resolve_time(*, source: Path, at: str | None, start: float | None, transcript_path: str | None,
                 occurrence: int | None, lead: float) -> dict[str, Any]:
    """Return {'word_time', 'trigger', 'phrase', 'matches'} for --at or --start."""
    if (at is None) == (start is None):
        raise ToolkitError("Give exactly one of --at \"<phrase>\" or --start SECONDS")
    if not 0 <= lead <= 0.5:
        raise ToolkitError("--lead must be between 0 and 0.5 seconds")
    if start is not None:
        if start < 0:
            raise ToolkitError("--start must be >= 0")
        return {"word_time": float(start), "trigger": float(start), "phrase": None, "matches": None}
    if not transcript_path:
        raise ToolkitError("--at needs --transcript (the JSON from video_toolkit.py transcribe)")
    transcript = vt.load_json(Path(transcript_path).expanduser().resolve())
    expected = transcript.get("source_sha256")
    if expected and expected != vt.sha256(source):
        raise ToolkitError("The transcript was made for a different source video. Transcribe this video first.")
    matches = find_phrase(transcript, at)
    if not matches:
        raise ToolkitError(f"Phrase not found in the transcript word timestamps: {at!r}")
    index = (occurrence or 1) - 1
    if not 0 <= index < len(matches):
        raise ToolkitError(f"Phrase {at!r} occurs {len(matches)} time(s); --occurrence {occurrence} is out of range")
    if len(matches) > 1 and occurrence is None:
        print(f"NOTE: phrase occurs {len(matches)} times; using the first. Pass --occurrence N to choose.", file=sys.stderr)
    word_time = matches[index][0]
    return {"word_time": word_time, "trigger": max(0.0, word_time - lead), "phrase": at, "matches": len(matches)}


# ---------------------------------------------------------------------------
# Filter builders (deterministic: driven by frame number / stream time only)
# ---------------------------------------------------------------------------

def _ff_num(value: float) -> str:
    return f"{value:.4f}"


def zoompan(z_expr: str) -> str:
    return (f"zoompan=z='{z_expr}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
            f":d=1:s={WIDTH}x{HEIGHT}:fps={FPS}")


def digital_zoom_expr(t0: float, hold_end: float, zoom: float) -> str:
    """Ease-out punch-in from t0 over ENTRANCE, hold, smooth return over EXIT. T = on/FPS."""
    T = f"(on/{FPS})"
    p = f"clip(({T}-{_ff_num(t0)})/{ENTRANCE},0,1)"
    q = f"clip(({T}-{_ff_num(hold_end)})/{EXIT},0,1)"
    e_in = f"(1-pow(1-{p},3))"
    e_out = f"({q}*{q}*(3-2*{q}))"
    return f"1+{_ff_num(zoom - 1)}*({e_in}-{e_out})"


def zoom_through_expr(cut: float, half: float, peak: float) -> str:
    """Accelerating zoom into the cut, decelerating zoom out of it."""
    T = f"(on/{FPS})"
    before = f"pow(clip(({T}-{_ff_num(cut - half)})/{_ff_num(half)},0,1),2)"
    after = f"pow(1-clip(({T}-{_ff_num(cut)})/{_ff_num(half)},0,1),2)"
    return f"1+{_ff_num(peak - 1)}*if(lt({T},{_ff_num(cut)}),{before},{after})"


def text_file(temp: Path, name: str, text: str) -> str:
    path = temp / name
    path.write_text(text, encoding="utf-8")
    return vt.ffmpeg_escape_path(path)


def check_text(value: str, label: str, max_chars: int) -> str:
    value = value.strip()
    if not value:
        raise ToolkitError(f"{label} must not be empty")
    if len(value) > max_chars:
        raise ToolkitError(f"{label} is {len(value)} characters; V1 fits at most {max_chars} per line inside the safe zone")
    if "\n" in value:
        raise ToolkitError(f"{label} must be a single line")
    return value


def build_effect_filters(effect: str, *, t0: float, t_end: float, params: dict[str, Any], temp: Path) -> list[str]:
    """Return filters applied in sequence to a 1080x1920@30 stream whose time starts at 0."""
    font = vt.ffmpeg_escape_path(FONT)
    usable_w = WIDTH - SAFE_RIGHT
    if effect == "digital-zoom":
        hold_end = max(t0 + ENTRANCE, t_end - EXIT)
        filters = [zoompan(digital_zoom_expr(t0, hold_end, params["zoom"]))]
        if params.get("text"):
            fade = (f"clip((t-{_ff_num(t0)})/{ENTRANCE},0,1)*clip(({_ff_num(t_end)}-t)/{EXIT},0,1)")
            filters.append(
                f"drawtext=fontfile='{font}':textfile='{text_file(temp, 'zoom-caption.txt', params['text'])}':"
                f"fontsize=60:fontcolor=white:borderw=5:bordercolor=black@0.8:"
                f"x='max(40,({usable_w}-text_w)/2)':y={SAFE_TOP + 40}:alpha='{fade}':"
                f"enable='between(t,{_ff_num(t0)},{_ff_num(t_end)})'"
            )
        return filters
    if effect == "zoom-through-cut":
        cut, half = params["cut"], params["half"]
        return [
            zoompan(zoom_through_expr(cut, half, params["zoom"])),
            f"gblur=sigma=4:steps=2:enable='between(t,{_ff_num(cut - half * 0.7)},{_ff_num(cut + half * 0.7)})'",
            f"gblur=sigma=10:steps=2:enable='between(t,{_ff_num(cut - half * 0.3)},{_ff_num(cut + half * 0.3)})'",
        ]
    if effect == "checklist":
        items: list[str] = params["items"]
        step: float = params["step"]
        row_h, pad = 100, 30
        panel_x, panel_y = 60, SAFE_TOP + 40
        panel_w = usable_w - 2 * panel_x
        panel_h = pad * 2 + row_h * len(items) - (row_h - 64)
        window = f"between(t,{_ff_num(t0)},{_ff_num(t_end)})"
        out_fade = f"clip(({_ff_num(t_end)}-t)/{EXIT},0,1)"
        filters = [f"drawbox=x={panel_x}:y={panel_y}:w={panel_w}:h={panel_h}:color=black@0.55:t=fill:enable='{window}'"]
        for i, item in enumerate(items):
            appear = t0 + i * step
            checked = appear + min(0.3, step * 0.6)
            y = panel_y + pad + i * row_h
            show = f"between(t,{_ff_num(appear)},{_ff_num(t_end)})"
            ease = f"pow(1-clip((t-{_ff_num(appear)})/{ENTRANCE},0,1),3)"
            filters.append(f"drawbox=x={panel_x + 30}:y={y + 8}:w=48:h=48:color=white@0.95:t=4:enable='{show}'")
            filters.append(
                f"drawtext=fontfile='{font}':textfile='{text_file(temp, f'check-{i}.txt', chr(0x2713))}':"
                f"fontsize=52:fontcolor=0xFFC95C:x={panel_x + 34}:y={y + 4}:"
                f"alpha='clip((t-{_ff_num(checked)})/0.15,0,1)*{out_fade}':"
                f"enable='between(t,{_ff_num(checked)},{_ff_num(t_end)})'"
            )
            filters.append(
                f"drawtext=fontfile='{font}':textfile='{text_file(temp, f'item-{i}.txt', item)}':"
                f"fontsize=46:fontcolor=white:x='{panel_x + 110}+40*{ease}':y={y + 8}:"
                f"alpha='clip((t-{_ff_num(appear)})/{ENTRANCE},0,1)*{out_fade}':enable='{show}'"
            )
        return filters
    raise ToolkitError(f"No V1 renderer for effect '{effect}'")


# ---------------------------------------------------------------------------
# Scene planning and rendering
# ---------------------------------------------------------------------------

def plan_scene(effect: str, trigger: float, args: argparse.Namespace, video_duration: float) -> dict[str, Any]:
    """Effect window on the source timeline plus validated parameters."""
    duration = float(args.duration)
    params: dict[str, Any] = {}
    if effect == "digital-zoom":
        if not 1.03 <= args.zoom <= 1.35:
            raise ToolkitError("--zoom for digital-zoom must be between 1.03 and 1.35")
        if not ENTRANCE + EXIT + 0.3 <= duration <= 8:
            raise ToolkitError("--duration for digital-zoom must be between 0.75 and 8 seconds")
        params = {"zoom": float(args.zoom)}
        if args.text:
            params["text"] = check_text(args.text, "--text", 24)
        start, end = trigger, trigger + duration
    elif effect == "zoom-through-cut":
        half = 0.25
        params = {"zoom": 1.4, "half": half, "cut": trigger}
        start, end = trigger - half, trigger + half
        if start < 0:
            raise ToolkitError("zoom-through-cut needs at least 0.25 s of footage before the cut point")
    elif effect == "checklist":
        if not args.items:
            raise ToolkitError("checklist needs --items \"Step one|Step two|Step three\"")
        items = [check_text(i, "Checklist item", 24) for i in args.items.split("|") if i.strip()]
        if not 1 <= len(items) <= 5:
            raise ToolkitError("checklist supports 1-5 items in V1")
        if duration < len(items) * 0.35 + 0.8 or duration > 10:
            raise ToolkitError(f"--duration for {len(items)} checklist items must be between {len(items) * 0.35 + 0.8:.2f} and 10 seconds")
        step = min(0.8, (duration - 0.8) / len(items))
        params = {"items": items, "step": round(step, 3)}
        start, end = trigger, trigger + duration
    else:
        raise ToolkitError(f"No V1 renderer for effect '{effect}'")
    if end > video_duration + 1e-3:
        raise ToolkitError(f"The effect window {start:.2f}-{end:.2f} s goes past the end of the video ({video_duration:.2f} s)")
    return {"effect": effect, "start": round(start, 3), "end": round(end, 3), "params": params}


def shift_subtitles(data: dict[str, Any], offset: float, length: float) -> dict[str, Any]:
    """Move approved subtitles into a preview window that starts at `offset` (text unchanged)."""
    segments = []
    for segment in data.get("segments", []):
        start, end = float(segment["start"]) - offset, float(segment["end"]) - offset
        if end <= 0 or start >= length:
            continue
        item = dict(segment)
        item["start"], item["end"] = max(0.0, start), min(length, end)
        segments.append(item)
    return {**data, "segments": segments}


def ensure_private_output(output: Path, source: Path) -> None:
    if output == source:
        raise ToolkitError("Output path must not overwrite the source video")
    try:
        output.relative_to(REPO_ROOT)
    except ValueError:
        return  # outside the repository checkout
    try:
        ignored = subprocess.run(["git", "-C", str(REPO_ROOT), "check-ignore", "-q", str(output)],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
    except OSError:
        ignored = "job" in output.parts or "dist" in output.parts
    if not ignored:
        raise ToolkitError(f"Refusing to write video to a Git-tracked path: {output}. Use the ignored job/ or dist/ folder.")


def render_scene(*, source: Path, scene: dict[str, Any], window: tuple[float, float], subtitles: dict[str, Any] | None,
                 output: Path, quality: str, label: str | None = None) -> None:
    w0, w1 = window
    length = w1 - w0
    config = vt.load_json(vt.DEFAULT_CONFIG)
    with tempfile.TemporaryDirectory(prefix="motion-effects-") as temp_name:
        temp = Path(temp_name)
        local = dict(scene["params"])
        if "cut" in local:
            local["cut"] = local["cut"] - w0
        effect_filters = build_effect_filters(scene["effect"], t0=scene["start"] - w0, t_end=scene["end"] - w0,
                                              params=local, temp=temp)
        chain = [f"scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=increase", f"crop={WIDTH}:{HEIGHT}",
                 f"fps={FPS}", "setsar=1", "setpts=PTS-STARTPTS", *effect_filters]
        if subtitles is not None:
            ass_path = temp / "captions.ass"
            ass_path.write_text(vt.subtitle_ass(shift_subtitles(subtitles, w0, length), config, []), encoding="utf-8")
            chain.append(f"ass='{vt.ffmpeg_escape_path(ass_path)}'")
        if label:
            chain.append(f"drawtext=fontfile='{vt.ffmpeg_escape_path(FONT)}':textfile='{text_file(temp, 'label.txt', label)}':"
                         f"fontsize=40:fontcolor=white:box=1:boxcolor=black@0.6:boxborderw=12:x=40:y={SAFE_TOP + 10}")
        chain.append("format=yuv420p")
        preset, crf = ("veryfast", "23") if quality == "preview" else ("medium", "20")
        output.parent.mkdir(parents=True, exist_ok=True)
        vt.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                "-ss", f"{w0:.3f}", "-t", f"{length:.3f}", "-i", str(source),
                "-filter_complex", f"[0:v]{','.join(chain)}[v]",
                "-map", "[v]", "-map", "0:a:0",
                "-c:v", "libx264", "-preset", preset, "-crf", crf, "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-movflags", "+faststart", str(output)])


def write_manifest(output: Path, record: dict[str, Any]) -> Path:
    path = output.with_suffix(".json")
    vt.write_json(path, {"version": 1, "engine": "motion_effects.py V1 (FFmpeg, matte-free)", **record,
                         "manual_qa": MANUAL_QA})
    return path


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

def _prepare(args: argparse.Namespace) -> tuple[Path, dict[str, Any], dict[str, Any] | None, dict[str, Any]]:
    vt.require_tool("ffmpeg")
    source = Path(args.input).expanduser().resolve()
    info = vt.probe_video(source)
    if not info["has_audio"]:
        raise ToolkitError("Motion effects keep the original speech; the input has no audio stream")
    approval_path = Path(args.approval).expanduser().resolve()
    subtitle_path = Path(args.subtitles).expanduser().resolve() if args.subtitles else None
    subtitles = vt.check_render_lock(source, approval_path, subtitle_path)
    timing = resolve_time(source=source, at=args.at, start=args.start, transcript_path=args.transcript,
                          occurrence=args.occurrence, lead=args.lead)
    return source, info, subtitles, timing


def _output(args: argparse.Namespace, default: Path) -> Path:
    return Path(args.output).expanduser().resolve() if args.output else default


def preview_window(scene: dict[str, Any], video_duration: float) -> tuple[float, float]:
    return max(0.0, scene["start"] - PREVIEW_PAD), min(video_duration, scene["end"] + PREVIEW_PAD)


def _report(kind: str, output: Path, scene: dict[str, Any], timing: dict[str, Any], manifest: Path) -> None:
    where = f"phrase {timing['phrase']!r} at {timing['word_time']:.2f}s" if timing["phrase"] else f"--start {timing['word_time']:.2f}s"
    print(f"{kind}: {output}")
    print(f"Effect: {scene['effect']} ({where}; effect window {scene['start']:.2f}-{scene['end']:.2f}s on the source timeline)")
    print(f"Scene record: {manifest}")
    print("Manual QA still required: face not covered, legibility, safe zones in the real platform preview.")


def command_preview(args: argparse.Namespace) -> None:
    effect = require_implemented(args.effect)
    source, info, subtitles, timing = _prepare(args)
    duration = float(info["duration_seconds"])
    scene = plan_scene(effect, timing["trigger"], args, duration)
    output = _output(args, TOOLKIT_ROOT / "job" / "motion-effects" / f"preview-{effect}.mp4")
    ensure_private_output(output, source)
    window = preview_window(scene, duration)
    render_scene(source=source, scene=scene, window=window, subtitles=subtitles, output=output, quality="preview")
    manifest = write_manifest(output, {"kind": "preview", "source_file": source.name, "timing": timing, "scene": scene,
                                       "window_on_source": list(window), "subtitles_burned": subtitles is not None})
    _report("Preview", output, scene, timing, manifest)


def command_apply(args: argparse.Namespace) -> None:
    effect = require_implemented(args.effect)
    if not args.confirm_effect_approval:
        raise ToolkitError("Refusing to apply without --confirm-effect-approval after the user approved this effect plan/preview in chat")
    source, info, subtitles, timing = _prepare(args)
    duration = float(info["duration_seconds"])
    scene = plan_scene(effect, timing["trigger"], args, duration)
    output = _output(args, TOOLKIT_ROOT / "dist" / f"motion-{effect}.mp4")
    ensure_private_output(output, source)
    render_scene(source=source, scene=scene, window=(0.0, duration), subtitles=subtitles, output=output, quality="final")
    manifest = write_manifest(output, {"kind": "apply", "source_file": source.name, "timing": timing, "scene": scene,
                                       "subtitles_burned": subtitles is not None})
    _report("Applied", output, scene, timing, manifest)
    print("Next: video_toolkit.py validate --input <this file>, then manual review before delivery.")


def _compare(args: argparse.Namespace, effects: list[str], default_name: str) -> None:
    source, info, subtitles, timing = _prepare(args)
    duration = float(info["duration_seconds"])
    scenes = [plan_scene(e, timing["trigger"], args, duration) for e in effects]
    output = _output(args, TOOLKIT_ROOT / "job" / "motion-effects" / default_name)
    ensure_private_output(output, source)
    with tempfile.TemporaryDirectory(prefix="motion-compare-") as temp_name:
        parts = []
        for index, scene in enumerate(scenes):
            part = Path(temp_name) / f"part-{index}.mp4"
            render_scene(source=source, scene=scene, window=preview_window(scene, duration), subtitles=subtitles,
                         output=part, quality="preview", label=f"{index + 1}/{len(scenes)} {scene['effect']}")
            parts.append(part)
        inputs = [arg for part in parts for arg in ("-i", str(part))]
        labels = "".join(f"[{i}:v][{i}:a]" for i in range(len(parts)))
        output.parent.mkdir(parents=True, exist_ok=True)
        vt.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *inputs,
                "-filter_complex", f"{labels}concat=n={len(parts)}:v=1:a=1[v][a]", "-map", "[v]", "-map", "[a]",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-movflags", "+faststart", str(output)])
    manifest = write_manifest(output, {"kind": "compare", "source_file": source.name, "timing": timing, "scenes": scenes,
                                       "subtitles_burned": subtitles is not None})
    print(f"Compare (sequential previews, labelled 1..{len(scenes)}): {output}")
    print(f"Effects: {', '.join(effects)}; scene record: {manifest}")
    print("Manual QA still required: face not covered, legibility, safe zones in the real platform preview.")


def command_compare(args: argparse.Namespace) -> None:
    _compare(args, parse_effect_list(args.effects), "compare.mp4")


def command_preview_all(args: argparse.Namespace) -> None:
    effects = list(IMPLEMENTED) if args.items else [e for e in IMPLEMENTED if e != "checklist"]
    if not args.items:
        print("NOTE: checklist skipped (no --items given).", file=sys.stderr)
    _compare(args, effects, "preview-all.mp4")


def command_list(args: argparse.Namespace) -> None:
    rows = [{"id": i, "name": n, "matte_required": m, "status": effect_status(i), "typical_use": u} for i, n, m, u in EFFECTS]
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return
    print("| ID | Name | Matte | V1 status |")
    print("|---|---|---|---|")
    for row in rows:
        print(f"| {row['id']} | {row['name']} | {'yes' if row['matte_required'] else 'no'} | {row['status']} |")
    print(f"\n{len(IMPLEMENTED)} of {len(EFFECTS)} effects implemented. Not implemented: subject matte, upstream Chrome renderer.")


def available_filters() -> set[str]:
    result = subprocess.run(["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True)
    names = set()
    for line in result.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 3 and "->" in parts[2]:
            names.add(parts[1])
    return names


def command_check(args: argparse.Namespace) -> int:
    import shutil
    report: dict[str, Any] = {"ffmpeg": shutil.which("ffmpeg"), "ffprobe": shutil.which("ffprobe"),
                              "font": str(FONT) if FONT.is_file() else None}
    filters = available_filters() if report["ffmpeg"] else set()
    report["missing_filters"] = [f for f in REQUIRED_FILTERS if f not in filters]
    ready = bool(report["ffmpeg"] and report["ffprobe"] and report["font"] and not report["missing_filters"])
    report["available_effects"] = list(IMPLEMENTED) if ready else []
    report["not_implemented"] = [e[0] for e in EFFECTS if e[0] not in IMPLEMENTED]
    report["status"] = "READY_FOR_V1_EFFECTS" if ready else "BLOCKED"
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if ready else 1


def add_render_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--input", required=True, help="Private source video inside the job workspace")
    p.add_argument("--at", help="Spoken word or phrase; resolved through --transcript word timestamps")
    p.add_argument("--start", type=float, help="Trigger time in seconds on the source timeline (instead of --at)")
    p.add_argument("--transcript", help="transcript.json from video_toolkit.py transcribe")
    p.add_argument("--occurrence", type=int, help="Which occurrence of the phrase to use (1-based)")
    p.add_argument("--lead", type=float, default=DEFAULT_LEAD, help="Seconds before the word (default 0.08; not applied to --start)")
    p.add_argument("--duration", type=float, default=3.0, help="Effect length in seconds (not used by zoom-through-cut)")
    p.add_argument("--zoom", type=float, default=1.15, help="digital-zoom punch-in factor, 1.03-1.35")
    p.add_argument("--text", help="digital-zoom: optional one-line caption (max 24 chars)")
    p.add_argument("--items", help="checklist: items separated by '|', 1-5 items, max 24 chars each")
    p.add_argument("--approval", default="job/subtitle-approval.json")
    p.add_argument("--subtitles", help="Approved subtitles JSON (required when the approval is SUBTITLES_APPROVED)")
    p.add_argument("--output")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Motion Effects V1 (matte-free FFmpeg effects)")
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check", help="Check FFmpeg/ffprobe/filters/font and list available effects")
    check.set_defaults(func=command_check)
    lst = sub.add_parser("list", help="All 17 effect IDs with V1 status")
    lst.add_argument("--json", action="store_true")
    lst.set_defaults(func=command_list)
    preview = sub.add_parser("preview", help="Short preview clip of one effect (render lock applies)")
    preview.add_argument("--effect", required=True)
    add_render_args(preview)
    preview.set_defaults(func=command_preview)
    preview_all = sub.add_parser("preview-all", help="Sequential previews of every implemented effect")
    add_render_args(preview_all)
    preview_all.set_defaults(func=command_preview_all)
    compare = sub.add_parser("compare", help="Sequential labelled previews of several implemented effects")
    compare.add_argument("--effects", required=True, help="Comma-separated effect IDs")
    add_render_args(compare)
    compare.set_defaults(func=command_compare)
    apply = sub.add_parser("apply", help="Full-length MP4 with one approved effect over the original footage")
    apply.add_argument("--effect", required=True)
    apply.add_argument("--confirm-effect-approval", action="store_true",
                       help="Only after the user approved this effect plan/preview in chat")
    add_render_args(apply)
    apply.set_defaults(func=command_apply)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args) or 0)
    except ToolkitError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
