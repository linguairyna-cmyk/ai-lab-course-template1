#!/usr/bin/env python3
"""AI LAB animated graphics (M8) on Remotion: words, marker, counter, chart, cards, and in 3D (three.js):
glass (glass text), orbit (cards circling the speaker), phone (phone mockup with the person's own screenshot).

The edit plan lists them in output time:
    "graphics": [{"type": "counter", "start": 3.0, "end": 5.5, "position": "center",
                  "params": {"from": 0, "to": 120, "suffix": "+", "label": "учнів цього року"},
                  "style": {"font": "Montserrat", "accent": "#FFC83D"}}]
Each item is checked here, rendered once by VIDEO-EDITING-TOOLKIT/motion-remotion (Node + Remotion) into a
transparent ProRes 4444 clip, cached by the hash of its spec, and laid over the reel by video_toolkit.py render
under titles and subtitles. Numbers and words come only from the person: nothing is invented here.

    python3 motion_graphics.py check  --plan edit_plan.json
    python3 motion_graphics.py sample --plan edit_plan.json --out-dir job/graphics   (clips only, to show in chat)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "motion-remotion"
FONT_LIBRARY = ROOT / "fonts" / "font-library.json"
TYPES = ("words", "marker", "counter", "chart", "cards", "glass", "orbit", "phone")
THREE_D = ("glass", "orbit", "phone")
IMAGE_TYPES = (".png", ".jpg", ".jpeg", ".webp")
PHONE_FRAMES = ("silver", "deep_blue", "orange", "black")   # frame colours of the modern-phone mockup
POSITIONS = ("top", "center", "bottom")
NAMES = {"words": "Слова по черзі", "marker": "Маркер", "counter": "Лічильник", "chart": "Графік", "cards": "Картки",
         "glass": "Скляний текст", "orbit": "Орбіта", "phone": "Мокап телефона"}
MIN_S, MAX_S = 1.0, 8.0
DEFAULT_STYLE = {"font": "Montserrat", "weight": 800, "text_color": "#FFFFFF", "accent": "#FFC83D", "plate": None}
COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")


class GraphicsError(Exception):
    pass


def _text(value: Any, label: str, limit: int, required: bool = True) -> str:
    if value is None and not required:
        return ""
    if not isinstance(value, str) or (required and not value.strip()):
        raise GraphicsError(f"{label} must be text")
    if len(value) > limit:
        raise GraphicsError(f"{label} is longer than {limit} characters")
    return value.strip()


def _number(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise GraphicsError(f"{label} must be a number")
    return value


def font_families() -> set[str]:
    data = json.loads(FONT_LIBRARY.read_text(encoding="utf-8"))
    items = data if isinstance(data, list) else data.get("fonts", [])
    return {item["family"] for item in items if isinstance(item, dict) and item.get("family")}


ORBIT_PATH = {"width": ("narrow", "medium", "wide"), "speed": ("slow", "normal", "fast"), "direction": ("left", "right")}


def check_orbit_path(path: Any, label: str) -> dict[str, Any]:
    """Orbit trajectory: tilt -45..45° (look down on / up at the ring), roll -45..45° (diagonal ring),
    width narrow|medium|wide, speed slow|normal|fast, direction left|right."""
    if not isinstance(path, dict) or set(path) - {"tilt", "roll", *ORBIT_PATH}:
        raise GraphicsError(f"{label}: path takes tilt, roll, width, speed, direction")
    out: dict[str, Any] = {}
    for key in ("tilt", "roll"):
        if key in path:
            value = _number(path[key], f"{label} path.{key}")
            if not -45 <= value <= 45:
                raise GraphicsError(f"{label}: path.{key} must be -45..45 degrees")
            out[key] = value
    for key, allowed in ORBIT_PATH.items():
        if key in path:
            if path[key] not in allowed:
                raise GraphicsError(f"{label}: path.{key} must be one of {', '.join(allowed)}")
            out[key] = path[key]
    return out


def _picture(value: Any, label: str) -> str:
    image = Path(_text(value, f"{label} image", 500)).expanduser()
    if image.suffix.lower() not in IMAGE_TYPES or not image.is_file():
        raise GraphicsError(f"{label}: image must be the person's own picture file (png, jpg, webp)")
    return str(image.resolve())


def check_params(kind: str, p: Any, label: str) -> dict[str, Any]:
    if not isinstance(p, dict):
        raise GraphicsError(f"{label}: params must be an object")
    allowed = {"words": {"text", "accent_word"}, "marker": {"text"}, "counter": {"from", "to", "prefix", "suffix", "label"},
               "chart": {"values", "labels", "title"}, "cards": {"items"}, "glass": {"text"}, "orbit": {"items", "path"},
               "phone": {"image", "frame"}}[kind]
    extra = set(p) - allowed
    if extra:
        raise GraphicsError(f"{label}: unknown params {sorted(extra)}")
    if kind == "words":
        text = _text(p.get("text"), f"{label} text", 60)
        out = {"text": text}
        if p.get("accent_word"):
            word = _text(p["accent_word"], f"{label} accent_word", 20)
            if word.lower() not in [w.strip(".,!?:;«»\"").lower() for w in text.split()]:
                raise GraphicsError(f"{label}: accent_word must be one of the words of the text")
            out["accent_word"] = word
        return out
    if kind == "marker":
        return {"text": _text(p.get("text"), f"{label} text", 32)}
    if kind == "counter":
        a, b = _number(p.get("from"), f"{label} from"), _number(p.get("to"), f"{label} to")
        if a == b or max(abs(a), abs(b)) > 10_000_000:
            raise GraphicsError(f"{label}: from and to must differ and stay below 10 000 000")
        return {"from": a, "to": b, "prefix": _text(p.get("prefix", ""), f"{label} prefix", 3, False),
                "suffix": _text(p.get("suffix", ""), f"{label} suffix", 6, False),
                "label": _text(p.get("label", ""), f"{label} label", 24, False)}
    if kind == "chart":
        values, labels = p.get("values"), p.get("labels")
        if not isinstance(values, list) or not 2 <= len(values) <= 6:
            raise GraphicsError(f"{label}: values must be 2–6 numbers")
        values = [_number(v, f"{label} value") for v in values]
        if any(v < 0 for v in values):
            raise GraphicsError(f"{label}: values must not be negative")
        if not isinstance(labels, list) or len(labels) != len(values):
            raise GraphicsError(f"{label}: labels must match values one to one")
        return {"values": values, "labels": [_text(x, f"{label} label", 10) for x in labels],
                "title": _text(p.get("title", ""), f"{label} title", 24, False)}
    if kind == "glass":
        text = _text(p.get("text"), f"{label} text", 16)
        if "\n" in text:
            raise GraphicsError(f"{label}: glass text is one line")
        return {"text": text}
    if kind == "orbit":
        items = p.get("items")
        if not isinstance(items, list) or not 3 <= len(items) <= 6:
            raise GraphicsError(f"{label}: items must be 3–6 short texts")
        out = []
        for x in items:   # a short text, or the person's own photo with an optional short caption
            if isinstance(x, dict):
                if set(x) - {"image", "text"}:
                    raise GraphicsError(f"{label}: an orbit photo takes image and text only")
                out.append({"image": _picture(x.get("image"), label),
                            "text": _text(x.get("text", ""), f"{label} item", 14, False)})
            else:
                out.append(_text(x, f"{label} item", 14))
        result: dict[str, Any] = {"items": out}
        if p.get("path") is not None:
            result["path"] = check_orbit_path(p["path"], label)
        return result
    if kind == "phone":
        image = _picture(p.get("image"), label)
        frame = p.get("frame", "silver")
        if frame not in PHONE_FRAMES:
            raise GraphicsError(f"{label}: frame must be one of {', '.join(PHONE_FRAMES)}")
        return {"image": image, "frame": frame}
    items = p.get("items")
    if not isinstance(items, list) or not 2 <= len(items) <= 4:
        raise GraphicsError(f"{label}: items must be 2–4 short texts")
    return {"items": [_text(x, f"{label} item", 28) for x in items]}


def check_style(style: Any, label: str, families: set[str]) -> dict[str, Any]:
    style = style or {}
    if not isinstance(style, dict) or set(style) - set(DEFAULT_STYLE):
        raise GraphicsError(f"{label}: style takes only {sorted(DEFAULT_STYLE)}")
    out = {**DEFAULT_STYLE, **style}
    if out["font"] not in families:
        raise GraphicsError(f"{label}: font «{out['font']}» is not in the AI LAB font library")
    if out["weight"] not in (400, 500, 600, 700, 800, 900):
        raise GraphicsError(f"{label}: weight must be 400–900 in steps of 100")
    for key in ("text_color", "accent") + (("plate",) if out["plate"] is not None else ()):
        if not isinstance(out[key], str) or not COLOR.match(out[key]):
            raise GraphicsError(f"{label}: {key} must be a colour like #FFC83D")
    return out


def validate(graphics: Any, output_duration: float, fps: int = 30) -> list[dict[str, Any]]:
    if graphics in (None, []):
        return []
    if not isinstance(graphics, list):
        raise GraphicsError("graphics must be a list")
    families = font_families()
    checked = []
    for index, item in enumerate(graphics, start=1):
        label = f"Graphic {index}"
        if not isinstance(item, dict) or set(item) - {"type", "start", "end", "position", "params", "style", "behind_person"}:
            raise GraphicsError(f"{label}: takes type, start, end, position, params, style, behind_person")
        if not isinstance(item.get("behind_person", False), bool):
            raise GraphicsError(f"{label}: behind_person must be true or false")
        kind = item.get("type")
        if kind not in TYPES:
            raise GraphicsError(f"{label}: type must be one of {', '.join(TYPES)}")
        start, end = _number(item.get("start"), f"{label} start"), _number(item.get("end"), f"{label} end")
        if start < 0 or end > output_duration + 1e-6 or not MIN_S <= end - start <= MAX_S:
            raise GraphicsError(f"{label}: must lie inside the video and last {MIN_S:g}–{MAX_S:g} s")
        position = item.get("position", "center")
        if position not in POSITIONS:
            raise GraphicsError(f"{label}: position must be top, center or bottom")
        for other in checked:
            if start < other["end"] and other["start"] < end:
                raise GraphicsError(f"{label} overlaps graphic at {other['start']:.2f}s; one at a time")
        checked.append({"type": kind, "start": float(start), "end": float(end), "position": position,
                        "params": check_params(kind, item.get("params"), label),
                        "style": check_style(item.get("style"), label, families), "fps": fps,
                        "behind_person": bool(item.get("behind_person", False))})
    return checked


def layers(item: dict[str, Any]) -> tuple[str, ...]:
    """Clips one graphic needs: an orbit is two (cards behind the speaker, then cards in front of them)."""
    return ("back", "front") if item["type"] == "orbit" else ("main",)


def needs_person(item: dict[str, Any]) -> bool:
    return item["behind_person"] or item["type"] == "orbit"


def _image_data(path: str, size: tuple[int, int] = (600, 1300)) -> str:
    """The person's picture as a small JPEG data URL, cropped to `size` (default: the phone screen)."""
    w, h = size
    result = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-vf",
                             f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}", "-frames:v", "1",
                             "-q:v", "3", "-f", "image2pipe", "-vcodec", "mjpeg", "-"], capture_output=True)
    if result.returncode != 0 or not result.stdout:
        raise GraphicsError(f"cannot read the picture {Path(path).name}")
    import base64
    return "data:image/jpeg;base64," + base64.b64encode(result.stdout).decode()


def props(item: dict[str, Any], layer: str = "main") -> dict[str, Any]:
    params = dict(item["params"])
    if item["type"] == "glass":
        try:
            import glyph_outlines
        except ImportError:
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            import glyph_outlines
        try:
            params["font_json"] = glyph_outlines.typeface(item["style"]["font"], item["style"]["weight"], params["text"])
        except (ImportError, ValueError) as exc:
            raise GraphicsError(f"glass text: {exc}") from exc
    if item["type"] == "phone":
        params["image_data"] = _image_data(params.pop("image"))
    if item["type"] == "orbit":
        params["items"] = [{"image_data": _image_data(x["image"], (400, 400)), "text": x["text"]} if isinstance(x, dict) else x
                           for x in params["items"]]
    return {"type": item["type"], "params": params, "style": item["style"], "position": item["position"],
            "seconds": round(item["end"] - item["start"], 3), "fps": item["fps"], "layer": layer}


def package_version() -> str:
    h = hashlib.sha256()
    for path in (PACKAGE / "package-lock.json", PACKAGE / "render.mjs", *sorted((PACKAGE / "src").glob("*.jsx"))):
        h.update(path.read_bytes())
    return h.hexdigest()[:16]


def ready() -> str | None:
    """None when graphics can be rendered here, else what is missing (said to the person in plain words)."""
    if shutil.which("node") is None:
        return "Node.js is not installed"
    if not (PACKAGE / "node_modules" / "@remotion" / "renderer").is_dir():
        return f"Remotion is not installed: run `npm ci` in {PACKAGE}"
    return None


def render_clips(checked: list[dict[str, Any]], cache_dir: Path) -> list[Path]:
    """Render each graphic (or reuse the cached clip) and return the clip paths in order."""
    if not checked:
        return []
    problem = ready()
    if problem:
        raise GraphicsError(problem)
    cache_dir.mkdir(parents=True, exist_ok=True)
    version = package_version()
    paths, todo = [], []
    for item in checked:
        for layer in layers(item):
            spec = props(item, layer)
            key = hashlib.sha256(json.dumps([version, spec], sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:24]
            path = cache_dir / f"graphic-{item['type']}-{key}.mov"
            if not path.is_file() and path not in paths:   # the same graphic twice is rendered once
                todo.append({"props": spec, "out": str(path.with_suffix(".tmp.mov"))})
            paths.append(path)
    if todo:
        job = cache_dir / "remotion-job.json"
        job.write_text(json.dumps({"items": todo}, ensure_ascii=False), encoding="utf-8")
        result = subprocess.run(["node", str(PACKAGE / "render.mjs"), str(job)], cwd=PACKAGE, capture_output=True, text=True)
        if result.returncode != 0:
            tail = "\n".join(line for line in result.stderr.splitlines() if "emory" not in line)[-1500:]
            raise GraphicsError(f"Remotion render failed:\n{tail}")
        for entry in todo:
            Path(entry["out"]).replace(entry["out"].replace(".tmp.mov", ".mov"))
    return paths


def overlay_parts(checked: list[dict[str, Any]], first_input: int, video_label: str,
                  person_label: str | None = None) -> tuple[list[str], str]:
    """Filter parts that lay each clip over [video_label] from its start; returns (parts, new label).

    Clip inputs follow in the order of render_clips (an orbit has two). With person_label (the speaker cut out of the
    same frames: video + matte through alphamerge), the person is laid back on top during every behind_person
    graphic and every orbit, so the graphic sits between the room and the speaker; an orbit's front cards go on
    top of the speaker after that."""
    parts = []
    users = [g for g in checked if needs_person(g)]
    if users and person_label is None:
        raise GraphicsError("graphics behind the person (and orbit) need the person matte of this source")
    if len(users) > 1:
        parts.append(f"[{person_label}]split={len(users)}" + "".join(f"[gperson{i}]" for i in range(len(users))))
    index, used = first_input, 0
    for n, item in enumerate(checked):
        for layer in layers(item):
            if layer == "front":   # the speaker goes over the back cards, the front cards over the speaker
                person = person_label if len(users) == 1 else f"gperson{used}"
                used += 1
                parts.append(f"[{video_label}][{person}]overlay=0:0:enable='between(t,{item['start']:.3f},{item['end']:.3f})'"
                             f"[vgfxp{n}]")
                video_label = f"vgfxp{n}"
            clip, out = f"gfx{n}{layer}", f"vgfx{n}{layer}"
            if item["start"] < 0:   # a chunk of a chunked render that starts inside this graphic: skip what is before it
                parts.append(f"[{index}:v]format=yuva420p,trim=start={-item['start']:.4f},setpts=PTS-STARTPTS[{clip}]")
            else:
                parts.append(f"[{index}:v]format=yuva420p,setpts=PTS-STARTPTS+{item['start']:.3f}/TB[{clip}]")
            parts.append(f"[{video_label}][{clip}]overlay=0:0:eof_action=pass[{out}]")
            video_label, index = out, index + 1
        if item["behind_person"] and item["type"] != "orbit":
            person = person_label if len(users) == 1 else f"gperson{used}"
            used += 1
            parts.append(f"[{video_label}][{person}]overlay=0:0:enable='between(t,{item['start']:.3f},{item['end']:.3f})'"
                         f"[vgfxp{n}]")
            video_label = f"vgfxp{n}"
    return parts, video_label


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("check", "sample"):
        cmd = sub.add_parser(name)
        cmd.add_argument("--plan", required=True)
        cmd.add_argument("--duration", type=float, default=600.0, help="output duration (default: no limit check)")
        if name == "sample":
            cmd.add_argument("--out-dir", required=True)
    args = parser.parse_args()
    plan = json.loads(Path(args.plan).read_text(encoding="utf-8"))
    try:
        checked = validate(plan.get("graphics", []), args.duration, int(plan.get("fps", 30)))
        if args.command == "check":
            for item in checked:
                print(f"OK {NAMES[item['type']]} {item['start']:.2f}–{item['end']:.2f}s")
            problem = ready()
            print("Remotion: ready" if problem is None else f"Remotion: {problem}")
            return 0
        for path in render_clips(checked, Path(args.out_dir)):
            print(f"Clip: {path}")
    except GraphicsError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
