"""REEL AI STUDIO V2 — subtitle fit: every subtitle measured as libass really draws it, kept inside the frame,
out of the Instagram interface zones and off the speaker's face.

How it works
1. The finished captions ASS is drawn by the same libass (FFmpeg `ass` filter, same fonts) on a transparent
   1080x1920 canvas, only at the sampled moments: near the end of every subtitle event, when its text, plates
   and animations are complete. The visible pixels give the real box of each subtitle (lines, plates, outline).
2. Frame check: the box must keep FRAME_PAD px from the left and right edge and must not touch the Instagram
   zones of look.SAFE_ZONES (header, caption and buttons, right button column).
3. Face check: the source frames under each subtitle are sampled with the face detector of Motion Effects
   (scripts/face_detect.py, YuNet); padded face boxes are compared with the measured subtitle box.
4. Fixes, smallest first, applied to all ASS events of that subtitle only:
   - a subtitle on the face moves just above or just below it (the shorter move that stays inside the frame
     and out of the zones);
   - a subtitle that does not fit (too wide, too many lines, into a zone) is drawn smaller: 90 %, 80 %, 70 %;
   - then it is measured again. What still fails is reported with its time code: the render stops and the
     person decides (shorten or split the approved subtitle, pick another style or size, or accept it).
Words, order and timing of the approved subtitles never change: only size and vertical position.

What this does NOT do: the face detector misses faces in profile, in the dark or very small; a subtitle drawn
during a full-screen insert or an effect that shows the speaker in a shape is not face-checked (there the
canvas face is not where the face is). Those cases are listed in the notes: check them by eye.
"""
from __future__ import annotations

import math
import re
import subprocess
from pathlib import Path
from typing import Any, Callable

W, H = 1080, 1920
FPS = 25
FRAME_PAD = 24                    # px of free space kept at the left and right edge of the frame
FACE_GAP = 24                     # px between a moved subtitle and the face box
ALPHA_MIN = 24                    # pixels fainter than this (soft shadow edges) do not count as text
SHRINK_STEPS = (0.9, 0.8, 0.7)    # smaller sizes tried in order; never below 70 %
MAX_SAMPLES = 10                  # measured moments per subtitle
FACE_SAMPLES = 4                  # source frames per subtitle for the face check
MAX_PASSES = 6

Box = dict[str, float]


class FitError(Exception):
    pass


# ---------------------------------------------------------------- geometry

def zone_boxes(zones: dict[str, tuple[float, float, float, float]]) -> dict[str, Box]:
    return {name: {"x": x * W, "y": y * H, "w": w * W, "h": h * H} for name, (x, y, w, h) in zones.items()}


def overlaps(a: Box, b: Box) -> bool:
    return a["x"] < b["x"] + b["w"] and b["x"] < a["x"] + a["w"] and a["y"] < b["y"] + b["h"] and b["y"] < a["y"] + a["h"]


def union(boxes: list[Box]) -> Box | None:
    boxes = [b for b in boxes if b]
    if not boxes:
        return None
    x0, y0 = min(b["x"] for b in boxes), min(b["y"] for b in boxes)
    x1, y1 = max(b["x"] + b["w"] for b in boxes), max(b["y"] + b["h"] for b in boxes)
    return {"x": x0, "y": y0, "w": x1 - x0, "h": y1 - y0}


def band(zones: dict[str, Box]) -> tuple[float, float]:
    """Free vertical band for full-width text: below the top zone and above the bottom zone."""
    top = zones.get("top")
    bottom = zones.get("bottom")
    return ((top["y"] + top["h"]) if top else 0.0) + 4, (bottom["y"] if bottom else float(H)) - 4


def frame_problems(box: Box, zones: dict[str, Box], zone_names: dict[str, str]) -> list[str]:
    out = []
    if box["x"] < FRAME_PAD or box["x"] + box["w"] > W - FRAME_PAD:
        out.append("виходить за край кадру")
    if box["y"] < 0 or box["y"] + box["h"] > H:
        out.append("виходить за верх або низ кадру")
    for name, zone in zones.items():
        if overlaps(box, zone):
            out.append(f"перекриває зону «{zone_names.get(name, name)}»")
    return out


def face_hits(box: Box, faces: list[Box]) -> list[Box]:
    return [f for f in faces if overlaps(box, f)]


def choose_shift(box: Box, faces: list[Box], zones: dict[str, Box]) -> float | None:
    """Vertical move (px, negative = up) that takes the box off every face and keeps it inside the free band
    and out of the zones; the shorter of 'just above' and 'just below'. 0 when nothing is covered, None when
    no move works at this size."""
    if not face_hits(box, faces):
        return 0.0
    face = union(faces)
    top_limit, bottom_limit = band(zones)
    options = [face["y"] - FACE_GAP - (box["y"] + box["h"]), face["y"] + face["h"] + FACE_GAP - box["y"]]
    good = []
    for dy in options:
        moved = {**box, "y": box["y"] + dy}
        if moved["y"] < top_limit or moved["y"] + moved["h"] > bottom_limit:
            continue
        if face_hits(moved, faces) or any(overlaps(moved, z) for z in zones.values()):
            continue
        good.append(dy)
    return min(good, key=abs) if good else None


def bring_into_band(box: Box, zones: dict[str, Box]) -> float | None:
    """Vertical move that brings a box that fits the band's height out of the top/bottom zone; None if too tall."""
    top_limit, bottom_limit = band(zones)
    if box["h"] > bottom_limit - top_limit:
        return None
    if box["y"] < top_limit:
        return top_limit - box["y"]
    if box["y"] + box["h"] > bottom_limit:
        return bottom_limit - (box["y"] + box["h"])
    return 0.0


def alpha_bbox(frame: bytes, width: int = W, height: int = H, threshold: int = ALPHA_MIN) -> Box | None:
    """Box of the visible pixels of one alpha frame (gray bytes, row by row)."""
    table = bytes(0 if v < threshold else 255 for v in range(256))
    data = frame.translate(table)
    top = bottom = None
    left, right = width, -1
    for r in range(height):
        row = data[r * width:(r + 1) * width]
        stripped = row.lstrip(b"\0")
        if not stripped:
            continue
        top = r if top is None else top
        bottom = r
        left = min(left, width - len(stripped))
        right = max(right, len(row.rstrip(b"\0")) - 1)
    if top is None:
        return None
    return {"x": float(left), "y": float(top), "w": float(right - left + 1), "h": float(bottom - top + 1)}


# ---------------------------------------------------------------- ASS reading and per-subtitle changes

DIALOGUE = re.compile(r"^Dialogue:\s*(.*)$")
ASS_T = re.compile(r"^(\d+):(\d\d):(\d\d)[.](\d\d)$")


def ass_seconds(value: str) -> float:
    m = ASS_T.match(value.strip())
    if not m:
        raise FitError(f"bad ASS time: {value}")
    h, mi, s, cs = (int(g) for g in m.groups())
    return h * 3600 + mi * 60 + s + cs / 100


def parse(ass_text: str) -> tuple[list[str], dict[str, dict[str, Any]], list[dict[str, Any]]]:
    """Lines, styles {name: {size, align, margin_v}} and events [{line, start, end, style, fields, text}]."""
    lines = ass_text.splitlines()
    styles: dict[str, dict[str, Any]] = {}
    events = []
    names: list[str] = []
    for i, line in enumerate(lines):
        if line.startswith("Format:") and "Fontsize" in line:
            names = [p.strip() for p in line[7:].split(",")]
            continue
        if line.startswith("Style:"):
            f = dict(zip(names, (p.strip() for p in line[6:].split(","))))
            styles[f["Name"]] = {"size": float(f["Fontsize"]), "align": int(f["Alignment"]), "margin_v": int(float(f["MarginV"]))}
            continue
        m = DIALOGUE.match(line)
        if m:
            f = m.group(1).split(",", 9)
            events.append({"line": i, "start": ass_seconds(f[1]), "end": ass_seconds(f[2]), "style": f[3].strip(),
                           "fields": f[:9], "text": f[9]})
    return lines, styles, events


NUM = r"(-?\d+(?:\.\d+)?)"


def _fmt(v: float) -> str:
    return f"{round(v, 1):g}"


def _transform_coords(text: str, fx: Callable[[float], float], fy: Callable[[float], float]) -> str:
    def pos(m: re.Match) -> str:
        return f"\\pos({_fmt(fx(float(m.group(1))))},{_fmt(fy(float(m.group(2))))})"

    def move(m: re.Match) -> str:
        x1, y1, x2, y2 = (float(m.group(i)) for i in range(1, 5))
        rest = m.group(5) or ""
        return f"\\move({_fmt(fx(x1))},{_fmt(fy(y1))},{_fmt(fx(x2))},{_fmt(fy(y2))}{rest})"

    def clip(m: re.Match) -> str:  # frame edges (0, W, H) stay: they only mean "no limit on this side"
        x0, y0, x1, y1 = (float(m.group(i)) for i in range(2, 6))
        keep_x = lambda v: v if v in (0, W) else fx(v)
        keep_y = lambda v: v if v in (0, H) else fy(v)
        return f"\\{m.group(1)}({_fmt(keep_x(x0))},{_fmt(keep_y(y0))},{_fmt(keep_x(x1))},{_fmt(keep_y(y1))})"

    text = re.sub(rf"\\pos\(\s*{NUM}\s*,\s*{NUM}\s*\)", pos, text)
    text = re.sub(rf"\\move\(\s*{NUM}\s*,\s*{NUM}\s*,\s*{NUM}\s*,\s*{NUM}\s*((?:,\s*{NUM}\s*)*)\)", move, text)
    text = re.sub(rf"\\(i?clip)\(\s*{NUM}\s*,\s*{NUM}\s*,\s*{NUM}\s*,\s*{NUM}\s*\)", clip, text)
    return text


def has_position(text: str) -> bool:
    return bool(re.search(r"\\(pos|move)\(", text))


def adjust_event(event: dict[str, Any], style: dict[str, Any], k: float, dy: float, anchor: Box | None) -> str:
    """One Dialogue line drawn at k of its size and moved dy px vertically (text and timing unchanged)."""
    text = event["text"]
    fields = list(event["fields"])
    if abs(k - 1) > 1e-6:
        text = re.sub(r"\\fs(\d+(?:\.\d+)?)", lambda m: f"\\fs{_fmt(float(m.group(1)) * k)}", text)
        base = _fmt(style["size"] * k)
        text = re.sub(r"\\r(?=[\\}])", lambda m: f"\\r\\fs{base}", text)
        text = "{\\fs" + base + "}" + text
    if has_position(text):
        ax = anchor["x"] if anchor else 0.0
        ay = (anchor["y"] + anchor["h"]) if anchor else 0.0   # shrink towards the subtitle's own bottom-left
        text = _transform_coords(text, lambda x: ax + (x - ax) * k, lambda y: ay + (y - ay) * k + dy)
    elif abs(dy) > 0.5:
        align = style["align"]
        an = re.search(r"\\an([1-9])", text)
        align = int(an.group(1)) if an else align
        margin = int(fields[7]) if fields[7].strip() not in ("", "0") else style["margin_v"]
        if align in (1, 2, 3):
            fields[7] = str(int(round(margin - dy)))
        elif align in (7, 8, 9):
            fields[7] = str(int(round(margin + dy)))
        else:   # middle: an explicit position at the vertical centre plus the move
            x = {4: 140, 5: W / 2, 6: W - 140}[align]
            text = "{\\an" + str(align) + "\\pos(" + _fmt(x) + "," + _fmt(H / 2 + dy) + ")}" + text
    return "Dialogue: " + ",".join(fields) + "," + text


# ---------------------------------------------------------------- subtitles and sampled moments

def group_events(events: list[dict[str, Any]], segments: list[dict[str, Any]]) -> list[list[int]]:
    """Indexes of the ASS events that belong to each subtitle (event start inside the subtitle's time)."""
    groups: list[list[int]] = [[] for _ in segments]
    for i, ev in enumerate(events):
        for j, seg in enumerate(segments):
            if seg["start"] - 1e-3 <= ev["start"] < seg["end"] - 1e-3:
                groups[j].append(i)
                break
    return groups


def sample_frames(events: list[dict[str, Any]], idxs: list[int]) -> list[int]:
    """Frame numbers (at FPS) near the end of each event of a subtitle, when its text and motion are complete."""
    frames = set()
    for i in idxs:
        a, b = events[i]["start"], events[i]["end"]
        if b - a < 1.0 / FPS:
            continue
        t = max(a + 0.02, b - 0.08) if b - a > 0.2 else (a + b) / 2
        n = math.floor(t * FPS)
        if n / FPS < a:
            n = math.ceil(a * FPS)
        if n / FPS < b:
            frames.add(n)
    ordered = sorted(frames)
    if len(ordered) > MAX_SAMPLES:
        step = (len(ordered) - 1) / (MAX_SAMPLES - 1)
        ordered = sorted({ordered[round(i * step)] for i in range(MAX_SAMPLES)})
    return ordered


def render_boxes(ass_path: Path, frames: list[int], duration: float, runner: Callable | None = None) -> dict[int, Box | None]:
    """Draw the ASS with libass on a transparent canvas at the given frames only; box of the visible text per frame."""
    out: dict[int, Box | None] = {}
    frames = sorted(set(frames))
    escaped = str(ass_path).replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")
    for i in range(0, len(frames), 60):
        chunk = frames[i:i + 60]
        select = "+".join(f"eq(n\\,{n})" for n in chunk)
        cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
               f"color=c=black@0.0:s={W}x{H}:r={FPS}:d={duration + 1:.3f},format=rgba",
               "-vf", f"select='{select}',ass='{escaped}':alpha=1,alphaextract",
               "-fps_mode", "passthrough", "-f", "rawvideo", "-pix_fmt", "gray", "-"]
        data = (runner or _run_bytes)(cmd)
        size = W * H
        if len(data) < size * len(chunk):
            raise FitError(f"subtitle measuring returned {len(data) // size} of {len(chunk)} frames")
        for k, n in enumerate(chunk):
            out[n] = alpha_bbox(data[k * size:(k + 1) * size])
    return out


def _run_bytes(cmd: list[str]) -> bytes:
    done = subprocess.run(cmd, capture_output=True)
    if done.returncode != 0:
        raise FitError("subtitle measuring failed: " + done.stderr.decode("utf-8", "replace")[-400:])
    return done.stdout


# ---------------------------------------------------------------- the fit

def fit(ass_text: str, segments: list[dict[str, Any]], work_dir: Path, zones: dict[str, tuple[float, float, float, float]],
        zone_names: dict[str, str], faces_for: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
        runner: Callable | None = None) -> dict[str, Any]:
    """Measure, move and shrink the subtitles of `ass_text`.

    segments: approved subtitles on the output timeline [{start, end, text}] (look.preview_segments).
    faces_for(segment) -> {"status": ok|no_face_found|unavailable|skipped, "faces": [canvas boxes, padded], "reason"}.
    Returns {"ass", "subtitles": [...], "issues": [...], "notes": [...], "face_status"}."""
    lines, styles, events = parse(ass_text)
    zb = zone_boxes(zones)
    groups = group_events(events, segments)
    samples = [sample_frames(events, g) for g in groups]
    duration = max((ev["end"] for ev in events), default=0.0)
    face_info = [faces_for(seg) if faces_for else {"status": "unavailable", "reason": "no face check", "faces": []}
                 for seg in segments]
    state = [{"k": 1.0, "dy": 0.0, "anchor": None} for _ in segments]
    boxes: list[Box | None] = [None] * len(segments)
    ass_path = work_dir / "captions-fit.ass"

    def build() -> str:
        out = list(lines)
        for j, g in enumerate(groups):
            st = state[j]
            if abs(st["k"] - 1) < 1e-6 and abs(st["dy"]) < 0.5:
                continue
            for i in g:
                ev = events[i]
                out[ev["line"]] = adjust_event(ev, styles.get(ev["style"], {"size": 60, "align": 2, "margin_v": 0}),
                                               st["k"], st["dy"], st["anchor"])
        return "\n".join(out) + "\n"

    def measure(which: list[int]) -> None:
        ass_path.write_text(build(), encoding="utf-8")
        frames = sorted({n for j in which for n in samples[j]})
        found = render_boxes(ass_path, frames, duration, runner) if frames else {}
        for j in which:
            boxes[j] = union([found.get(n) for n in samples[j]])

    todo = list(range(len(segments)))
    measure(todo)
    base_boxes = list(boxes)
    for _ in range(MAX_PASSES):
        changed = []
        for j in todo:
            box, st = boxes[j], state[j]
            if box is None:
                continue
            faces = face_info[j].get("faces", []) if face_info[j].get("status") == "ok" else []
            problems = frame_problems(box, zb, zone_names)
            wide = box["x"] < FRAME_PAD or box["x"] + box["w"] > W - FRAME_PAD
            dy = None if wide else (bring_into_band(box, zb) if problems else 0.0)
            if dy is not None:
                moved = {**box, "y": box["y"] + dy}
                extra = choose_shift(moved, faces, zb)
                if extra is None:
                    dy = None
                else:
                    dy += extra
            if dy is not None and abs(dy) < 0.5 and not problems:
                continue
            if dy is not None and abs(dy) >= 0.5:
                st["dy"] += dy
                changed.append(j)
                continue
            smaller = [s for s in SHRINK_STEPS if s < st["k"] - 1e-6]
            if smaller:
                base = base_boxes[j] or box
                st["anchor"] = st["anchor"] or {"x": base["x"], "y": base["y"], "w": base["w"], "h": base["h"]}
                st["k"] = smaller[0]
                changed.append(j)
        if not changed:
            break
        measure(changed)
        todo = changed

    # final check of everything on the fitted file
    measure(list(range(len(segments))))
    report, issues, notes = [], [], []
    for j, seg in enumerate(segments):
        box, st, fi = boxes[j], state[j], face_info[j]
        faces = fi.get("faces", []) if fi.get("status") == "ok" else []
        problems = frame_problems(box, zb, zone_names) if box else []
        if box and face_hits(box, faces):
            problems.append("накриває обличчя")
        label = f"{seg['start']:.2f}–{seg['end']:.2f} с «{_short(seg.get('text', ''))}»"
        for p in problems:
            issues.append(f"Субтитр {label}: {p}")
        if fi.get("status") in ("unavailable", "skipped"):
            notes.append(f"Субтитр {label}: обличчя не перевірено ({fi.get('reason', '')}) — перевір очима")
        at = samples[j][-1] / FPS if samples[j] else (seg["start"] + seg["end"]) / 2
        report.append({"start": seg["start"], "end": seg["end"], "text": seg.get("text", ""), "at": round(at, 3),
                       "faces": [{k: round(f[k]) for k in ("x", "y", "w", "h")} for f in faces],
                       "scale": st["k"], "shift_px": round(st["dy"]), "box": {k: round(v) for k, v in box.items()} if box else None,
                       "face": fi.get("status"), "problems": problems})
    statuses = {fi.get("status") for fi in face_info}
    return {"ass": build(), "subtitles": report, "issues": issues, "notes": notes,
            "face_status": "ok" if statuses <= {"ok", "no_face_found", "skipped"} and "ok" in statuses
            else ("unavailable" if "unavailable" in statuses else "no_face_found")}


SHEET_COLS = 3
SHEET_TILE = (360, 640)
SHEET_MAX = 60


def contact_sheet(video: Path, result: dict[str, Any], out_png: Path, font_file: str, zones: dict[str, tuple[float, float, float, float]],
                  runner: Callable | None = None) -> dict[str, Any]:
    """One frame of the rendered reel per subtitle (the moment it was measured), in a grid for a check by eye:
    Instagram zones shaded red, the measured subtitle box orange, padded face boxes green, a red frame and «!»
    on a subtitle that still has a problem. Drawn with FFmpeg only."""
    import tempfile
    subs = result["subtitles"][:SHEET_MAX]
    if not subs:
        raise FitError("no subtitles to put on the sheet")
    run = runner or _run_bytes
    font = str(font_file).replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")
    tw, th = SHEET_TILE
    with tempfile.TemporaryDirectory(prefix="subtitle-sheet-") as tmp:
        for n, sub in enumerate(subs, start=1):
            draw = []
            for (x, y, w, h) in zones.values():
                draw.append(f"drawbox=x={round(x * W)}:y={round(y * H)}:w={round(w * W)}:h={round(h * H)}:color=red@0.28:t=fill")
            for f in sub.get("faces", []):
                draw.append(f"drawbox=x={f['x']}:y={f['y']}:w={f['w']}:h={f['h']}:color=0x50DC50:t=10")
            if sub.get("box"):
                b = sub["box"]
                draw.append(f"drawbox=x={b['x']}:y={b['y']}:w={b['w']}:h={b['h']}:color=0xFFA028:t=8")
            bad = bool(sub.get("problems"))
            if bad:
                draw.append("drawbox=x=0:y=0:w=iw:h=ih:color=red:t=36")
            label = f"{n}  {sub['start']:.2f} с" + ("  !" if bad else "") + ("  обличчя не перевірено" if sub.get("face") in ("unavailable", "skipped") else "")
            label = label.replace("\\", "").replace("'", "").replace(":", "\\:").replace("%", "\\%")
            draw.append(f"drawtext=fontfile='{font}':text='{label}':fontsize=54:fontcolor=white:box=1:boxcolor=black@0.65:"
                        f"boxborderw=12:x=40:y={round(0.11 * H) + 30}")
            draw.append(f"scale={tw}:{th}")
            run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{sub['at']:.3f}", "-i", str(video),
                 "-frames:v", "1", "-vf", ",".join(draw), str(Path(tmp) / f"t-{n:03d}.png")])
        rows = -(-len(subs) // SHEET_COLS)
        out_png.parent.mkdir(parents=True, exist_ok=True)
        run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-framerate", "1", "-i", str(Path(tmp) / "t-%03d.png"),
             "-vf", f"tile={SHEET_COLS}x{rows}:padding=8:color=0x202020", "-frames:v", "1", "-update", "1", str(out_png)])
    if not out_png.is_file():
        raise FitError("the subtitle sheet was not written")
    return {"file": str(out_png), "tiles": len(subs), "skipped": max(0, len(result["subtitles"]) - SHEET_MAX)}


def summary_lines(result: dict[str, Any]) -> list[str]:
    """Short lines for the render log and the chat."""
    subs = result["subtitles"]
    shrunk = [s for s in subs if s["scale"] < 1]
    moved = [s for s in subs if s["shift_px"]]
    out = [f"Subtitle fit: {len(subs)} subtitle(s) measured as drawn; {len(moved)} moved, {len(shrunk)} drawn smaller; "
           f"face check: {result['face_status']}"]
    for s in subs:
        if s["scale"] < 1 or s["shift_px"]:
            what = []
            if s["shift_px"]:
                what.append(("вище" if s["shift_px"] < 0 else "нижче") + f" на {abs(s['shift_px'])} px")
            if s["scale"] < 1:
                what.append(f"розмір {round(s['scale'] * 100)} %")
            out.append(f"  {s['start']:.2f}–{s['end']:.2f} с «{_short(s['text'])}»: " + ", ".join(what))
    return out


def _short(text: str, n: int = 40) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[: n - 1] + "…"
