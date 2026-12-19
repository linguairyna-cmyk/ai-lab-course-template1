"""REEL AI STUDIO V2 — effects on the final (post-cut) timeline.

Effects the V2 render draws (all FFmpeg/libass, no person matte):
  checklist   «Чекліст»          V1 Motion Effects drawing (scripts/motion_effects.py), reused unchanged
  circle      «Кружечок на фоні»  the speaker in a circle on a colour background
  square      «Квадрат на фоні»   the same in a rounded square
  bg-only     «Тільки фон»        the speaker shrinks into a point, a big text stays on the background
  typewriter  «Машинка»           text typed letter by letter
  punch       «Удар»              a word or number hits the screen
  marker      «Маркер»            a highlighter sweeps behind the text
  word-swap   «Зміна слова»       one word slides out, another slides in
  font-flicker «Мерехтіння шрифтів» a big word flips between two fonts a few times, then settles
  double-word «Подвійне слово»    the same word in a second font appears below and merges into the first
  number-badge «Номер пункту»     «#1», «#2»… above the content of each point (may run under other text effects)
  negative-text «Негатив у літерах» the letters show the same video in negative colours (mask over the picture)
  product-flash «Продукт на початку» a light panel on top: the topic and 1-4 screens of the product changing every 0.5 s,
                                    the speaker below the panel
  picture-list «Список із картинками» the same panel: a numbered list grows item by item, a picture for each item beside it
  square-product «Квадрат на фоні продукту» the speaker in a rounded square over the product picture, blurred and
                                    slowly scrolling; optional code word on a plate
  cta-reminder «Тихе нагадування»   a small plate with the call to action stays while the speaker goes on talking

Edit plan, times on the final timeline (after cuts), like inserts:
  "effects": [{"type": "punch", "start": 2.0, "end": 3.2, "text": "90%", "position": "auto|top|lower"},
              {"type": "circle", "start": 5.0, "end": 7.0, "color": "#F2F2F2"}, ...]
Each effect needs the person's approval in chat (Effects Plan) before rendering; the subtitle render
lock is unchanged. Text comes only from the person's words. V1 is not modified.

Also: `suggest()` — first-pass proposals from the word-timed transcript (proposals only).
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
from pathlib import Path
from typing import Any, Callable

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent / "scripts"
CATALOG = HERE / "effects-catalog.json"

W, H = 1080, 1920
PANELED = ("product-flash", "picture-list")      # a panel on top, the speaker below it
IMAGED = PANELED + ("square-product",)           # interruptions drawn with the person's own pictures
INTERRUPTS = ("circle", "square", "bg-only", "split") + IMAGED
TEXTS = ("typewriter", "punch", "marker", "word-swap", "font-flicker", "double-word", "number-badge", "cta-reminder")
MASKED = ("negative-text",)   # drawn as a mask over the picture, not as ASS text
SUPPORTED = ("checklist",) + INTERRUPTS + TEXTS + MASKED
POSITIONS = ("auto", "top", "lower")
NAMES = {"checklist": "Чекліст", "circle": "Кружечок на фоні", "square": "Квадрат на фоні", "split": "Спліт: ви й вставка",
         "bg-only": "Тільки фон", "typewriter": "Машинка", "punch": "Удар", "marker": "Маркер",
         "word-swap": "Зміна слова", "font-flicker": "Мерехтіння шрифтів", "double-word": "Подвійне слово",
         "number-badge": "Номер пункту", "negative-text": "Негатив у літерах", "product-flash": "Продукт на початку",
         "picture-list": "Список із картинками", "square-product": "Квадрат на фоні продукту",
         "cta-reminder": "Тихе нагадування"}
HEX = re.compile(r"^#[0-9A-Fa-f]{6}$")
DEFAULT_BG = "#F2F2F2"
FADE = 0.2
SHRINK = 0.35               # «Тільки фон»: the speaker shrinks into a point
CUT_SIZE, CUT_TOP = 760, 380  # circle/square size and top y; the face area of the frame is cropped into it
FONT_TEXT, FONT_HEAVY = "Inter SemiBold", "Inter Display Black"
# Text slots (centre y). Top sits below the Reels header; lower ends above the default subtitle band.
TEXT_Y = {"top": 400, "lower": 1080}
SPLIT_IMAGES = (".jpg", ".jpeg", ".png", ".webp")
SPLIT_VIDEOS = (".mp4", ".mov", ".m4v", ".webm")
SPLIT_SHIFT = 300          # px the speaker moves aside
SPLIT_SCALE = 0.86         # the speaker, anchored to the bottom
SPLIT_CARD = (470, 700)    # the insert card
TEXT_LIMIT = {"typewriter": 28, "punch": 14, "marker": 24, "word-swap": 18, "bg-only": 24,
              "font-flicker": 14, "double-word": 14, "number-badge": 3, "negative-text": 12, "cta-reminder": 40,
              "product-flash": 40, "caption": 32, "picture-list": 28, "square-product": 14}
DURATION = {"checklist": None, "circle": (1.0, 6.0), "square": (1.0, 6.0), "bg-only": (1.2, 6.0), "split": (1.5, 6.0),
            "typewriter": (1.0, 6.0), "punch": (0.6, 4.0), "marker": (1.0, 6.0), "word-swap": (1.2, 6.0),
            "font-flicker": (0.8, 4.0), "double-word": (1.5, 5.0), "number-badge": (1.0, 20.0), "negative-text": (0.8, 5.0),
            "product-flash": (1.0, 6.0), "picture-list": None, "square-product": (1.5, 8.0), "cta-reminder": (1.0, 8.0)}
FONT_ALT = "Oswald"           # default second font (AI LAB font library); the person's own fonts go in font / font2
FONT_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ]{1,39}$")
FLICKER = 0.1                 # «Мерехтіння шрифтів»: each flip, s (3 flips, then the main font stays)
BADGE_Y, BADGE_SIZE = 285, 80  # «Номер пункту»: below the Reels header
BADGE_PATTERN = re.compile(r"^#?\d{1,2}$")
UNDER_BADGE = 110             # top-slot text moves down this much while a number badge is on screen
FONTED = ("font-flicker", "double-word", "negative-text")
PANEL_H = 820                 # «Продукт на початку», «Список із картинками»: the panel on top; the speaker below it
PANEL_CROP_Y = 300            # which part of the 1080x1920 take shows under the panel (the face stays in view)
PANEL_TITLE_Y = 320           # centre of the topic, below the Reels header
PRODUCT_CARD = (480, 350, 400)   # max width, max height, top y of the product screen
PRODUCT_FLIP = 0.5            # s per product screen
LIST_X, LIST_TOP, LIST_STEP = 90, 300, 84    # the numbered list (left column)
LIST_CARD = (330, 420, 610, 280)             # w, h, x, y of the picture beside the list
LIST_MAX = 5
BLUR_SCROLL_H = 2400          # «Квадрат на фоні продукту»: the picture is made this tall, then scrolls up slowly
PLATE_Y = CUT_TOP + CUT_SIZE - 110           # the code word plate over the lower part of the square
REMINDER_SIZE = 46


# ---------------------------------------------------------------- helpers

def load_motion(vt: Any) -> Any:
    """Load V1 motion_effects so that it shares the caller's video_toolkit module (one ToolkitError class)."""
    sys.modules.setdefault("video_toolkit", vt)
    if str(SCRIPTS) not in sys.path:
        sys.path.insert(0, str(SCRIPTS))
    spec = importlib.util.spec_from_file_location("motion_effects", SCRIPTS / "motion_effects.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


def load_catalog() -> list[dict[str, Any]]:
    return json.loads(CATALOG.read_text(encoding="utf-8"))["effects"]


def ass_color(hex_color: str) -> str:
    h = hex_color.lstrip("#")
    return f"&H00{h[4:6]}{h[2:4]}{h[0:2]}".upper()


def is_light(hex_color: str) -> bool:
    r, g, b = (int(hex_color[i:i + 2], 16) / 255 for i in (1, 3, 5))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b > 0.55


TEXT_WIDTH = 800  # centred text stays clear of the Reels buttons on the right (x > 88 %)


def text_lines(kind: str, text: str) -> int:
    return 2 if kind == "bg-only" and len(text) > 11 and " " in text else 1


def text_size(kind: str, text: str) -> int:
    base = {"typewriter": 80, "punch": 160, "marker": 80, "word-swap": 110, "bg-only": 140,
            "font-flicker": 260, "double-word": 220, "number-badge": BADGE_SIZE, "negative-text": 300,
            "cta-reminder": REMINDER_SIZE}[kind]
    per_line = len(text) / text_lines(kind, text) + (2 if text_lines(kind, text) > 1 else 0)
    return int(min(base, TEXT_WIDTH / (0.6 * max(1.0, per_line))))


def _one_line(value: Any, label: str, limit: int, error: type) -> str:
    text = str(value or "").strip()
    if not text:
        raise error(f"{label} must not be empty")
    if "\n" in text or len(text) > limit:
        raise error(f"{label} must be one line of at most {limit} characters")
    return text


# ---------------------------------------------------------------- validation

def validate_effects(effects: list[dict[str, Any]], output_duration: float, inserts: list[dict[str, Any]],
                     me: Any, timeline: list[dict[str, float]] | None = None) -> list[dict[str, Any]]:
    """Checked scenes {effect, start, end, params, position} on the final timeline."""
    error = me.ToolkitError
    scenes: list[dict[str, Any]] = []
    for index, item in enumerate(effects, start=1):
        kind = item.get("type")
        if kind not in SUPPORTED:
            raise error(f"Effect {index}: '{kind}' is not available in V2 (V2 renders: {', '.join(SUPPORTED)})")
        start, end = float(item.get("start", -1)), float(item.get("end", -1))
        if start < 0 or end <= start or end > output_duration + 1e-6:
            raise error(f"Effect {index} has invalid final-timeline times")
        duration = end - start
        position = item.get("position", "auto")
        if position not in POSITIONS:
            raise error(f"Effect {index}: position must be auto, top or lower")
        params: dict[str, Any] = {}
        if kind in IMAGED:
            params.update(_imaged_params(kind, item, index, start, end, error))
        if kind == "checklist":
            raw = item.get("items")
            if not isinstance(raw, list):
                raise error(f"Effect {index}: checklist needs a list of items")
            items = [me.check_text(str(i), "Checklist item", 24) for i in raw if str(i).strip()]
            if not 1 <= len(items) <= 5:
                raise error(f"Effect {index}: checklist supports 1-5 items")
            low = len(items) * 0.35 + 0.8
            if duration < low - 1e-6 or duration > 10 + 1e-6:
                raise error(f"Effect {index}: {len(items)} checklist items need {low:.2f}-10 s on screen")
            params = {"items": items, "step": round(min(0.8, (duration - 0.8) / len(items)), 3)}
        elif kind != "picture-list":
            low, high = DURATION[kind]
            if not low - 1e-6 <= duration <= high + 1e-6:
                raise error(f"Effect {index}: {NAMES[kind]} lasts {low:g}-{high:g} s")
            if kind in INTERRUPTS or kind == "cta-reminder":
                color = str(item.get("color") or DEFAULT_BG)
                if not HEX.match(color):
                    raise error(f"Effect {index}: color must be #RRGGBB")
                params["color"] = color.upper()
            if kind in TEXTS or kind == "bg-only":
                params["text"] = _one_line(item.get("text"), f"Effect {index} text", TEXT_LIMIT[kind], error)
            if kind == "word-swap":
                params["text2"] = _one_line(item.get("text2"), f"Effect {index} text2", TEXT_LIMIT[kind], error)
            if kind in MASKED:
                params["text"] = _one_line(item.get("text"), f"Effect {index} text", TEXT_LIMIT[kind], error)
            if kind == "number-badge":
                if not BADGE_PATTERN.match(params["text"]):
                    raise error(f"Effect {index}: «{NAMES[kind]}» shows a point number like #1 (1-2 digits)")
                params["text"] = "#" + params["text"].lstrip("#")
            if kind in FONTED:
                params["font"] = str(item.get("font") or FONT_HEAVY)
                if kind != "negative-text":
                    params["font2"] = str(item.get("font2") or FONT_ALT)
                for key in ("font", "font2"):
                    if key in params and not FONT_NAME.match(params[key]):
                        raise error(f"Effect {index}: {key} must be a font family name (letters, digits, spaces)")
            if kind == "split":
                side = item.get("side", "right")
                if side not in ("right", "left"):
                    raise error(f"Effect {index}: side must be right or left (where the speaker stands)")
                media = Path(str(item.get("path") or "")).expanduser()
                if not media.is_file():
                    raise error(f"Effect {index}: «{NAMES[kind]}» needs the insert file (path) next to the speaker")
                ext = media.suffix.lower()
                if ext not in SPLIT_IMAGES + SPLIT_VIDEOS:
                    raise error(f"Effect {index}: unsupported insert type {ext or 'unknown'}")
                params.update(side=side, path=str(media.resolve()), media="image" if ext in SPLIT_IMAGES else "video")
            if kind == "typewriter" and duration < len(params["text"]) * 0.04 + 0.6:
                raise error(f"Effect {index}: too short to type {len(params['text'])} letters")
        if kind in IMAGED or kind == "cta-reminder":
            ink = item.get("ink")
            if ink:  # text colour from the person's design system; default: black or white by contrast
                if not HEX.match(str(ink)):
                    raise error(f"Effect {index}: ink must be #RRGGBB")
                params["ink"] = str(ink).upper()
            if item.get("font"):  # the person's own font family (design system); default Inter
                if not FONT_NAME.match(str(item["font"])):
                    raise error(f"Effect {index}: font must be a font family name (letters, digits, spaces)")
                params["font"] = str(item["font"])
        if kind == "picture-list":
            color = str(item.get("color") or DEFAULT_BG)
            if not HEX.match(color):
                raise error(f"Effect {index}: color must be #RRGGBB")
            params["color"] = color.upper()
        for other in scenes:
            if start < other["end"] and other["start"] < end:
                badge = {kind, other["effect"]} & {"number-badge"}
                rest = ({kind, other["effect"]} - {"number-badge"}) or {"number-badge"}
                if not badge or rest & set(INTERRUPTS + ("checklist",)) or rest == {"number-badge"}:
                    raise error(f"Effect {index} overlaps another effect")
        for ins in inserts:
            if start < ins["end"] and ins["start"] < end and (kind in INTERRUPTS or ins["mode"] != "full"):
                raise error(f"Effect {index} overlaps the insert at {ins['start']:.2f}s; move one of them")
        scene = {"effect": kind, "start": round(start, 3), "end": round(end, 3), "position": position, "params": params}
        if kind == "number-badge":
            scene["position"] = "top"
        if kind in INTERRUPTS and timeline is not None:
            piece = source_piece(timeline, start, end)
            if piece is None:
                raise error(f"Effect {index}: {NAMES[kind]} may not run across a cut; shift it inside one take")
            scene["source_start"] = piece
        scenes.append(scene)
    for scene in scenes:  # text under a number badge moves down a little, off the badge
        if scene["effect"] != "number-badge" and any(b["effect"] == "number-badge" and scene["start"] < b["end"]
                                                      and b["start"] < scene["end"] for b in scenes):
            scene["params"]["under_badge"] = True
    return scenes


def _image(value: Any, label: str, error: type) -> str:
    media = Path(str(value or "")).expanduser()
    if not media.is_file():
        raise error(f"{label}: the picture file is missing ({value})")
    if media.suffix.lower() not in SPLIT_IMAGES:
        raise error(f"{label}: only pictures ({', '.join(SPLIT_IMAGES)}) are supported")
    return str(media.resolve())


def _imaged_params(kind: str, item: dict[str, Any], index: int, start: float, end: float, error: type) -> dict[str, Any]:
    """«Продукт на початку», «Список із картинками», «Квадрат на фоні продукту»: the person's own pictures and words."""
    label = f"Effect {index} ({NAMES[kind]})"
    if kind == "product-flash":
        paths = item.get("paths") or ([item["path"]] if item.get("path") else [])
        if not isinstance(paths, list) or not 1 <= len(paths) <= 4:
            raise error(f"{label}: give 1-4 screens of the product (paths)")
        out = {"text": _one_line(item.get("text"), f"{label} topic", TEXT_LIMIT[kind], error),
               "paths": [_image(p, label, error) for p in paths]}
        if str(item.get("caption") or "").strip():
            out["caption"] = _one_line(item.get("caption"), f"{label} caption", TEXT_LIMIT["caption"], error)
        return out
    if kind == "picture-list":
        raw, paths = item.get("items"), item.get("paths")
        if not isinstance(raw, list) or not 2 <= len(raw) <= LIST_MAX:
            raise error(f"{label}: 2-{LIST_MAX} list items in the person's own words")
        items = [_one_line(i, f"{label} item", TEXT_LIMIT[kind], error) for i in raw]
        if not isinstance(paths, list) or len(paths) != len(items):
            raise error(f"{label}: one picture per item ({len(items)} paths)")
        duration = end - start
        if not len(items) * 0.8 + 0.4 - 1e-6 <= duration <= 12 + 1e-6:
            raise error(f"{label}: {len(items)} items need {len(items) * 0.8 + 0.4:.1f}-12 s on screen")
        times = item.get("at")
        if times is None:
            step = (duration - 0.4) / len(items)
            times = [round(start + 0.2 + k * step, 3) for k in range(len(items))]
        if (not isinstance(times, list) or len(times) != len(items)
                or any(not start - 1e-6 <= float(t) <= end - 0.4 for t in times)
                or any(float(b) - float(a) < 0.4 for a, b in zip(times, times[1:]))):
            raise error(f"{label}: 'at' gives the final-timeline time of each item, inside the effect, 0.4 s apart or more")
        return {"items": items, "paths": [_image(p, label, error) for p in paths], "at": [round(float(t), 3) for t in times]}
    out = {"path": _image(item.get("path"), label, error)}  # square-product
    if str(item.get("text") or "").strip():
        out["text"] = _one_line(item.get("text"), f"{label} code word", TEXT_LIMIT[kind], error)
    return out


def fn(family: str) -> str:
    """ASS font override; a font from the library is drawn bold (600-800 house rule), a script font as is."""
    weight = "" if family in (FONT_HEAVY, "Great Vibes") else "\\b800"
    return f"\\fn{family}{weight}"


def slot_y(scene: dict[str, Any], slot: str) -> int:
    if scene["effect"] == "number-badge":
        return BADGE_Y
    return TEXT_Y[slot] + (UNDER_BADGE if slot == "top" and scene["params"].get("under_badge") else 0)


def source_window(timeline: list[dict[str, float]], start: float, end: float) -> tuple[float, float] | None:
    """The longest source-time piece shown during [start, end] of the final timeline."""
    best, offset = None, 0.0
    for seg in timeline:
        length = seg["end"] - seg["start"]
        a, b = max(start, offset), min(end, offset + length)
        if b > a and (best is None or b - a > best[1] - best[0]):
            best = (seg["start"] + a - offset, seg["start"] + b - offset)
        offset += length
    return best


def source_piece(timeline: list[dict[str, float]], start: float, end: float) -> float | None:
    """Source start time when [start, end] lies inside one continuous take (adjacent zoom pieces join)."""
    offset, runs = 0.0, []  # runs of continuous source time: (out_start, out_end, src_start)
    for seg in timeline:
        length = seg["end"] - seg["start"]
        if runs and abs(runs[-1][3] - seg["start"]) < 1e-6:
            runs[-1] = (runs[-1][0], offset + length, runs[-1][2], seg["end"])
        else:
            runs.append((offset, offset + length, seg["start"], seg["end"]))
        offset += length
    for out_a, out_b, src_a, _ in runs:
        if out_a - 1e-6 <= start and end <= out_b + 1e-6:
            return round(src_a + start - out_a, 3)
    return None


# ---------------------------------------------------------------- placement

def text_rect(scene: dict[str, Any], slot: str) -> dict[str, float]:
    text = scene["params"].get("text", "")
    if scene["effect"] == "word-swap":
        text = max(text, scene["params"]["text2"], key=len)
    size = text_size(scene["effect"], text)
    lines = text_lines(scene["effect"], text)
    w = min(TEXT_WIDTH + 20.0, 0.6 * size * len(text) / lines + 40)
    h = size * 1.3 * lines + 40
    if scene["effect"] == "double-word":
        h += size * 1.1
    return {"x": (W - w) / 2, "y": slot_y(scene, slot) - h / 2, "w": w, "h": h}


def place(scene: dict[str, Any], source: Path, timeline: list[dict[str, float]], me: Any,
          sampler: Callable | None = None) -> str:
    """Choose where the front graphic goes (off the face where it can) and return a one-line note."""
    kind = scene["effect"]
    if kind == "split":
        return "Person matte: the speaker is cut out by the matte — check its QA sheet and the edges by eye."
    if kind in INTERRUPTS:
        return "Face check: not needed (the speaker is shown inside the shape) — check the crop by eye."
    if kind == "checklist":
        slots = dict(me.front_layer_slots(kind, scene["params"]))
        if scene["position"] != "auto":
            scene["params"]["panel_y"] = int(slots[scene["position"]]["y"])
            return f"Face check: position '{scene['position']}' chosen in the plan — check by eye that the face is not covered."
        window = source_window(timeline, scene["start"], scene["end"])
        if window is None:
            scene["params"]["panel_y"] = int(slots["top"]["y"])
            return "Face check: not run (no source window) — check by eye."
        probe = {"effect": kind, "start": window[0], "end": window[1], "params": scene["params"]}
        record = me.face_check(probe, source, argparse.Namespace(no_face_check=False, allow_face_overlap=False), sampler)
        scene["params"].setdefault("panel_y", int(slots[record.get("slot", "top")]["y"]))
        scene["face"] = record
        return me.face_line(record)
    # text effects
    if kind == "number-badge":
        scene["params"]["slot"] = "top"
        return "Face check: the point number sits at the top, under the Reels header — check by eye."
    if scene["position"] != "auto":
        scene["params"]["slot"] = scene["position"]
        return f"Face check: position '{scene['position']}' chosen in the plan — check by eye."
    order = ("lower", "top") if kind == "cta-reminder" else ("top", "lower")
    scene["params"]["slot"] = order[0]
    window = source_window(timeline, scene["start"], scene["end"])
    fd, why = me._face_module()
    if window is None or (fd is None and sampler is None):
        return f"Face check: NOT RUN ({why or 'no source window'}) — check by eye that the face is not covered."
    result = (sampler or fd.sample_faces)(source, window[0], window[1])
    if result.get("status") == "unavailable":
        return f"Face check: NOT RUN ({result.get('reason')}) — check by eye that the face is not covered."
    if result.get("status") != "ok":
        return "Face check: no face found or detector unavailable — check by eye."
    pad = fd.pad_face if fd is not None else (lambda f: f)
    faces = [pad(f) for f in result["faces"]]
    for slot in order:
        rect = text_rect(scene, slot)
        if all(not (f["x"] < rect["x"] + rect["w"] and rect["x"] < f["x"] + f["w"]
                    and f["y"] < rect["y"] + rect["h"] and rect["y"] < f["y"] + f["h"]) for f in faces):
            scene["params"]["slot"] = slot
            moved = " (moved below the face)" if slot == "lower" and order[0] == "top" else ""
            return f"Face check: text does not cover the face in {result.get('samples')} sampled frames{moved}."
    raise me.ToolkitError(f"{NAMES[kind]} at {scene['start']:.2f}s would cover the face in every position; "
                          "shorten the text or pick another moment")


def area(scene: dict[str, Any], me: Any) -> tuple[float, float, float, float]:
    """Front graphic rectangle as fractions of the 1080x1920 frame (interruptions: the shape)."""
    kind = scene["effect"]
    if kind == "checklist":
        y = scene["params"].get("panel_y", me.SAFE_TOP + 40)
        return (60 / W, y / H, ((me.WIDTH - me.SAFE_RIGHT) - 120) / W, me.checklist_height(len(scene["params"]["items"])) / H)
    if kind in ("circle", "square", "square-product"):
        return ((W - CUT_SIZE) / 2 / W, CUT_TOP / H, CUT_SIZE / W, CUT_SIZE / H)
    if kind in PANELED:  # what the panel holds: topic, list, pictures
        return (60 / W, 250 / H, (W - 60 - 120) / W, (PANEL_H - 250) / H)
    if kind == "split":
        cw, ch = SPLIT_CARD
        x = 60 if scene["params"]["side"] == "right" else W - 60 - cw
        return (x / W, ((H - ch) // 2 - 60) / H, cw / W, ch / H)
    if kind == "bg-only":
        r = text_rect({"effect": "bg-only", "params": scene["params"]}, "top")
        return (r["x"] / W, (H / 2 - r["h"] / 2) / H, r["w"] / W, r["h"] / H)
    r = text_rect(scene, scene["params"].get("slot", "top"))
    return (r["x"] / W, r["y"] / H, r["w"] / W, r["h"] / H)


def layout_issues(scenes: list[dict[str, Any]], me: Any, look: Any, subtitle_area: tuple | None) -> list[str]:
    issues = []
    for scene in scenes:
        rect = area(scene, me)
        name = f"{NAMES[scene['effect']]} {scene['start']:.1f} с"
        for zone, zrect in look.SAFE_ZONES.items():
            if look._overlap(rect, zrect):
                issues.append(f"{name}: перекриває зону «{look.ZONE_NAMES[zone]}»")
        if subtitle_area and scene["effect"] not in INTERRUPTS and look._overlap(rect, subtitle_area):
            issues.append(f"{name}: перекриває субтитри")
    return issues


def required_fonts(scenes: list[dict[str, Any]]) -> set[str]:
    fonts = {FONT_TEXT, FONT_HEAVY} if any(s["effect"] in TEXTS + MASKED + IMAGED or s["effect"] == "bg-only" for s in scenes) else set()
    for s in scenes:
        fonts |= {s["params"][k] for k in ("font", "font2") if k in s["params"]}
    return fonts


# ---------------------------------------------------------------- render pieces

def draw_filters(scene: dict[str, Any], temp: Path, me: Any) -> list[str]:
    """Checklist: V1 drawing on the main stream."""
    return me.build_effect_filters(scene["effect"], t0=scene["start"], t_end=scene["end"],
                                   params=scene["params"], temp=temp)


def split_inputs(scene: dict[str, Any], matte_file: str) -> list[str]:
    """Extra ffmpeg inputs for «Спліт» after the second read of the take: the person matte, then the insert."""
    dur = scene["end"] - scene["start"] + 0.3
    out = ["-ss", f"{scene['source_start']:.3f}", "-t", f"{dur:.3f}", "-i", matte_file]
    p = scene["params"]
    if p["media"] == "image":
        out += ["-loop", "1", "-t", f"{dur:.3f}", "-i", p["path"]]
    else:
        out += ["-stream_loop", "-1", "-t", f"{dur:.3f}", "-i", p["path"]]
    return out


def image_inputs(scene: dict[str, Any]) -> list[str]:
    """Extra ffmpeg inputs (after the second read of the take) for effects drawn with the person's pictures."""
    if scene["effect"] not in IMAGED:
        return []
    dur = scene["end"] - scene["start"] + 0.3
    paths = scene["params"].get("paths") or [scene["params"]["path"]]
    out: list[str] = []
    for path in paths:
        out += ["-loop", "1", "-t", f"{dur:.3f}", "-i", path]
    return out


def _fade_out(label: str, s: float, dur: float) -> str:
    return (f"format=rgba,fade=t=in:st=0:d={FADE}:alpha=1,fade=t=out:st={max(0.0, dur - FADE):.3f}:d={FADE}:alpha=1,"
            f"trim=duration={dur:.3f},setpts=PTS-STARTPTS+{s:.3f}/TB[{label}]")


def panel_chain(scene: dict[str, Any], i: int, label: str, fps: int, color_filter: str | None) -> list[str]:
    """A light panel on top with the person's pictures; the speaker's take below it. Text is drawn in text_ass."""
    p, s, e = scene["params"], scene["start"], scene["end"]
    dur = e - s
    canvas = (f"[{i}:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},fps={fps},setsar=1"
              + (f",{color_filter}" if color_filter else ""))
    parts = [f"{canvas},crop={W}:{H - PANEL_H}:0:{PANEL_CROP_Y}[{label}v]",
             f"color=c=0x{p['color'][1:]}:s={W}x{H}:r={fps}:d={dur + 0.1:.3f}[{label}c]",
             f"[{label}c][{label}v]overlay=0:{PANEL_H}:shortest=1[{label}0]"]
    last = f"{label}0"
    n = len(p["paths"])
    for k in range(n):
        if scene["effect"] == "product-flash":
            mw, mh, top = PRODUCT_CARD
            fit = f"scale={mw}:{mh}:force_original_aspect_ratio=decrease"
            where = f"x=(W-w)/2:y={top}+({mh}-h)/2"
            when = f"eq(mod(floor(t/{PRODUCT_FLIP}),{n}),{k})" if n > 1 else "1"
        else:
            cw, ch, cx, cy = LIST_CARD
            fit = f"scale={cw}:{ch}:force_original_aspect_ratio=increase,crop={cw}:{ch}"
            where = f"x={cx}:y={cy}"
            a = p["at"][k] - s
            b = (p["at"][k + 1] - s) if k + 1 < n else dur + 1
            when = f"between(t,{a:.3f},{b - 0.001:.3f})"
        parts.append(f"[{i + 1 + k}:v]{fit},fps={fps},setsar=1,format=rgba[{label}i{k}]")
        parts.append(f"[{last}][{label}i{k}]overlay={where}:eof_action=pass:enable='{when}'[{label}{k + 1}]")
        last = f"{label}{k + 1}"
    parts[-1] = parts[-1][: parts[-1].rindex("[")] + "," + _fade_out(label, s, dur)
    return parts


def square_product_chain(scene: dict[str, Any], i: int, label: str, fps: int, color_filter: str | None) -> list[str]:
    """The speaker in a rounded square over the person's picture, blurred and scrolling slowly upward."""
    s, e = scene["start"], scene["end"]
    dur = e - s
    canvas = (f"[{i}:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},fps={fps},setsar=1"
              + (f",{color_filter}" if color_filter else ""))
    r = 64
    inside = f"lte(hypot(abs(X-W/2)-(W/2-{r}),abs(Y-H/2)-(H/2-{r})),{r})"
    corner = f"gt(abs(X-W/2),W/2-{r})*gt(abs(Y-H/2),H/2-{r})"
    tall = BLUR_SCROLL_H
    return [
        f"{canvas},crop={W}:{W}:0:180,scale={CUT_SIZE}:{CUT_SIZE},format=rgba,"
        f"geq=r='r(X,Y)':g='g(X,Y)':b='b(X,Y)':a='if({corner},if({inside},255,0),255)'[{label}m]",
        f"[{i + 1}:v]scale=w='if(gte(iw/ih,{W}/{tall}),-2,{W})':h='if(gte(iw/ih,{W}/{tall}),{tall},-2)',fps={fps},"
        f"crop={W}:{H}:'(iw-{W})/2':'(ih-{H})*min(1,t/{dur + 0.3:.3f})',gblur=sigma=26,setsar=1[{label}c]",
        f"[{label}c][{label}m]overlay=(W-w)/2:{CUT_TOP}:shortest=1," + _fade_out(label, s, dur),
    ]


def split_chain(scene: dict[str, Any], i: int, label: str, fps: int, color_filter: str | None) -> list[str]:
    """«Спліт»: the cut-out speaker (person matte) slides aside on a colour background; the insert card comes in."""
    p, s, e = scene["params"], scene["start"], scene["end"]
    dur = e - s
    sign = 1 if p["side"] == "right" else -1
    pw, ph = int(W * SPLIT_SCALE) // 2 * 2, int(H * SPLIT_SCALE) // 2 * 2
    cw, ch = SPLIT_CARD
    ease = f"(1-pow(1-clip(t/{SHRINK},0,1),3))"
    person_x = f"(W-w)/2+{sign * SPLIT_SHIFT}*{ease}"
    card_x = 60 if sign == 1 else W - 60 - cw
    card_from = -cw - 40 if sign == 1 else W + 40
    card_y = (H - ch) // 2 - 60
    r = 32
    corner = f"gt(abs(X-W/2),W/2-{r})*gt(abs(Y-H/2),H/2-{r})"
    inside = f"lte(hypot(abs(X-W/2)-(W/2-{r}),abs(Y-H/2)-(H/2-{r})),{r})"
    canvas = (f"[{i}:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},fps={fps},setsar=1"
              + (f",{color_filter}" if color_filter else ""))
    return [
        f"{canvas},format=rgba[{label}p]",
        f"[{i + 1}:v]scale={W}:{H}:flags=bilinear,fps={fps},format=gray[{label}a]",
        f"[{label}p][{label}a]alphamerge,scale={pw}:{ph}[{label}m]",
        f"[{i + 2}:v]scale={cw}:{ch}:force_original_aspect_ratio=increase,crop={cw}:{ch},fps={fps},setsar=1,format=rgba,"
        f"geq=r='r(X,Y)':g='g(X,Y)':b='b(X,Y)':a='if({corner},if({inside},255,0),255)'[{label}k]",
        f"color=c=0x{p['color'][1:]}:s={W}x{H}:r={fps}:d={dur + 0.1:.3f}[{label}c]",
        f"[{label}c][{label}m]overlay=x='{person_x}':y=H-h:eval=frame:shortest=1[{label}cm]",
        f"[{label}cm][{label}k]overlay=x='{card_from}+({card_x}-({card_from}))*{ease}':y={card_y}:eval=frame:eof_action=pass,format=rgba,"
        f"fade=t=in:st=0:d={FADE}:alpha=1,fade=t=out:st={max(0.0, dur - FADE):.3f}:d={FADE}:alpha=1,"
        f"trim=duration={dur:.3f},setpts=PTS-STARTPTS+{s:.3f}/TB[{label}]",
    ]


def interrupt_chain(scene: dict[str, Any], input_index: int, label: str, fps: int, color_filter: str | None) -> list[str]:
    """Filter chains that turn a second read of the source take into one positioned, faded layer [label]."""
    kind, p = scene["effect"], scene["params"]
    if kind == "split":
        return split_chain(scene, input_index, label, fps, color_filter)
    if kind in PANELED:
        return panel_chain(scene, input_index, label, fps, color_filter)
    if kind == "square-product":
        return square_product_chain(scene, input_index, label, fps, color_filter)
    s, e = scene["start"], scene["end"]
    dur = e - s
    canvas = (f"[{input_index}:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},fps={fps},setsar=1"
              + (f",{color_filter}" if color_filter else ""))
    bg = f"color=c=0x{p['color'][1:]}:s={W}x{H}:r={fps}:d={dur + 0.1:.3f}"
    parts = []
    if kind in ("circle", "square"):
        r = CUT_SIZE // 2 if kind == "circle" else 64
        inside = f"lte(hypot(abs(X-W/2)-(W/2-{r}),abs(Y-H/2)-(H/2-{r})),{r})"
        corner = f"gt(abs(X-W/2),W/2-{r})*gt(abs(Y-H/2),H/2-{r})"
        parts.append(f"{canvas},crop={W}:{W}:0:180,scale={CUT_SIZE}:{CUT_SIZE},format=rgba,"
                     f"geq=r='r(X,Y)':g='g(X,Y)':b='b(X,Y)':a='if({corner},if({inside},255,0),255)'[{label}m]")
        parts.append(f"{bg}[{label}c]")
        parts.append(f"[{label}c][{label}m]overlay=(W-w)/2:{CUT_TOP}:shortest=1,format=rgba,"
                     f"fade=t=in:st=0:d={FADE}:alpha=1,fade=t=out:st={max(0.0, dur - FADE):.3f}:d={FADE}:alpha=1,"
                     f"trim=duration={dur:.3f},setpts=PTS-STARTPTS+{s:.3f}/TB[{label}]")
    else:  # bg-only: the speaker shrinks into the centre, then only the background stays
        k = f"(1-clip(t/{SHRINK},0,1))"
        parts.append(f"{canvas},trim=duration={SHRINK + 0.05:.3f},format=rgba,"
                     f"scale=w='max(2,trunc({W}*{k}/2)*2)':h='max(2,trunc({H}*{k}/2)*2)':eval=frame[{label}m]")
        parts.append(f"{bg}[{label}c]")
        parts.append(f"[{label}c][{label}m]overlay=x='(W-w)/2':y='(H-h)/2':eval=frame:eof_action=pass,format=rgba,"
                     f"fade=t=out:st={max(0.0, dur - FADE):.3f}:d={FADE}:alpha=1,"
                     f"trim=duration={dur:.3f},setpts=PTS-STARTPTS+{s:.3f}/TB[{label}]")
    return parts


def text_ass(scenes: list[dict[str, Any]], accent: str, ass_time: Callable, ass_escape: Callable) -> str | None:
    """One ASS file for every text effect (and the big text of «Тільки фон»)."""
    events = []
    acc = ass_color(accent)
    for scene in scenes:
        kind, p = scene["effect"], scene["params"]
        if kind in MASKED:  # a thin outline keeps the negative letters readable; the fill is the mask
            size = text_size(kind, p["text"])
            y = slot_y(scene, p.get("slot", "top"))
            events.append(f"Dialogue: 3,{ass_time(scene['start'])},{ass_time(scene['end'])},Heavy,,0,0,0,,{{\\an5\\pos(540,{y})"
                          f"{fn(p['font'])}\\fs{size}\\1a&HFF&\\3c&HFFFFFF&\\bord2\\shad0\\fscx115\\fscy115"
                          f"\\t(0,160,\\fscx100\\fscy100)\\fad(80,150)}}{ass_escape(p['text'])}")
            continue
        if kind in IMAGED:
            events += imaged_text_events(scene, acc, ass_time, ass_escape)
            continue
        if kind not in TEXTS and kind != "bg-only":
            continue
        s, e = scene["start"], scene["end"]
        t0, t1 = ass_time(s), ass_time(e)
        y = slot_y(scene, p.get("slot", "top"))
        if kind == "typewriter":
            size, text = text_size(kind, p["text"]), p["text"]
            step = min(0.06, (e - s - 0.6) / max(1, len(text)))
            chars = "".join(f"{{\\alpha&HFF&\\t({int(i * step * 1000)},{int(i * step * 1000) + 1},\\alpha&H00&)}}{ass_escape(c)}"
                            for i, c in enumerate(text))
            events.append(f"Dialogue: 2,{t0},{t1},Text,,0,0,0,,{{\\an5\\pos(540,{y})\\fs{size}\\fad(0,200)}}{chars}")
        elif kind == "punch":
            size = text_size(kind, p["text"])
            events.append(f"Dialogue: 2,{t0},{t1},Heavy,,0,0,0,,{{\\an5\\pos(540,{y})\\fs{size}\\c{acc}\\fscx170\\fscy170"
                          f"\\alpha&HFF&\\t(0,70,\\alpha&H00&)\\t(0,170,\\fscx100\\fscy100)\\fad(0,180)}}{ass_escape(p['text'])}")
        elif kind == "marker":
            size = text_size(kind, p["text"])
            y0, y1 = int(y - size), int(y + size)
            events.append(f"Dialogue: 1,{t0},{t1},Box,,0,0,0,,{{\\an5\\pos(540,{y})\\fs{size}\\3c{acc}\\1a&HFF&"
                          f"\\clip(0,{y0},0,{y1})\\t(80,480,\\clip(0,{y0},{W},{y1}))\\fad(0,180)}}{ass_escape(p['text'])}")
            events.append(f"Dialogue: 2,{t0},{t1},Text,,0,0,0,,{{\\an5\\pos(540,{y})\\fs{size}\\t(80,480,\\c&H141414&\\bord0\\shad0)"
                          f"\\fad(120,180)}}{ass_escape(p['text'])}")
        elif kind == "word-swap":
            size = max(text_size(kind, p["text"]), 1)
            size = min(size, text_size(kind, p["text2"]))
            mid = (e - s) / 2
            m_ms = int(mid * 1000)
            events.append(f"Dialogue: 2,{t0},{ass_time(s + mid + 0.22)},Heavy,,0,0,0,,{{\\an5\\fs{size}"
                          f"\\move(540,{y},540,{y - 70},{m_ms},{m_ms + 220})\\fad(150,220)}}{ass_escape(p['text'])}")
            events.append(f"Dialogue: 2,{ass_time(s + mid)},{t1},Heavy,,0,0,0,,{{\\an5\\fs{size}\\c{acc}"
                          f"\\move(540,{y + 70},540,{y},0,220)\\fad(220,180)}}{ass_escape(p['text2'])}")
        elif kind == "font-flicker":
            size, text = text_size(kind, p["text"]), ass_escape(p["text"])
            alt = f"{fn(p['font2'])}\\c&HFFFFFF&"
            main = f"{fn(p['font'])}\\c{acc}"
            for n in range(3):  # alternate fonts, then the main font stays
                a, b = s + n * FLICKER, s + (n + 1) * FLICKER
                events.append(f"Dialogue: 2,{ass_time(a)},{ass_time(b)},Heavy,,0,0,0,,{{\\an5\\pos(540,{y})\\fs{size}"
                              f"{alt if n % 2 == 0 else main}}}{text}")
            events.append(f"Dialogue: 2,{ass_time(s + 3 * FLICKER)},{t1},Heavy,,0,0,0,,{{\\an5\\pos(540,{y})\\fs{size}"
                          f"{main}\\fad(0,180)}}{text}")
        elif kind == "double-word":
            size, text = text_size(kind, p["text"]), ass_escape(p["text"])
            gap = int(size * 1.05)
            appear = min(0.35, (e - s) * 0.25)
            merge = max(appear + 0.4, (e - s) * 0.55)
            a_ms, m_ms = int(appear * 1000), int(merge * 1000)
            events.append(f"Dialogue: 2,{t0},{t1},Heavy,,0,0,0,,{{\\an5\\pos(540,{y})\\fs{size}{fn(p['font'])}\\c{acc}"
                          f"\\t({m_ms + 120},{m_ms + 220},\\fscx108\\fscy108)\\t({m_ms + 220},{m_ms + 360},\\fscx100\\fscy100)"
                          f"\\fad(120,180)}}{text}")
            events.append(f"Dialogue: 3,{ass_time(s + appear)},{ass_time(s + merge + 0.3)},Heavy,,0,0,0,,{{\\an5\\fs{size}"
                          f"{fn(p['font2'])}\\move(540,{y + gap},540,{y},{m_ms - a_ms},{m_ms - a_ms + 300})"
                          f"\\fad(150,0)\\t({m_ms - a_ms + 120},{m_ms - a_ms + 300},\\alpha&HFF&)}}{text}")
        elif kind == "number-badge":
            events.append(f"Dialogue: 2,{t0},{t1},Heavy,,0,0,0,,{{\\an5\\pos(540,{BADGE_Y})\\fs{BADGE_SIZE}\\i1"
                          f"\\bord0\\shad2\\fad(150,150)}}{ass_escape(p['text'])}")
        elif kind == "cta-reminder":
            size, ink = text_size(kind, p["text"]), ink_for(p["color"], p.get("ink"))
            events.append(f"Dialogue: 2,{t0},{t1},Box,,0,0,0,,{{\\an5\\move(540,{y + 24},540,{y},0,260){own_font(p) or FN_TEXT}\\fs{size}"
                          f"\\c{ink}\\3c{ass_color(p['color'])}\\bord20\\shad0\\fad(260,200)}}{ass_escape(p['text'])}")
        elif kind == "bg-only":
            size = text_size(kind, p["text"])
            ink = "&H141414&" if is_light(p["color"]) else "&HFFFFFF&"
            events.append(f"Dialogue: 2,{ass_time(s + SHRINK)},{t1},Heavy,,0,0,0,,{{\\an5\\q0\\pos(540,{H // 2})\\fs{size}"
                          f"\\c{ink}\\bord0\\shad0\\fscx80\\fscy80\\alpha&HFF&\\t(0,120,\\alpha&H00&)\\t(0,200,\\fscx100\\fscy100)"
                          f"\\fad(0,180)}}{ass_escape(p['text'])}")
    if not events:
        return None
    header = ("[Script Info]\nScriptType: v4.00+\nPlayResX: 1080\nPlayResY: 1920\nWrapStyle: 2\nScaledBorderAndShadow: yes\n\n"
              "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, "
              "Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, "
              "MarginR, MarginV, Encoding\n"
              f"Style: Text,{FONT_TEXT},76,&H00FFFFFF,&H00FFFFFF,&H00141414,&H8C000000,0,0,0,0,100,100,0,0,1,3,2,5,60,60,0,1\n"
              f"Style: Heavy,{FONT_HEAVY},120,&H00FFFFFF,&H00FFFFFF,&H00141414,&H8C000000,0,0,0,0,100,100,0,0,1,4,3,5,140,140,0,1\n"
              f"Style: Box,{FONT_TEXT},76,&H00FFFFFF,&H00FFFFFF,&H00FFFFFF,&H00000000,0,0,0,0,100,100,0,0,3,18,0,5,60,60,0,1\n\n"
              "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n")
    return header + "\n".join(events) + "\n"


FN_TEXT, FN_HEAVY = "\\fn" + FONT_TEXT, "\\fn" + FONT_HEAVY


def own_font(p: dict[str, Any], heavy: bool = False) -> str:
    """The person's font for panel, plate and reminder text (bold 800 for titles, 600 otherwise)."""
    if not p.get("font"):
        return ""
    return f"\\fn{p['font']}\\b{800 if heavy else 600}"


def ink_for(color: str, ink: str | None = None) -> str:
    if ink:
        return ass_color(ink)[2:].join(("&H", "&"))
    return "&H141414&" if is_light(color) else "&HFFFFFF&"


def two_lines(text: str) -> list[str]:
    """A topic longer than 20 characters breaks at the space nearest its middle."""
    if len(text) <= 20 or " " not in text:
        return [text]
    spaces = [k for k, c in enumerate(text) if c == " "]
    cut = min(spaces, key=lambda k: abs(k - len(text) / 2))
    return [text[:cut], text[cut + 1:]]


def imaged_text_events(scene: dict[str, Any], acc: str, ass_time: Callable, ass_escape: Callable) -> list[str]:
    kind, p, s, e = scene["effect"], scene["params"], scene["start"], scene["end"]
    t0, t1 = ass_time(s), ass_time(e)
    out = []
    if kind == "product-flash":
        ink = ink_for(p["color"], p.get("ink"))
        lines = two_lines(p["text"])
        size = int(min(72, (W - 200) / (0.56 * max(len(l) for l in lines))))
        title = "\\N".join(ass_escape(l) for l in lines)
        out.append(f"Dialogue: 2,{t0},{t1},Text,,0,0,0,,{{\\an5\\pos(540,{PANEL_TITLE_Y}){own_font(p, True)}\\fs{size}\\c{ink}\\bord0\\shad0"
                   f"\\fad({int(FADE * 1000)},{int(FADE * 1000)})}}{title}")
        if p.get("caption"):
            top = PRODUCT_CARD[2] + PRODUCT_CARD[1]
            out.append(f"Dialogue: 2,{t0},{t1},Text,,0,0,0,,{{\\an5\\pos(540,{top + 36}){own_font(p)}\\fs30\\c{ink}\\bord0\\shad0"
                       f"\\alpha&H40&\\fad({int(FADE * 1000)},{int(FADE * 1000)})}}{ass_escape(p['caption'])}")
    elif kind == "picture-list":
        ink = ink_for(p["color"], p.get("ink"))
        num = acc if is_light(p["color"]) else ink
        width = LIST_CARD[2] - LIST_X - 30
        size = int(min(46, width / (0.5 * max(len(i) + 4 for i in p["items"]))))
        for k, (item, at) in enumerate(zip(p["items"], p["at"])):
            y = LIST_TOP + k * LIST_STEP
            out.append(f"Dialogue: 2,{ass_time(at)},{t1},Text,,0,0,0,,{{\\an4\\move({LIST_X},{y + 16},{LIST_X},{y},0,200)"
                       f"{own_font(p)}\\fs{size}\\c{ink}\\bord0\\shad0\\fad(180,{int(FADE * 1000)})}}{{\\c{num}}}[{k + 1}]{{\\c{ink}}} "
                       f"{ass_escape(item)}")
    elif kind == "square-product" and p.get("text"):
        plate = p.get("color", DEFAULT_BG)
        out.append(f"Dialogue: 3,{ass_time(s + 0.4)},{t1},Box,,0,0,0,,{{\\an5\\pos(540,{PLATE_Y}){own_font(p, True) or FN_HEAVY}\\fs64"
                   f"\\c{ink_for(plate, p.get('ink'))}\\3c{ass_color(plate)}\\bord18\\shad0\\fad(200,{int(FADE * 1000)})}}"
                   f"«{ass_escape(p['text'])}»")
    return out


def negative_mask_ass(scenes: list[dict[str, Any]], ass_time: Callable, ass_escape: Callable) -> str | None:
    """«Негатив у літерах»: white letters on black — the mask through which the negative picture shows."""
    events = []
    for scene in scenes:
        if scene["effect"] not in MASKED:
            continue
        p = scene["params"]
        size = text_size(scene["effect"], p["text"])
        events.append(f"Dialogue: 2,{ass_time(scene['start'])},{ass_time(scene['end'])},Mask,,0,0,0,,{{\\an5"
                      f"\\pos(540,{slot_y(scene, p.get('slot', 'top'))}){fn(p['font'])}\\fs{size}\\fscx115\\fscy115"
                      f"\\t(0,160,\\fscx100\\fscy100)\\fad(80,150)}}{ass_escape(p['text'])}")
    if not events:
        return None
    return ("[Script Info]\nScriptType: v4.00+\nPlayResX: 1080\nPlayResY: 1920\nWrapStyle: 2\nScaledBorderAndShadow: yes\n\n"
            "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, "
            "Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, "
            "MarginR, MarginV, Encoding\n"
            f"Style: Mask,{FONT_HEAVY},120,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,5,60,60,0,1\n\n"
            "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
            + "\n".join(events) + "\n")


def negative_chain(video: str, label: str, mask_path: str, width: int, height: int, fps: int, duration: float) -> list[str]:
    """The picture in negative colours, shown only inside the letters of the mask."""
    return [f"[{video}]split=2[{label}a][{label}b]",
            f"[{label}b]format=rgb24,negate,format=rgba[{label}n]",
            f"color=c=black:s={width}x{height}:r={fps}:d={duration + 0.1:.3f},ass='{mask_path}',format=gray[{label}m]",
            f"[{label}n][{label}m]alphamerge[{label}k]",
            f"[{label}a][{label}k]overlay=0:0:eof_action=pass,format=yuv420p[{label}]"]


# ---------------------------------------------------------------- previews («Примірка ефектів»)

PREVIEW_LEN = 3.2           # seconds of the person's video per sample
SAMPLES = {                 # placeholder text, shown as an example only; real text comes from the person
    "checklist": {"items": ["Крок перший", "Крок другий", "Крок третій"]},
    "typewriter": {"text": "Тут ваша фраза"},
    "punch": {"text": "Слово"},
    "marker": {"text": "Головна фраза"},
    "word-swap": {"text": "було", "text2": "стало"},
    "font-flicker": {"text": "Слово"},
    "double-word": {"text": "Слово"},
    "number-badge": {"text": "#1"},
    "negative-text": {"text": "СЛОВО"},
    "circle": {"color": DEFAULT_BG},
    "square": {"color": DEFAULT_BG},
    "bg-only": {"text": "Головна думка", "color": "#111111"},
    "split": {"color": DEFAULT_BG, "side": "right"},   # the render gets a placeholder card as `path`
    "cta-reminder": {"text": "Пишіть у коментарях слово"},
    # the preview command adds placeholder pictures as `paths` / `path`
    "product-flash": {"text": "Тема вашого ролика", "caption": "ваш продукт", "color": DEFAULT_BG},
    "picture-list": {"items": ["Перший пункт", "Другий пункт", "Третій пункт"], "color": DEFAULT_BG},
    "square-product": {"text": "СЛОВО", "color": DEFAULT_BG},
}
PLACEHOLDER_SIZE = {"product-flash": ((300, 520), 3), "picture-list": ((330, 420), 3), "square-product": ((1080, 2400), 1)}


def preview_window(timeline: list[dict[str, float]], at: float, length: float = PREVIEW_LEN) -> tuple[float, float]:
    """(final start, source start) of a continuous piece of `length` seconds at or nearest after/before `at`."""
    offset, runs = 0.0, []
    for seg in timeline:
        seg_len = seg["end"] - seg["start"]
        if runs and abs(runs[-1][3] - seg["start"]) < 1e-6:
            runs[-1] = (runs[-1][0], offset + seg_len, runs[-1][2], seg["end"])
        else:
            runs.append((offset, offset + seg_len, seg["start"], seg["end"]))
        offset += seg_len
    fits = [r for r in runs if r[1] - r[0] >= length]
    if not fits:
        raise ValueError(f"no continuous take of {length:.1f} s in this cut")
    best = min(fits, key=lambda r: 0 if r[0] <= at <= r[1] - length else min(abs(at - r[0]), abs(at - (r[1] - length))))
    start = min(max(at, best[0]), best[1] - length)
    return round(start, 3), round(best[2] + start - best[0], 3)


def preview_plan(plan: dict[str, Any], kind: str, source_start: float, source_duration: float) -> dict[str, Any]:
    """A short plan that keeps only [source_start, source_start + PREVIEW_LEN] and shows one sample effect."""
    cuts = []
    if source_start > 0.02:
        cuts.append({"start": 0.0, "end": round(source_start, 3)})
    end = source_start + PREVIEW_LEN
    if source_duration - end > 0.02:
        cuts.append({"start": round(end, 3), "end": round(source_duration, 3)})
    look = {k: v for k, v in (plan.get("look") or {}).items() if k not in ("sfx",)}
    effect = {"type": kind, "start": 0.3, "end": PREVIEW_LEN - 0.2, **SAMPLES[kind]}
    if kind == "punch":
        effect["end"] = 1.8
    return {"version": 1, "fps": int(plan.get("fps", 30)), "cuts": cuts, "zoom_events": [], "titles": [],
            "inserts": [], "look": look, "effects": [effect]}


# ---------------------------------------------------------------- proposals

ORDINALS = re.compile(r"^(по-?перше|по-?друге|по-?третє|по-?четверте|перше|друге|третє|четверте|п'яте|"
                      r"first|second|third|fourth|fifth|firstly|secondly|thirdly)$", re.I)
EMPHASIS = re.compile(r"^(головне|найголовніше|важливо|секрет|ключ|запам'ятайте|main|key|secret|remember|important)$", re.I)
NUMBER = re.compile(r"\d")
NEGATION = {"не", "not", "no"}
CONTRAST = {"а", "but", "and"}


def _words(transcript: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for seg in transcript.get("segments", []):
        for w in seg.get("words") or []:
            text = re.sub(r"[^\w%$'’-]", "", str(w.get("text", "")).strip()).replace("’", "'")
            if text:
                out.append({"t": float(w["start"]), "e": float(w["end"]), "w": text,
                            "stop": bool(re.search(r"[.,!?;:…]$", str(w.get("text", "")).strip()))})
    return out


def suggest(transcript: dict[str, Any], to_out: Callable[[float], float | None], output_duration: float,
            limit: int = 3) -> list[dict[str, Any]]:
    """First-pass proposals from the speaker's own words. Claude reviews them; the person decides."""
    words = _words(transcript)
    found: list[dict[str, Any]] = []

    def add(prio: int, kind: str, at: float, length: float, reason: str, **fields: Any) -> None:
        start = to_out(at)
        if start is None:
            return
        start = max(0.0, start - 0.08)
        end = min(output_duration, start + length)
        low = DURATION[kind][0] if DURATION.get(kind) else len(fields.get("items", [])) * 0.35 + 0.8
        if end - start >= low:
            found.append({"type": kind, "start": round(start, 2), "end": round(end, 2), "reason": reason,
                          "priority": prio, **fields})

    ords = [i for i, w in enumerate(words) if ORDINALS.match(w["w"])]
    if len(ords) >= 2 and words[ords[-1]]["t"] - words[ords[0]]["t"] < 30:
        def phrase(i: int) -> str:
            picked = []
            for w in words[i + 1:i + 4]:
                picked.append(w["w"])
                if w["stop"]:
                    break
            return " ".join(picked)[:24].strip()
        items = [phrase(i) for i in ords[:5]]
        dur = min(10.0, max(len(items) * 0.35 + 0.8, words[ords[-1]]["e"] - words[ords[0]]["t"] + 1.5))
        add(1, "checklist", words[ords[0]]["t"], dur, "людина перелічує кроки: пункти взято з її слів, перевірте формулювання",
            items=[i for i in items if i])
    for i, w in enumerate(words):
        if NUMBER.search(w["w"]) and len(w["w"]) <= 14:
            add(2, "punch", w["t"], 1.2, f"цифра в мові: «{w['w']}»", text=w["w"])
        if EMPHASIS.match(w["w"]) and i + 1 < len(words):
            text = " ".join(x["w"] for x in words[i + 1:i + 4])[:24]
            add(3, "bg-only", w["t"], 2.2, f"акцент на головній думці після «{w['w']}»", text=text, color=DEFAULT_BG)
        if w["w"].lower() in NEGATION and i + 3 < len(words):
            for j in range(i + 2, min(i + 6, len(words) - 1)):
                if words[j]["w"].lower() in CONTRAST:
                    a, b = words[i + 1]["w"][:18], words[j + 1]["w"][:18]
                    add(2, "word-swap", w["t"], max(1.4, words[j + 1]["e"] - w["t"] + 0.4),
                        f"протиставлення «не {a}, а {b}»", text=a, text2=b)
                    break
    found.sort(key=lambda x: (x["priority"], x["start"]))
    chosen: list[dict[str, Any]] = []
    for item in found:
        if all(item["start"] >= c["end"] + 1.5 or item["end"] + 1.5 <= c["start"] for c in chosen):
            chosen.append(item)
        if len(chosen) >= limit:
            break
    return sorted(chosen, key=lambda x: x["start"])
