#!/usr/bin/env python3
"""Motion Effects: matte-free FFmpeg effects (V1) and person-matte effects.

Specification: 08-VIDEO-STUDIO/MOTION-EFFECTS-ENGINE-INTEGRATION.md

V1 (FFmpeg only): digital-zoom, zoom-through-cut, checklist. Their front-layer graphics (checklist
panel, zoom caption) are placed off the speaker's face by face_detect.py (YuNet; `face-setup` once).
Person matte (person_matte.py + matte_effects.py, optional deps in requirements-matte.txt):
text-behind-head, headline-wall, couch-wall, green-screen, chart-grow, frame-break, cover-story,
doodle-boil, paper-cut. A matte effect needs `motion_effects.py matte --input <source>` first
(cached per source SHA-256 in the git-ignored job workspace) and a human check of its QA sheet.
The upstream headless-Chrome renderer and the remaining effects are NOT implemented; asking for
them fails with a clear error and the reason.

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
# Subtitles are bottom-anchored with margin_v 500 (config/default-style.json): two lines reach up to
# about y=1250, so front-layer graphics must end above this line.
GRAPHICS_BOTTOM = 1230
# V1 effects that draw front-layer graphics; their position is chosen by the face check.
FACE_CHECKED = ("checklist", "digital-zoom")

# (id, name, matte required, typical use) — the 17 upstream scene templates + text-behind-head.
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
    ("text-behind-head", "Text Behind Head", True, "Big word behind the speaker's head"),
]
EFFECT_INFO = {e[0]: e for e in EFFECTS}
V1_IMPLEMENTED = ("digital-zoom", "zoom-through-cut", "checklist")
MATTE_IMPLEMENTED = ("text-behind-head", "headline-wall", "couch-wall", "green-screen", "chart-grow",
                     "frame-break", "cover-story", "doodle-boil", "paper-cut")
IMPLEMENTED = V1_IMPLEMENTED + MATTE_IMPLEMENTED
# Why the rest is not shipped (checked by eye on real renders; quality over count).
NOT_IMPLEMENTED_REASONS = {
    "orbit": "tried with the matte: the flat 2.5D card ring read as labels stuck to the chest, not a convincing orbit",
    "vertigo": "tried with the matte: a 2D background zoom over an inpainted plate is invisible on plain walls and "
               "smears on textured rooms; a real dolly zoom needs depth/parallax",
    "glass-type": "tried with the matte: refraction of a plain wall reads as flat grey text and picks up the "
                  "speaker's hair without a clean background plate",
    "ui-world": "needs the upstream headless-Chrome renderer",
    "phone-mockup": "needs the upstream headless-Chrome renderer",
    "pull-back-reveal": "needs the upstream headless-Chrome renderer",
}
REQUIRED_FILTERS = ("zoompan", "drawtext", "drawbox", "gblur", "ass", "concat", "scale", "crop")

MANUAL_QA = [
    "Front-layer graphics do not cover the face: the face check samples the window and moves checklist/caption "
    "off the face, but it samples frames (no frame-by-frame tracking) — still look at every preview.",
    "Text is legible and inside the safe zones in the real platform preview.",
    "The trigger lands on the intended word; adjust --lead or --start if not.",
    "No two heavy effects back to back; leave ~1.5 s of plain talking between them.",
]
MATTE_QA = [
    "Check the matte edges by eye: hair, hands and fingers, fast head turns, glasses, microphones.",
    "Objects touching the speaker (desk, chair, mic) may be treated as part of the person.",
    "Text behind the person must stay readable; the engine refuses layouts that hide it, but look anyway.",
]


# ---------------------------------------------------------------------------
# Effect registry
# ---------------------------------------------------------------------------

def effect_status(effect_id: str) -> str:
    if effect_id in V1_IMPLEMENTED:
        return "implemented (V1, FFmpeg approximation)"
    if effect_id in MATTE_IMPLEMENTED:
        return "implemented (person matte)"
    return "not implemented"


def require_implemented(effect_id: str) -> str:
    if effect_id not in EFFECT_INFO:
        raise ToolkitError(f"Unknown effect '{effect_id}'. Run 'motion_effects.py list' to see all {len(EFFECTS)} IDs.")
    if effect_id not in IMPLEMENTED:
        _, name, matte, _ = EFFECT_INFO[effect_id]
        reason = NOT_IMPLEMENTED_REASONS.get(effect_id, "needs the upstream headless-Chrome renderer")
        raise ToolkitError(
            f"Effect '{effect_id}' ({name}) is not implemented ({reason}). "
            f"Ефект не реалізовано. Available now: {', '.join(IMPLEMENTED)}."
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
                f"x='max(40,({usable_w}-text_w)/2)':y={int(params.get('caption_y', SAFE_TOP + 40))}:alpha='{fade}':"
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
        panel_x, panel_y = 60, int(params.get("panel_y", SAFE_TOP + 40))
        panel_w = usable_w - 2 * panel_x
        panel_h = checklist_height(len(items))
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
# Face check: keep front-layer graphics off the speaker's face
# ---------------------------------------------------------------------------

CHECKLIST_ROW_H, CHECKLIST_PAD = 100, 30
CAPTION_H = 90             # 60 px DejaVu Bold with a 5 px border, one line


def checklist_height(count: int) -> int:
    return CHECKLIST_PAD * 2 + CHECKLIST_ROW_H * count - (CHECKLIST_ROW_H - 64)


def front_layer_slots(effect: str, params: dict[str, Any]) -> list[tuple[str, dict[str, float]]]:
    """Candidate positions (in order of preference) of the effect's front-layer graphic on the canvas."""
    usable_w = WIDTH - SAFE_RIGHT
    if effect == "checklist":
        h = checklist_height(len(params["items"]))
        x, w = 60, usable_w - 120
        return [("top", {"x": x, "y": SAFE_TOP + 40, "w": w, "h": h}),
                ("lower", {"x": x, "y": GRAPHICS_BOTTOM - h, "w": w, "h": h})]
    if effect == "digital-zoom" and params.get("text"):
        x, w = 40, usable_w - 80
        return [("top", {"x": x, "y": SAFE_TOP + 40, "w": w, "h": CAPTION_H}),
                ("lower", {"x": x, "y": GRAPHICS_BOTTOM - CAPTION_H, "w": w, "h": CAPTION_H})]
    return []


def _face_module():
    try:
        import face_detect as fd
    except ImportError as exc:   # numpy/opencv missing: the check is unavailable, rendering still works
        return None, str(exc)
    return fd, ""


def face_check(scene: dict[str, Any], source: Path, args: argparse.Namespace, sampler=None) -> dict[str, Any]:
    """Sample the effect window for faces and move the front-layer graphic to a slot that covers none.

    Updates scene["params"] (panel_y / caption_y) and returns the record stored in the manifest.
    `sampler(source, start, end)` is injectable for tests.
    """
    effect = scene["effect"]
    if effect in MATTE_IMPLEMENTED:
        return {"status": "not_applicable", "reason": "matte effect: layout follows the person matte; check by eye"}
    slots = front_layer_slots(effect, scene["params"])
    if not slots:
        return {"status": "not_applicable", "reason": "no front-layer graphic"}
    if getattr(args, "no_face_check", False):
        return {"status": "skipped_by_user", "slot": slots[0][0]}
    fd, why = _face_module()
    if fd is None:
        return {"status": "unavailable", "reason": f"face detection packages missing: {why}", "slot": slots[0][0]}
    result = (sampler or fd.sample_faces)(source, scene["start"], scene["end"])
    record: dict[str, Any] = {k: result[k] for k in ("status", "reason", "samples", "frames_with_face", "model")
                              if k in result}
    if result["status"] != "ok":
        record["slot"] = slots[0][0]
        return record
    faces = [fd.pad_face(f) for f in result["faces"]]
    if effect == "digital-zoom":
        # Caption is drawn after the punch-in: check where the face is at full zoom (and before it).
        faces = faces + [fd.zoom_box(f, scene["params"]["zoom"]) for f in faces]
    record["face_area"] = fd.rounded(fd.union(faces))
    chosen = fd.choose_slot(faces, slots)
    if chosen is None:
        name, rect = min(slots, key=lambda slot: fd.worst_overlap(faces, slot[1]))
        share = fd.worst_overlap(faces, rect)
        if not getattr(args, "allow_face_overlap", False):
            raise ToolkitError(
                f"{effect}: every position of the graphic would cover the face (best: '{name}', "
                f"{share:.0%} of the face area). Графіка закриє обличчя в будь-якому положенні. "
                "Shorten the list/caption, pick another moment, or pass --allow-face-overlap only after the user "
                "saw this and agreed.")
        record.update({"status": "overlap_accepted", "slot": name, "covered_share": round(share, 3)})
    else:
        name, rect = chosen
        record.update({"status": "clear", "slot": name})
    key = "panel_y" if effect == "checklist" else "caption_y"
    scene["params"][key] = int(rect["y"])
    record["graphic"] = fd.rounded(rect)
    return record


def face_line(record: dict[str, Any]) -> str:
    status = record.get("status")
    if status == "clear":
        moved = " (moved below the face)" if record.get("slot") != "top" else ""
        return f"Face check: graphic does not cover the face in {record.get('samples')} sampled frames{moved}. Still look at the preview."
    if status == "overlap_accepted":
        return f"Face check: WARNING graphic covers ~{record['covered_share']:.0%} of the face (accepted with --allow-face-overlap)."
    if status == "no_face_found":
        return "Face check: no face found in the sampled frames — check by eye."
    if status == "unavailable":
        return f"Face check: NOT RUN ({record.get('reason')}) — check by eye that the face is not covered."
    if status == "skipped_by_user":
        return "Face check: skipped (--no-face-check) — check by eye."
    return "Face check: not applicable for this effect; check by eye."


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
    elif effect in MATTE_IMPLEMENTED:
        if not 1.5 <= duration <= 8:
            raise ToolkitError(f"--duration for {effect} must be between 1.5 and 8 seconds")
        params = matte_params(effect, args)
        start, end = trigger, trigger + duration
    else:
        raise ToolkitError(f"No renderer for effect '{effect}'")
    if end > video_duration + 1e-3:
        raise ToolkitError(f"The effect window {start:.2f}-{end:.2f} s goes past the end of the video ({video_duration:.2f} s)")
    return {"effect": effect, "start": round(start, 3), "end": round(end, 3), "params": params}


def _items(args: argparse.Namespace, label: str, lo: int, hi: int, max_chars: int) -> list[str]:
    if not args.items:
        raise ToolkitError(f"{label} needs --items \"First|Second|...\"")
    items = [check_text(i, "Item", max_chars) for i in args.items.split("|") if i.strip()]
    if not lo <= len(items) <= hi:
        raise ToolkitError(f"{label} supports {lo}-{hi} items")
    return items


def _user_file(value: str, label: str) -> str:
    path = Path(value).expanduser().resolve()
    if not path.is_file():
        raise ToolkitError(f"{label} not found: {path}. Use only images the user provided.")
    return str(path)


def matte_params(effect: str, args: argparse.Namespace) -> dict[str, Any]:
    """Validate the inputs of a matte effect. Content always comes from the user, never invented."""
    params: dict[str, Any] = {}
    if args.color:
        if not (len(args.color) == 7 and args.color.startswith("#")):
            raise ToolkitError("--color must look like #RRGGBB")
        params["color"] = args.color
    if effect in ("text-behind-head",):
        params["text"] = check_text(args.text or "", "--text (the big word)", 14)
    elif effect == "cover-story":
        params["text"] = check_text(args.text or "", "--text (the masthead)", 12)
        params["items"] = _items(args, "cover-story", 0, 3, 28) if args.items else []
    elif effect == "headline-wall":
        params["items"] = _items(args, "headline-wall", 2, 6, 70)
    elif effect == "couch-wall":
        if not args.images:
            raise ToolkitError("couch-wall needs --images a.jpg,b.png (1-6 of the user's own photos/screenshots)")
        images = [_user_file(i.strip(), "Image") for i in args.images.split(",") if i.strip()]
        if not 1 <= len(images) <= 6:
            raise ToolkitError("couch-wall supports 1-6 images")
        params["images"] = images
    elif effect == "green-screen":
        if not args.background:
            raise ToolkitError("green-screen needs --background <image the user provided>")
        params["background"] = _user_file(args.background, "Background image")
        if not 0 <= args.bg_blur <= 20:
            raise ToolkitError("--bg-blur must be between 0 and 20")
        params["bg_blur"] = float(args.bg_blur)
        bg_scroll = float(getattr(args, "bg_scroll", 0.0) or 0.0)
        if not 0 <= bg_scroll <= 80:
            raise ToolkitError("--bg-scroll must be between 0 and 80 px per second")
        params["bg_scroll"] = bg_scroll
    elif effect == "chart-grow":
        if not args.values:
            raise ToolkitError("chart-grow needs --values with the user's own verified numbers, e.g. --values 120,180,260. "
                               "Never invent or estimate data.")
        try:
            values = [float(v) for v in args.values.split(",") if v.strip()]
        except ValueError as exc:
            raise ToolkitError("--values must be comma-separated numbers") from exc
        if not 2 <= len(values) <= 12:
            raise ToolkitError("chart-grow needs 2-12 values")
        params["values"] = values
        if args.labels:
            labels = [check_text(lab, "Label", 8) for lab in args.labels.split(",")]
            if len(labels) != len(values):
                raise ToolkitError("--labels must have exactly one label per value")
            params["labels"] = labels
        if args.unit:
            params["unit"] = check_text(args.unit, "--unit", 4)
        if args.title:
            params["title"] = check_text(args.title, "--title", 40)
    elif effect == "frame-break":
        if args.text:
            params["text"] = check_text(args.text, "--text (account handle)", 24)
    elif effect in ("doodle-boil", "paper-cut"):
        if args.text:
            params["text"] = check_text(args.text, "--text", 20)
    return params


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
                         f"fontsize=40:fontcolor=white:box=1:boxcolor=black@0.6:boxborderw=12:x=40:y={SAFE_TOP - 100}")  # above the safe zone: preview-only label must not cover effect text
        chain.append("format=yuv420p")
        preset, crf = ("veryfast", "23") if quality == "preview" else ("medium", "20")
        output.parent.mkdir(parents=True, exist_ok=True)
        vt.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                "-ss", f"{w0:.3f}", "-t", f"{length:.3f}", "-i", str(source),
                "-filter_complex", f"[0:v]{','.join(chain)}[v]",
                "-map", "[v]", "-map", "0:a:0",
                "-c:v", "libx264", "-preset", preset, "-crf", crf, "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-movflags", "+faststart", str(output)])


def _matte_modules():
    try:
        import person_matte as pm
        import matte_effects as mx
    except ImportError as exc:
        raise ToolkitError(
            "Matte effects need the optional packages from VIDEO-EDITING-TOOLKIT/requirements-matte.txt "
            f"(numpy, opencv-python-headless, onnxruntime, Pillow): {exc}") from exc
    return pm, mx


def render_matte_scene(*, source: Path, scene: dict[str, Any], window: tuple[float, float], subtitles: dict[str, Any] | None,
                       output: Path, quality: str, workspace: Path, label: str | None = None) -> dict[str, Any]:
    """Composite one matte effect frame by frame (Python) and encode with FFmpeg (subtitles burned last)."""
    pm, mx = _matte_modules()
    import numpy as np
    import cv2
    meta = pm.require_matte(source, workspace)
    k0 = int(round(window[0] * FPS))
    w0 = k0 / FPS
    length = window[1] - w0
    n_frames = int(round(length * FPS))
    t0, t1 = scene["start"] - w0, scene["end"] - w0
    canvas = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-threads", "2"]
    vf = pm.canvas_chain()

    def source_frames(start: float, count: int):
        return pm.read_frames(canvas + ["-ss", f"{start:.4f}", "-i", str(source), "-an", "-vf", vf,
                                        "-frames:v", str(count), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                              WIDTH, HEIGHT, 3)

    def full(m):
        return cv2.resize(m, (WIDTH, HEIGHT), interpolation=cv2.INTER_LINEAR).astype(np.float32) / 255.0

    # Pass 1: up to 12 sample frames/mattes of the effect window for layout and QA checks.
    e0 = k0 + int(np.floor(t0 * FPS))
    e_count = max(1, int(np.ceil((t1 - t0) * FPS)))
    step = max(1, e_count // 12)
    frames_s, mattes_s = [], []
    for i, (frame, matte) in enumerate(zip(source_frames(e0 / FPS, e_count), pm.matte_frames(meta, e0, e_count))):
        if i % step == 0:
            frames_s.append(frame.copy())
            mattes_s.append(full(matte))
    try:
        effect = mx.build(scene["effect"], scene["params"], t0, t1, mattes_s, frames_s)
    except mx.EffectInputError as exc:
        raise ToolkitError(f"{scene['effect']}: {exc}") from exc
    del frames_s, mattes_s
    config = vt.load_json(vt.DEFAULT_CONFIG)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="matte-effects-") as temp_name:
        temp = Path(temp_name)
        chain = ["null"]
        if subtitles is not None:
            ass_path = temp / "captions.ass"
            ass_path.write_text(vt.subtitle_ass(shift_subtitles(subtitles, w0, length), config, []), encoding="utf-8")
            chain.append(f"ass='{vt.ffmpeg_escape_path(ass_path)}'")
        if label:
            chain.append(f"drawtext=fontfile='{vt.ffmpeg_escape_path(FONT)}':textfile='{text_file(temp, 'label.txt', label)}':"
                         f"fontsize=40:fontcolor=white:box=1:boxcolor=black@0.6:boxborderw=12:x=40:y={SAFE_TOP + 10}")
        chain.append("format=yuv420p")
        preset, crf = ("veryfast", "21") if quality == "preview" else ("medium", "18")
        encoder = subprocess.Popen(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
             "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{WIDTH}x{HEIGHT}", "-r", str(FPS), "-i", "-",
             "-ss", f"{w0:.4f}", "-t", f"{length:.4f}", "-i", str(source),
             "-filter_complex", f"[0:v]{','.join(chain)}[v]", "-map", "[v]", "-map", "1:a:0", "-shortest",
             "-c:v", "libx264", "-preset", preset, "-crf", crf, "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-movflags", "+faststart", str(output)],
            stdin=subprocess.PIPE, stderr=subprocess.PIPE)
        written = 0
        try:
            mattes = pm.matte_frames(meta, k0, n_frames)
            last = None
            for i, frame in enumerate(source_frames(w0, n_frames)):
                matte = next(mattes, None)
                last = matte if matte is not None else last
                t = i / FPS
                out = mx.render_frame(effect, t, frame, full(last)) if effect.active(t) and last is not None else frame
                encoder.stdin.write(np.ascontiguousarray(out).tobytes())
                written += 1
        except BrokenPipeError:
            pass
        finally:
            encoder.stdin.close()
            err = encoder.stderr.read().decode("utf-8", "replace")
            encoder.stderr.close()
            code = encoder.wait()
        if code != 0 or written == 0:
            raise ToolkitError(f"Matte effect encode failed ({code}): {err[-2000:]}")
    return {"effect_qa": effect.qa, "fonts": mx.fonts_report(),
            "matte": {k: meta[k] for k in ("model", "model_sha256", "model_licence", "pipeline", "frames")}}


def render_any(*, source: Path, scene: dict[str, Any], window: tuple[float, float], subtitles: dict[str, Any] | None,
               output: Path, quality: str, workspace: Path, label: str | None = None) -> dict[str, Any]:
    if scene["effect"] in MATTE_IMPLEMENTED:
        return render_matte_scene(source=source, scene=scene, window=window, subtitles=subtitles, output=output,
                                  quality=quality, workspace=workspace, label=label)
    render_scene(source=source, scene=scene, window=window, subtitles=subtitles, output=output, quality=quality, label=label)
    return {}


def write_manifest(output: Path, record: dict[str, Any]) -> Path:
    path = output.with_suffix(".json")
    effects = [record["scene"]["effect"]] if "scene" in record else [s["effect"] for s in record.get("scenes", [])]
    matte = any(e in MATTE_IMPLEMENTED for e in effects)
    engine = "motion_effects.py (person matte + FFmpeg)" if matte else "motion_effects.py V1 (FFmpeg, matte-free)"
    vt.write_json(path, {"version": 1, "engine": engine, **record,
                         "manual_qa": MANUAL_QA + (MATTE_QA if matte else [])})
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


def _workspace(args: argparse.Namespace) -> Path:
    return Path(args.workspace).expanduser().resolve() if getattr(args, "workspace", None) else TOOLKIT_ROOT / "job"


def _check_matte_ready(effects: list[str], source: Path, args: argparse.Namespace) -> None:
    """Fail fast (before any rendering) when a matte effect has no matte for this exact source."""
    if any(e in MATTE_IMPLEMENTED for e in effects):
        pm, _ = _matte_modules()
        pm.require_matte(source, _workspace(args))


def _output(args: argparse.Namespace, default: Path) -> Path:
    return Path(args.output).expanduser().resolve() if args.output else default


def preview_window(scene: dict[str, Any], video_duration: float) -> tuple[float, float]:
    return max(0.0, scene["start"] - PREVIEW_PAD), min(video_duration, scene["end"] + PREVIEW_PAD)


def _report(kind: str, output: Path, scene: dict[str, Any], timing: dict[str, Any], manifest: Path,
            faces: dict[str, Any] | None = None) -> None:
    where = f"phrase {timing['phrase']!r} at {timing['word_time']:.2f}s" if timing["phrase"] else f"--start {timing['word_time']:.2f}s"
    print(f"{kind}: {output}")
    print(f"Effect: {scene['effect']} ({where}; effect window {scene['start']:.2f}-{scene['end']:.2f}s on the source timeline)")
    print(f"Scene record: {manifest}")
    if faces is not None:
        print(face_line(faces))
    print("Manual QA still required: face not covered, legibility, safe zones in the real platform preview.")


def command_preview(args: argparse.Namespace) -> None:
    effect = require_implemented(args.effect)
    source, info, subtitles, timing = _prepare(args)
    duration = float(info["duration_seconds"])
    scene = plan_scene(effect, timing["trigger"], args, duration)
    output = _output(args, TOOLKIT_ROOT / "job" / "motion-effects" / f"preview-{effect}.mp4")
    ensure_private_output(output, source)
    _check_matte_ready([effect], source, args)
    faces = face_check(scene, source, args)
    window = preview_window(scene, duration)
    extra = render_any(source=source, scene=scene, window=window, subtitles=subtitles, output=output, quality="preview",
                       workspace=_workspace(args))
    manifest = write_manifest(output, {"kind": "preview", "source_file": source.name, "timing": timing, "scene": scene,
                                       "window_on_source": list(window), "subtitles_burned": subtitles is not None,
                                       "face_check": faces, **extra})
    _report("Preview", output, scene, timing, manifest, faces)


def command_apply(args: argparse.Namespace) -> None:
    effect = require_implemented(args.effect)
    if not args.confirm_effect_approval:
        raise ToolkitError("Refusing to apply without --confirm-effect-approval after the user approved this effect plan/preview in chat")
    source, info, subtitles, timing = _prepare(args)
    duration = float(info["duration_seconds"])
    scene = plan_scene(effect, timing["trigger"], args, duration)
    output = _output(args, TOOLKIT_ROOT / "dist" / f"motion-{effect}.mp4")
    ensure_private_output(output, source)
    _check_matte_ready([effect], source, args)
    faces = face_check(scene, source, args)
    extra = render_any(source=source, scene=scene, window=(0.0, duration), subtitles=subtitles, output=output,
                       quality="final", workspace=_workspace(args))
    manifest = write_manifest(output, {"kind": "apply", "source_file": source.name, "timing": timing, "scene": scene,
                                       "subtitles_burned": subtitles is not None, "face_check": faces, **extra})
    _report("Applied", output, scene, timing, manifest, faces)
    print("Next: video_toolkit.py validate --input <this file>, then manual review before delivery.")


def _compare(args: argparse.Namespace, effects: list[str], default_name: str) -> None:
    source, info, subtitles, timing = _prepare(args)
    duration = float(info["duration_seconds"])
    scenes = [plan_scene(e, timing["trigger"], args, duration) for e in effects]
    output = _output(args, TOOLKIT_ROOT / "job" / "motion-effects" / default_name)
    ensure_private_output(output, source)
    _check_matte_ready(effects, source, args)
    face_checks = [face_check(scene, source, args) for scene in scenes]
    with tempfile.TemporaryDirectory(prefix="motion-compare-") as temp_name:
        parts = []
        for index, scene in enumerate(scenes):
            part = Path(temp_name) / f"part-{index}.mp4"
            render_any(source=source, scene=scene, window=preview_window(scene, duration), subtitles=subtitles,
                       output=part, quality="preview", workspace=_workspace(args),
                       label=f"{index + 1}/{len(scenes)} {scene['effect']}")
            parts.append(part)
        inputs = [arg for part in parts for arg in ("-i", str(part))]
        labels = "".join(f"[{i}:v][{i}:a]" for i in range(len(parts)))
        output.parent.mkdir(parents=True, exist_ok=True)
        vt.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *inputs,
                "-filter_complex", f"{labels}concat=n={len(parts)}:v=1:a=1[v][a]", "-map", "[v]", "-map", "[a]",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-movflags", "+faststart", str(output)])
    manifest = write_manifest(output, {"kind": "compare", "source_file": source.name, "timing": timing, "scenes": scenes,
                                       "subtitles_burned": subtitles is not None, "face_checks": face_checks})
    print(f"Compare (sequential previews, labelled 1..{len(scenes)}): {output}")
    print(f"Effects: {', '.join(effects)}; scene record: {manifest}")
    for scene, record in zip(scenes, face_checks):
        print(f"  {scene['effect']}: {face_line(record)}")
    print("Manual QA still required: face not covered, legibility, safe zones in the real platform preview.")


def command_compare(args: argparse.Namespace) -> None:
    _compare(args, parse_effect_list(args.effects), "compare.mp4")


def command_preview_all(args: argparse.Namespace) -> None:
    # V1 effects only: matte effects need their own content (images, numbers, words) — use compare.
    effects = list(V1_IMPLEMENTED) if args.items else [e for e in V1_IMPLEMENTED if e != "checklist"]
    if not args.items:
        print("NOTE: checklist skipped (no --items given).", file=sys.stderr)
    _compare(args, effects, "preview-all.mp4")


def command_list(args: argparse.Namespace) -> None:
    rows = [{"id": i, "name": n, "matte_required": m, "status": effect_status(i), "typical_use": u} for i, n, m, u in EFFECTS]
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return
    print("| ID | Name | Matte | Status |")
    print("|---|---|---|---|")
    for row in rows:
        print(f"| {row['id']} | {row['name']} | {'yes' if row['matte_required'] else 'no'} | {row['status']} |")
    print(f"\n{len(IMPLEMENTED)} of {len(EFFECTS)} effects implemented. Matte effects need 'matte' first. "
          "Not implemented: upstream Chrome renderer and the effects listed as 'not implemented'.")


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
    report["available_effects"] = list(V1_IMPLEMENTED) if ready else []
    report["not_implemented"] = [e[0] for e in EFFECTS if e[0] not in IMPLEMENTED]
    try:
        pm, mx = _matte_modules()
        weights = pm.model_path()
        report["matte"] = {"python_packages": pm.deps_status(), "model_file": str(weights) if weights.is_file() else None,
                           "fonts": mx.fonts_report()}
        if ready and weights.is_file() and pm.deps_status().get("onnxruntime"):
            report["available_effects"] += list(MATTE_IMPLEMENTED)
    except ToolkitError as exc:
        report["matte"] = {"status": "optional packages missing", "detail": str(exc)}
    fd, why = _face_module()
    report["face_check"] = fd.status() if fd else {"ready": False, "detail": why}
    report["status"] = "READY_FOR_V1_EFFECTS" if ready else "BLOCKED"
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if ready else 1


def command_matte_setup(args: argparse.Namespace) -> int:
    pm, mx = _matte_modules()
    path = pm.ensure_model()
    print(json.dumps({"model": str(path), "sha256_verified": True, "licence": pm.MODELS[pm.DEFAULT_MODEL]["licence"],
                      "python_packages": pm.deps_status(), "fonts": mx.fonts_report()}, ensure_ascii=False, indent=2))
    return 0


def command_matte(args: argparse.Namespace) -> int:
    """Compute (or reuse) the person matte for a source and write the QA contact sheet. No video is rendered."""
    pm, _ = _matte_modules()
    vt.require_tool("ffmpeg")
    source = Path(args.input).expanduser().resolve()
    vt.probe_video(source)
    workspace = _workspace(args)
    meta = pm.compute_matte(source, workspace, force=args.force)
    sheet = Path(args.qa).expanduser().resolve() if args.qa else Path(meta["dir"]) / "matte-qa.png"
    ensure_private_output(sheet, source)
    pm.qa_sheet(source, meta, sheet)
    print(("Reused" if meta.get("reused") else "Computed") + f" person matte: {pm.describe(meta)}")
    print(f"Matte cache: {meta['dir']}")
    print(f"QA sheet (show it in the chat before any matte effect): {sheet}")
    if meta.get("frames_without_person"):
        print(f"WARNING: no person found in {meta['frames_without_person']} frame(s); matte effects there show no cut-out.")
    print("Check by eye: hair, hands/fingers, fast motion, glasses, objects touching the speaker.")
    return 0


def command_face_setup(args: argparse.Namespace) -> int:
    fd, why = _face_module()
    if fd is None:
        raise ToolkitError(f"Face check needs the packages from requirements-matte.txt: {why}")
    path = fd.ensure_model(download=True)
    print(json.dumps({"model": str(path), "sha256_verified": True, "licence": fd.MODEL["licence"], **fd.status()},
                     ensure_ascii=False, indent=2))
    return 0


def command_face_check(args: argparse.Namespace) -> int:
    """Find faces in a window of the source and write a QA sheet. No video is rendered."""
    fd, why = _face_module()
    if fd is None:
        raise ToolkitError(f"Face check needs the packages from requirements-matte.txt: {why}")
    vt.require_tool("ffmpeg")
    source = Path(args.input).expanduser().resolve()
    info = vt.probe_video(source)
    end = float(args.end) if args.end is not None else float(info["duration_seconds"])
    if not 0 <= args.start < end:
        raise ToolkitError("--start must be before --end")
    result = fd.sample_faces(source, args.start, end, samples=args.samples)
    if result["status"] == "unavailable":
        raise ToolkitError(result["reason"])
    sheet = Path(args.qa).expanduser().resolve() if args.qa else TOOLKIT_ROOT / "job" / "motion-effects" / "face-qa.png"
    ensure_private_output(sheet, source)
    result["qa_sheet"] = fd.qa_sheet(source, args.start, end, sheet)["sheet"]
    result.pop("faces", None)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    print("Green boxes = face area kept free of front-layer graphics. Show the sheet in the chat if in doubt.")
    return 0


def add_render_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--input", required=True, help="Private source video inside the job workspace")
    p.add_argument("--at", help="Spoken word or phrase; resolved through --transcript word timestamps")
    p.add_argument("--start", type=float, help="Trigger time in seconds on the source timeline (instead of --at)")
    p.add_argument("--transcript", help="transcript.json from video_toolkit.py transcribe")
    p.add_argument("--occurrence", type=int, help="Which occurrence of the phrase to use (1-based)")
    p.add_argument("--lead", type=float, default=DEFAULT_LEAD, help="Seconds before the word (default 0.08; not applied to --start)")
    p.add_argument("--duration", type=float, default=3.0, help="Effect length in seconds (not used by zoom-through-cut)")
    p.add_argument("--zoom", type=float, default=1.15, help="digital-zoom punch-in factor, 1.03-1.35")
    p.add_argument("--text", help="digital-zoom caption; text-behind-head word; cover-story masthead; frame-break handle")
    p.add_argument("--items", help="checklist / headline-wall / cover-story: items separated by '|'")
    p.add_argument("--images", help="couch-wall: comma-separated paths of the user's own photos/screenshots (1-6)")
    p.add_argument("--background", help="green-screen: the user's own background image")
    p.add_argument("--bg-blur", type=float, default=0.0, help="green-screen: background blur 0-20")
    p.add_argument("--bg-scroll", type=float, default=0.0,
                   help="green-screen: slow vertical scroll of the background, 0-80 px per second (0 = still)")
    p.add_argument("--values", help="chart-grow: the user's verified numbers, comma-separated (never invented)")
    p.add_argument("--labels", help="chart-grow: one short label per value, comma-separated")
    p.add_argument("--unit", help="chart-grow: unit suffix shown after values, e.g. %%")
    p.add_argument("--title", help="chart-grow: chart title (max 40 chars)")
    p.add_argument("--color", help="Accent/text colour #RRGGBB for matte effects")
    p.add_argument("--workspace", help="Job workspace holding the matte cache (default VIDEO-EDITING-TOOLKIT/job)")
    p.add_argument("--approval", default="job/subtitle-approval.json")
    p.add_argument("--subtitles", help="Approved subtitles JSON (required when the approval is SUBTITLES_APPROVED)")
    p.add_argument("--output")
    p.add_argument("--no-face-check", action="store_true", help="Do not run the face check (then check by eye)")
    p.add_argument("--allow-face-overlap", action="store_true",
                   help="Render even if the graphic covers the face — only after the user saw and agreed")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Motion Effects (V1 FFmpeg effects + person-matte effects)")
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check", help="Check FFmpeg/ffprobe/filters/font, matte packages/model, available effects")
    check.set_defaults(func=command_check)
    setup = sub.add_parser("matte-setup", help="Download and verify the person-matte model weights (SHA-256 pinned)")
    setup.set_defaults(func=command_matte_setup)
    matte = sub.add_parser("matte", help="Compute/reuse the person matte for a source and write a QA sheet (no video)")
    matte.add_argument("--input", required=True)
    matte.add_argument("--workspace", help="Job workspace (default VIDEO-EDITING-TOOLKIT/job)")
    matte.add_argument("--qa", help="Where to write the QA contact sheet PNG (default inside the matte cache)")
    matte.add_argument("--force", action="store_true", help="Recompute even if a cached matte exists")
    matte.set_defaults(func=command_matte)
    fsetup = sub.add_parser("face-setup", help="Download and verify the face detector weights (SHA-256 pinned, ~0.2 MB)")
    fsetup.set_defaults(func=command_face_setup)
    fcheck = sub.add_parser("face-check", help="Find faces in a window and write a QA sheet (no video)")
    fcheck.add_argument("--input", required=True)
    fcheck.add_argument("--start", type=float, default=0.0)
    fcheck.add_argument("--end", type=float)
    fcheck.add_argument("--samples", type=int, default=8)
    fcheck.add_argument("--qa", help="Where to write the QA sheet PNG (default job/motion-effects/face-qa.png)")
    fcheck.set_defaults(func=command_face_check)
    lst = sub.add_parser("list", help="All effect IDs with their status")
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
