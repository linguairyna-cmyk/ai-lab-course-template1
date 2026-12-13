"""Reel without a voice («Ролик без голосу»): photos and video pieces, on-screen text, no speech.

The person sees the plan as a table on the review page («Таблиця ролика без голосу»): what is shown,
the text on screen, how many seconds, which transition. The on-screen text plays the role subtitles play in a
spoken reel, so the same Hard Render Lock applies: nothing is rendered until the person approved exactly this
table. Any change to a row (text, seconds, picture, part, transition) changes the table key and needs a new
approval.

Plan (JSON):
  {"fps": 30, "rows": [
     {"file": "job/silent/photo1.jpg", "seconds": 2.5, "text": "5 фраз…", "transition": null, "motion": "push_in"},
     {"file": "job/silent/clip1.mp4", "clip_in": 2.0, "seconds": 3, "text": "Can I get a flat white?",
      "transition": "crossfade"}]}
  - photo rows get a slow camera push-in by default (motion "push_in" | "none"), so the picture keeps moving;
  - video rows play from clip_in, muted;
  - "transition" is the transition INTO this row (names from voiceover_assembly.TRANSITIONS, null = hard cut);
  - text is drawn in the lower free zone (last line ends at y 1380 of 1920), at most 3 lines.

Commands:
  table   --plan P                         rows for the page doc state/montage (kind "silent") with the table key
  approve --plan P --page-key K --out A    record the person's approval from the page (state/montage_approval.key)
  render  --plan P --approval A --output O [--preview]
                                           render after the lock check; no audio unless --silent-track
                                           (a silent stereo track, for apps that refuse a file without sound)

Fonts and colours come from the person's design system (subtitle_presets.brand_of), never someone else's look
for someone else. Sound effects or music are never added here: only when the person asks, in the normal
Sound Design Plan.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from voiceover_assembly import (DEFAULT_TRANSITION_SECONDS, TRANSITIONS, AssemblyError,  # noqa: E402
                                _transition)

WIDTH, HEIGHT = 1080, 1920
PHOTO_EXT = {".jpg", ".jpeg", ".png", ".webp"}
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".webm", ".mkv", ".gif"}
MIN_SECONDS, MAX_SECONDS, MAX_ROWS, MAX_TOTAL = 0.8, 30.0, 60, 180.0
TEXT_BOTTOM, TEXT_SIZE, LINE_CHARS, MAX_LINES = 1380, 66, 22, 3
PUSH_IN = 0.08  # +8 % over a photo row
APPROVED = "SILENT_TABLE_APPROVED"
FONTS_DIR = Path(__file__).resolve().parents[1] / "fonts"

UA_TRANSITION = {"cut": "різка склейка", "crossfade": "перетікання", "dissolve": "розчинення",
                 "flash_white": "білий спалах", "dip_black": "через чорне", "fade_grays": "через чорно-біле",
                 "slide_left": "зсув вліво", "slide_right": "зсув вправо", "slide_up": "зсув вгору",
                 "slide_down": "зсув вниз", "smooth_left": "м'який зсув вліво", "smooth_right": "м'який зсув вправо",
                 "smooth_up": "м'який зсув вгору", "smooth_down": "м'який зсув вниз", "wipe_left": "шторка вліво",
                 "wipe_right": "шторка вправо", "wipe_up": "шторка вгору", "wipe_down": "шторка вниз",
                 "circle_open": "коло відкривається", "circle_close": "коло закривається",
                 "zoom_in": "наближення", "blur": "розмиття", "pixelize": "пікселі", "radial": "радар",
                 "squeeze": "стискання"}


class SilentReelError(ValueError):
    """Shown to the operator as is."""


def _kind(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in PHOTO_EXT:
        return "photo"
    if ext in VIDEO_EXT:
        return "video"
    raise SilentReelError(f"{path.name}: not a photo or video file ({', '.join(sorted(PHOTO_EXT | VIDEO_EXT))})")


def wrap(text: str) -> list[str]:
    """Split on-screen text into lines of at most LINE_CHARS characters, never inside a word."""
    lines: list[str] = []
    for word in text.split():
        if lines and len(lines[-1]) + 1 + len(word) <= LINE_CHARS:
            lines[-1] += " " + word
        else:
            lines.append(word)
    return lines


def _fmt(seconds: float) -> str:
    m, s = divmod(max(seconds, 0.0), 60)
    return f"{int(m)}:{s:04.1f}".replace(".0", "") if s % 1 else f"{int(m)}:{int(s):02d}"


def normalise(plan: dict[str, Any], *, probe=None, base: Path | None = None) -> dict[str, Any]:
    """Check the plan and place every row on the timeline. probe(path) -> {"duration_seconds": float} for videos."""
    rows = plan.get("rows")
    if not isinstance(rows, list) or not rows:
        raise SilentReelError("the plan has no rows")
    if len(rows) > MAX_ROWS:
        raise SilentReelError(f"at most {MAX_ROWS} rows")
    fps = int(plan.get("fps", 30))
    if fps not in (24, 25, 30, 50, 60):
        raise SilentReelError("fps must be 24, 25, 30, 50 or 60")
    out, start = [], 0.0
    for i, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            raise SilentReelError(f"row {i} is not an object")
        label = f"row {i}"
        path = Path(str(row.get("file", "")))
        if base and not path.is_absolute():
            path = base / path
        kind = _kind(path)
        try:
            seconds = float(row.get("seconds"))
        except (TypeError, ValueError):
            raise SilentReelError(f"{label}: seconds must be a number") from None
        if not MIN_SECONDS <= seconds <= MAX_SECONDS:
            raise SilentReelError(f"{label}: seconds must be between {MIN_SECONDS} and {MAX_SECONDS}")
        text = " ".join(str(row.get("text") or "").split())
        lines = wrap(text)
        if len(lines) > MAX_LINES:
            raise SilentReelError(f"{label}: the text needs {len(lines)} lines on screen; at most {MAX_LINES} "
                                  f"(about {LINE_CHARS * MAX_LINES} characters). Shorten it or split the row")
        if any(len(line) > LINE_CHARS + 6 for line in lines):
            raise SilentReelError(f"{label}: a word is too long for one line on screen")
        try:
            transition = _transition(row.get("transition") if i > 1 else None, label + " transition")
        except AssemblyError as e:
            raise SilentReelError(str(e)) from None
        motion = row.get("motion", "push_in" if kind == "photo" else "none")
        if motion not in ("push_in", "none"):
            raise SilentReelError(f"{label}: motion must be push_in or none")
        clip_in = 0.0
        entry = {"n": i, "file": str(path), "kind": kind, "seconds": round(seconds, 3), "text": text,
                 "lines": lines, "transition": transition, "motion": motion, "start": round(start, 3),
                 "end": round(start + seconds, 3)}
        if kind == "video":
            try:
                clip_in = float(row.get("clip_in", 0.0))
            except (TypeError, ValueError):
                raise SilentReelError(f"{label}: clip_in must be a number") from None
            if clip_in < 0:
                raise SilentReelError(f"{label}: clip_in must not be negative")
            entry["clip_in"] = round(clip_in, 3)
            if probe:
                entry["clip_duration"] = float(probe(path)["duration_seconds"])
        out.append(entry)
        start += seconds
    if start > MAX_TOTAL:
        raise SilentReelError(f"the reel would be {start:.1f} s; at most {MAX_TOTAL:.0f} s")
    for i, entry in enumerate(out):  # a transition is centred on the boundary: each side lends half
        d_in = entry["transition"]["duration"]
        d_out = out[i + 1]["transition"]["duration"] if i + 1 < len(out) else 0.0
        for d in (d_in, d_out):
            if d > entry["seconds"] / 2 + 1e-9:
                raise SilentReelError(f"row {entry['n']}: a {d:.2f} s transition is longer than half of the row")
        if entry["kind"] == "video":
            if entry["clip_in"] - d_in / 2 < -1e-6:
                raise SilentReelError(f"row {entry['n']}: the transition needs {d_in / 2:.2f} s of the clip before "
                                      f"its start; start the piece at {d_in / 2:.2f} s or later")
            need = entry["clip_in"] + entry["seconds"] + d_out / 2
            if "clip_duration" in entry and need > entry["clip_duration"] + 0.05:
                raise SilentReelError(f"row {entry['n']}: the clip is {entry['clip_duration']:.1f} s long, "
                                      f"the row needs it up to {need:.1f} s")
    return {"fps": fps, "rows": out, "duration": round(start, 3)}


def table_key(norm: dict[str, Any]) -> str:
    """Key of what the person sees and approves: picture, part, text, seconds, transition of every row."""
    seen = [{"file": Path(r["file"]).name, "clip_in": r.get("clip_in"), "text": r["text"], "seconds": r["seconds"],
             "transition": r["transition"], "motion": r["motion"]} for r in norm["rows"]]
    return hashlib.sha256(json.dumps(seen, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]


def page_table(norm: dict[str, Any], media_labels: dict[str, str] | None = None) -> dict[str, Any]:
    """The doc state/montage for the review page (kind "silent")."""
    labels, counters, rows = dict(media_labels or {}), {"photo": 0, "video": 0}, []
    for r in norm["rows"]:
        if r["file"] not in labels:
            counters[r["kind"]] += 1
            labels[r["file"]] = ("фото " if r["kind"] == "photo" else "відео ") + str(counters[r["kind"]])
        row = {"n": r["n"], "media": labels[r["file"]], "text": r["text"], "seconds": r["seconds"],
               "transition": UA_TRANSITION[r["transition"]["type"]]}
        if r["kind"] == "video":
            row["part"] = f"{_fmt(r['clip_in'])}–{_fmt(r['clip_in'] + r['seconds'])}"
        rows.append(row)
    return {"key": table_key(norm), "kind": "silent", "status": "proposed", "rows": rows}


def approval_record(norm: dict[str, Any], page_key: str, *, via: str = "page") -> dict[str, Any]:
    key = table_key(norm)
    if page_key != key:
        raise SilentReelError("the approved table is not the current one (key differs): show the current table "
                              "on the page and ask for approval again")
    return {"status": APPROVED, "table_key": key, "approved_via": via,
            "approved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "rows": len(norm["rows"]), "duration": norm["duration"]}


def check_lock(norm: dict[str, Any], approval: dict[str, Any]) -> None:
    """Hard Render Lock for a reel without a voice: exactly this table must be approved."""
    if approval.get("status") != APPROVED:
        raise SilentReelError("render lock: the table is not approved")
    if approval.get("table_key") != table_key(norm):
        raise SilentReelError("render lock: the table changed after approval; ask for approval again")


def _ass_colour(hex_value: str, alpha: int = 0) -> str:
    r, g, b = hex_value[1:3], hex_value[3:5], hex_value[5:7]
    return f"&H{alpha:02X}{b}{g}{r}".upper()


def ass_document(norm: dict[str, Any], brand: dict[str, str]) -> str:
    """On-screen text: white, bold, on a soft dark plate, centred in the lower free zone."""
    font = brand.get("font") or "Montserrat"
    head = ("[Script Info]\nScriptType: v4.00+\nPlayResX: %d\nPlayResY: %d\nWrapStyle: 2\nScaledBorderAndShadow: yes\n\n"
            "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
            "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
            "Alignment, MarginL, MarginR, MarginV, Encoding\n"
            "Style: T,%s,%d,&H00FFFFFF,&H00FFFFFF,&H64000000,&H64000000,-1,0,0,0,100,100,0,0,3,14,0,2,80,80,%d,1\n\n"
            "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
            % (WIDTH, HEIGHT, font, TEXT_SIZE, HEIGHT - TEXT_BOTTOM))

    def ts(t: float) -> str:
        cs = int(round(t * 100))
        return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"
    events = []
    for r in norm["rows"]:
        if not r["lines"]:
            continue
        body = r"\N".join(line.replace("{", "(").replace("}", ")").replace("\\", "/") for line in r["lines"])
        events.append(f"Dialogue: 0,{ts(r['start'])},{ts(r['end'])},T,,0,0,0,,{{\\fad(150,150)}}{body}")
    return head + "\n".join(events) + "\n"


def build_command(norm: dict[str, Any], ass_path: Path, output: Path, *, preview: bool = False,
                  silent_track: bool = False) -> list[str]:
    fps, rows, parts, inputs, labels = norm["fps"], norm["rows"], [], [], []
    for i, r in enumerate(rows):
        d_in = r["transition"]["duration"]
        d_out = rows[i + 1]["transition"]["duration"] if i + 1 < len(rows) else 0.0
        length = r["seconds"] + d_in / 2 + d_out / 2
        fit = f"scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=increase,crop={WIDTH}:{HEIGHT},setsar=1"
        if r["kind"] == "photo":
            inputs += ["-loop", "1", "-framerate", str(fps), "-t", f"{length:.3f}", "-i", r["file"]]
            if r["motion"] == "push_in":
                frames = max(1, math.ceil(length * fps))
                move = (f",scale={WIDTH * 2}:{HEIGHT * 2},zoompan=z='1+{PUSH_IN}*on/{frames}':d=1:"
                        f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={WIDTH}x{HEIGHT}:fps={fps}")
            else:
                move = ""
            parts.append(f"[{i}:v]{fit}{move},fps={fps},trim=duration={length:.3f},setpts=PTS-STARTPTS,"
                         f"format=yuv420p[v{i}]")
        else:
            inputs += ["-i", r["file"]]
            v_start = r["clip_in"] - d_in / 2
            parts.append(f"[{i}:v]trim=start={v_start:.3f}:duration={length:.3f},setpts=PTS-STARTPTS,{fit},"
                         f"fps={fps},format=yuv420p[v{i}]")
        labels.append(f"[v{i}]")
    current = labels[0]
    if len(rows) == 1:
        parts.append(f"{current}null[cat]")
    for i in range(1, len(rows)):
        t = rows[i]["transition"]
        label = "[cat]" if i == len(rows) - 1 else f"[x{i}]"
        if t["type"] == "cut":
            parts.append(f"{current}{labels[i]}concat=n=2:v=1:a=0{label}")
        else:
            offset = rows[i]["start"] - t["duration"] / 2
            parts.append(f"{current}{labels[i]}xfade=transition={TRANSITIONS[t['type']]}:duration={t['duration']:.3f}:"
                         f"offset={offset:.3f}{label}")
        current = label
    ass = str(ass_path).replace("\\", "/").replace(":", r"\:").replace("'", r"\'")
    fonts = str(FONTS_DIR).replace(":", r"\:").replace("'", r"\'")
    tail = f"[cat]subtitles=filename='{ass}':fontsdir='{fonts}'"
    if preview:
        tail += ",scale=540:960"
    parts.append(tail + "[vout]")
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *inputs]
    if silent_track:
        cmd += ["-f", "lavfi", "-t", f"{norm['duration']:.3f}", "-i", "anullsrc=r=48000:cl=stereo"]
    cmd += ["-filter_complex", ";".join(parts), "-map", "[vout]"]
    cmd += ["-map", f"{len(rows)}:a", "-c:a", "aac", "-b:a", "64k"] if silent_track else ["-an"]
    cmd += ["-t", f"{norm['duration']:.3f}", "-r", str(fps), "-c:v", "libx264", "-preset", "medium",
            "-crf", "20", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(output)]
    return cmd


def probe(path: Path) -> dict[str, Any]:
    res = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type,width,height",
                          "-of", "json", str(path)], capture_output=True, text=True, check=True)
    data = json.loads(res.stdout)
    video = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), {})
    return {"duration_seconds": float(data["format"]["duration"]), "width": video.get("width"),
            "height": video.get("height"), "has_audio": any(s.get("codec_type") == "audio" for s in data["streams"])}


def render(norm: dict[str, Any], approval: dict[str, Any], output: Path, *, preview: bool = False,
           silent_track: bool = False, brand: dict[str, str] | None = None) -> dict[str, Any]:
    check_lock(norm, approval)
    if shutil.which("ffmpeg") is None:
        raise SilentReelError("ffmpeg is not installed in this session")
    problems: list[str] = []
    if brand is None:
        from subtitle_presets import brand_of, brand_problems
        brand, problems = brand_of({}), brand_problems({})
    with tempfile.TemporaryDirectory() as tmp:
        ass_path = Path(tmp) / "text.ass"
        ass_path.write_text(ass_document(norm, brand), encoding="utf-8")
        subprocess.run(build_command(norm, ass_path, output, preview=preview, silent_track=silent_track), check=True)
    info = probe(output)
    want = (540, 960) if preview else (WIDTH, HEIGHT)
    qc = {"duration_ok": abs(info["duration_seconds"] - norm["duration"]) <= 0.1,
          "size_ok": (info["width"], info["height"]) == want,
          "audio": "silent track" if info["has_audio"] else "none"}
    return {"output": str(output), "duration": info["duration_seconds"], "planned": norm["duration"],
            "font": brand.get("font"), "font_problems": problems, "qc": qc, "qc_pass": qc["duration_ok"] and qc["size_ok"]}


def _load(path: str) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("table")
    t.add_argument("--plan", required=True)
    a = sub.add_parser("approve")
    a.add_argument("--plan", required=True)
    a.add_argument("--page-key", required=True)
    a.add_argument("--via", default="page", choices=["page", "chat"])
    a.add_argument("--out", required=True)
    r = sub.add_parser("render")
    r.add_argument("--plan", required=True)
    r.add_argument("--approval", required=True)
    r.add_argument("--output", required=True)
    r.add_argument("--preview", action="store_true")
    r.add_argument("--silent-track", action="store_true")
    args = ap.parse_args(argv)
    try:
        plan_path = Path(args.plan).resolve()
        norm = normalise(_load(args.plan), probe=probe, base=plan_path.parent)
        if args.cmd == "table":
            print(json.dumps(page_table(norm), ensure_ascii=False, indent=2))
        elif args.cmd == "approve":
            record = approval_record(norm, args.page_key, via=args.via)
            Path(args.out).write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
            print(json.dumps(record, ensure_ascii=False))
        else:
            result = render(norm, _load(args.approval), Path(args.output), preview=args.preview,
                            silent_track=args.silent_track)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0 if result["qc_pass"] else 2
    except (SilentReelError, FileNotFoundError, json.JSONDecodeError, subprocess.CalledProcessError) as e:
        print(f"ПОМИЛКА: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
