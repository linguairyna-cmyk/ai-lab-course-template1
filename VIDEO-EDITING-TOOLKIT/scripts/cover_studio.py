"""Cover Studio: Reels covers (1080x1920 PNG) from a video frame, the participant's photo or a colour.

A cover spec (job/cover.json) holds a background and text blocks. Every block can be moved,
resized, re-coloured and given another font with `cover-edit`, then re-rendered as a PNG preview.
`check_layout` then verifies what the participant sees in the profile grid and under the Reels UI.

The cover text is the participant's own or a hook they chose; this module never writes text.
Pure Python + Pillow; video frames are extracted by video_toolkit.py with FFmpeg.
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageStat

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fonts"))
import font_library  # noqa: E402  (AI LAB font library: free fonts with і ї є ґ)

WIDTH, HEIGHT = 1080, 1920
SAFE_SIDE = 60
GRID_CROPS = {"3:4": 1440, "4:5": 1350, "1:1": 1080}   # visible height of a 1080-wide tile in the grid
REELS_UI_ZONES = [  # areas the Reels player covers (approximate, check in the app)
    {"name": "верхня панель", "box": (0, 0, WIDTH, 150)},
    {"name": "підпис і ім'я акаунта", "box": (0, 1500, WIDTH, HEIGHT)},
    {"name": "кнопки праворуч", "box": (930, 1000, WIDTH, HEIGHT)},
]
MIN_READABLE_SIZE = 48
BUILTIN_FONTS = {
    "title": "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "regular": "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "serif": "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
    "serif_regular": "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
    "script": "~/.local/share/fonts/GreatVibes-Regular.ttf",
}
TEXT_FIELDS = {"id", "text", "font", "size", "color", "x", "y", "align", "max_width", "line_spacing",
               "outline", "outline_color", "box", "uppercase", "shadow", "weight"}
ALIGNS = {"left", "center", "right"}


class CoverError(ValueError):
    """Invalid cover spec or edit; the message is shown to the operator."""


# ---------- spec ----------

def default_text(text_id: str, text: str) -> dict[str, Any]:
    return {"id": text_id, "text": text, "font": "title", "size": 96, "color": "#FFFFFF",
            "x": WIDTH // 2, "y": 760, "align": "center", "max_width": WIDTH - 2 * 90,
            "line_spacing": 1.12, "outline": 0}


def validate_spec(spec: dict[str, Any]) -> None:
    if not isinstance(spec, dict) or spec.get("version") != 1:
        raise CoverError('cover spec must be a JSON object with "version": 1')
    unknown = set(spec) - {"version", "background", "focus", "zoom", "darken", "gradient", "grid_crop",
                           "texts", "note"}
    if unknown:
        raise CoverError(f"cover spec has unknown fields: {', '.join(sorted(unknown))}")
    bg = spec.get("background")
    if not isinstance(bg, dict) or bg.get("type") not in {"video_frame", "image", "color"}:
        raise CoverError('background must be {"type": "video_frame" | "image" | "color", ...}')
    if bg["type"] == "video_frame" and (not isinstance(bg.get("video"), str) or not isinstance(bg.get("at"), (int, float))):
        raise CoverError('video_frame background needs "video" and "at" (seconds)')
    if bg["type"] == "image" and not isinstance(bg.get("path"), str):
        raise CoverError('image background needs "path"')
    if bg["type"] == "color" and not isinstance(bg.get("color"), str):
        raise CoverError('color background needs "color"')
    focus = spec.get("focus", {"x": 0.5, "y": 0.5})
    if not isinstance(focus, dict) or not all(0 <= float(focus.get(k, 0.5)) <= 1 for k in ("x", "y")):
        raise CoverError("focus x and y must be between 0 and 1")
    if not 1.0 <= float(spec.get("zoom", 1.0)) <= 3.0:
        raise CoverError("zoom must be between 1.0 and 3.0")
    if not 0 <= float(spec.get("darken", 0)) <= 0.8:
        raise CoverError("darken must be between 0 and 0.8")
    if spec.get("gradient") not in (None, "top", "bottom"):
        raise CoverError('gradient must be "top", "bottom" or absent')
    if spec.get("grid_crop", "3:4") not in GRID_CROPS:
        raise CoverError(f"grid_crop must be one of: {', '.join(GRID_CROPS)}")
    texts = spec.get("texts", [])
    if not isinstance(texts, list) or len(texts) > 8:
        raise CoverError("texts must be an array of at most 8 blocks")
    ids = set()
    for block in texts:
        if not isinstance(block, dict):
            raise CoverError("every text block must be an object")
        extra = set(block) - TEXT_FIELDS
        if extra:
            raise CoverError(f"text block {block.get('id')} has unknown fields: {', '.join(sorted(extra))}")
        if not isinstance(block.get("id"), str) or not block["id"] or block["id"] in ids:
            raise CoverError("every text block needs a unique id")
        ids.add(block["id"])
        if not isinstance(block.get("text"), str) or not block["text"].strip():
            raise CoverError(f"text block {block['id']} has no text")
        size = block.get("size", 96)
        if isinstance(size, bool) or not isinstance(size, int) or not 24 <= size <= 320:
            raise CoverError(f"text block {block['id']}: size must be an integer 24–320")
        if block.get("align", "center") not in ALIGNS:
            raise CoverError(f"text block {block['id']}: align must be left, center or right")
        for key in ("x", "y"):
            value = block.get(key, 0)
            if isinstance(value, bool) or not isinstance(value, int) or not -WIDTH <= value <= 2 * HEIGHT:
                raise CoverError(f"text block {block['id']}: {key} must be an integer (pixels)")
        weight = block.get("weight", 400)
        if isinstance(weight, bool) or not isinstance(weight, int) or not 100 <= weight <= 900:
            raise CoverError(f"text block {block['id']}: weight must be an integer 100–900")
        if not 0 <= int(block.get("outline", 0)) <= 16:
            raise CoverError(f"text block {block['id']}: outline must be 0–16")
        box = block.get("box")
        if box is not None and (not isinstance(box, dict) or set(box) - {"color", "opacity", "padding", "radius"}):
            raise CoverError(f"text block {block['id']}: box must be {{color, opacity, padding, radius}}")


# ---------- colours and fonts ----------

def parse_color(value: Any, tokens: dict[str, Any] | None = None) -> tuple[int, int, int]:
    if isinstance(value, str) and tokens and value in (tokens.get("colors") or {}):
        value = tokens["colors"][value]
    if not isinstance(value, str) or not value.startswith("#") or len(value) not in (4, 7):
        raise CoverError(f"colour must be #RGB or #RRGGBB (or a design-token colour name): {value!r}")
    hex_value = value[1:]
    if len(hex_value) == 3:
        hex_value = "".join(ch * 2 for ch in hex_value)
    try:
        return tuple(int(hex_value[i:i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]
    except ValueError as exc:
        raise CoverError(f"invalid colour: {value!r}") from exc


def font_choices(tokens: dict[str, Any] | None = None) -> dict[str, str]:
    """Named fonts: built-ins, the AI LAB font library (montserrat, lora, caveat, ...) and the approved
    design-token fonts (heading, body, script)."""
    choices = dict(BUILTIN_FONTS)
    for key in font_library.fonts():
        choices[key] = str(font_library.font_file(key))
    for name, entry in ((tokens or {}).get("fonts") or {}).items():
        if isinstance(entry, dict) and entry.get("file"):
            choices[name] = entry["file"]
    return choices


def resolve_font(name: str, base_dir: Path, tokens: dict[str, Any] | None = None) -> Path:
    choices = font_choices(tokens)
    raw = choices.get(name, name)
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = (base_dir / path).resolve()
    if not path.is_file():
        if name in choices:
            raise CoverError(f"font '{name}' is not installed here ({raw}); run setup_cloud_environment.sh "
                             f"or choose another font")
        raise CoverError(f"font not found: {name}. Use one of: {', '.join(sorted(choices))} or a .ttf/.otf file")
    if path.suffix.lower() not in {".ttf", ".otf", ".ttc"}:
        raise CoverError(f"font must be a .ttf, .otf or .ttc file: {path.name}")
    return path


def _set_weight(font: ImageFont.FreeTypeFont, weight: int) -> None:
    """Variable fonts (most of the library) get the weight on their wght axis; static fonts stay as they are."""
    try:
        axes = font.get_variation_axes()
    except (OSError, AttributeError):
        return
    values = []
    for axis in axes:
        name = axis.get("name", b"")
        name = name.decode() if isinstance(name, bytes) else str(name)
        if name.lower() == "weight":
            values.append(min(max(weight, axis["minimum"]), axis["maximum"]))
        else:
            values.append(axis["default"])
    if values:
        font.set_variation_by_axes(values)


# ---------- layout ----------

def _wrap(text: str, font: ImageFont.FreeTypeFont, max_width: int) -> list[str]:
    lines: list[str] = []
    for paragraph in text.split("\n"):
        words = paragraph.split()
        if not words:
            lines.append("")
            continue
        current = words[0]
        for word in words[1:]:
            candidate = f"{current} {word}"
            if font.getlength(candidate) <= max_width:
                current = candidate
            else:
                lines.append(current)
                current = word
        lines.append(current)
    return lines


def layout_block(block: dict[str, Any], base_dir: Path, tokens: dict[str, Any] | None = None) -> dict[str, Any]:
    """Measure one block: wrapped lines and the bounding box (x0, y0, x1, y1) on the 1080x1920 canvas."""
    font_path = resolve_font(block.get("font", "title"), base_dir, tokens)
    size = int(block.get("size", 96))
    font = ImageFont.truetype(str(font_path), size)
    _set_weight(font, int(block.get("weight", 400)))
    text = block["text"].upper() if block.get("uppercase") else block["text"]
    max_width = int(block.get("max_width", WIDTH - 2 * 90))
    lines = _wrap(text, font, max_width)
    ascent, descent = font.getmetrics()
    line_height = int(round((ascent + descent) * float(block.get("line_spacing", 1.12))))
    widths = [font.getlength(line) for line in lines]
    block_w = int(math.ceil(max(widths) if widths else 0))
    block_h = line_height * (len(lines) - 1) + ascent + descent
    align = block.get("align", "center")
    x = int(block.get("x", WIDTH // 2))
    x0 = {"left": x, "center": x - block_w // 2, "right": x - block_w}[align]
    y0 = int(block.get("y", 760))
    outline = int(block.get("outline", 0))
    pad = int((block.get("box") or {}).get("padding", 0)) if block.get("box") else 0
    grow = max(outline, pad)
    return {"id": block["id"], "font": font, "font_path": str(font_path), "lines": lines, "widths": widths,
            "line_height": line_height, "align": align, "x": x, "x0": x0, "y0": y0,
            "text_box": (x0, y0, x0 + block_w, y0 + block_h),
            "box": (x0 - grow, y0 - grow, x0 + block_w + grow, y0 + block_h + grow)}


def _fit_background(image: Image.Image, focus: dict[str, Any], zoom: float) -> Image.Image:
    image = image.convert("RGB")
    scale = max(WIDTH / image.width, HEIGHT / image.height) * zoom
    resized = image.resize((max(WIDTH, round(image.width * scale)), max(HEIGHT, round(image.height * scale))),
                           Image.LANCZOS)
    fx, fy = float(focus.get("x", 0.5)), float(focus.get("y", 0.5))
    left = min(max(0, round(resized.width * fx - WIDTH / 2)), resized.width - WIDTH)
    top = min(max(0, round(resized.height * fy - HEIGHT / 2)), resized.height - HEIGHT)
    return resized.crop((left, top, left + WIDTH, top + HEIGHT))


def render_background(spec: dict[str, Any], background_image: Path | None,
                      tokens: dict[str, Any] | None = None) -> Image.Image:
    bg = spec["background"]
    if bg["type"] == "color":
        canvas = Image.new("RGB", (WIDTH, HEIGHT), parse_color(bg["color"], tokens))
    else:
        if background_image is None or not background_image.is_file():
            raise CoverError("background image is missing")
        with Image.open(background_image) as source:
            canvas = _fit_background(source, spec.get("focus", {}), float(spec.get("zoom", 1.0)))
    darken = float(spec.get("darken", 0))
    if darken and not spec.get("gradient"):
        canvas = Image.blend(canvas, Image.new("RGB", canvas.size, (0, 0, 0)), darken)
    elif darken:
        mask = Image.linear_gradient("L").resize(canvas.size)  # black at top -> white at bottom
        if spec["gradient"] == "top":
            mask = mask.transpose(Image.FLIP_TOP_BOTTOM)
        mask = mask.point(lambda v: int(v * darken))
        canvas = Image.composite(Image.new("RGB", canvas.size, (0, 0, 0)), canvas, mask)
    return canvas


def render(spec: dict[str, Any], base_dir: Path, background_image: Path | None,
           tokens: dict[str, Any] | None = None) -> tuple[Image.Image, Image.Image, list[dict[str, Any]]]:
    """Return (cover, background-only, layouts)."""
    validate_spec(spec)
    background = render_background(spec, background_image, tokens)
    cover = background.copy().convert("RGBA")
    layouts = []
    for block in spec.get("texts", []):
        layout = layout_block(block, base_dir, tokens)
        layout["color"] = parse_color(block.get("color", "#FFFFFF"), tokens)
        layout["outline"] = int(block.get("outline", 0))
        layout["outline_color"] = parse_color(block.get("outline_color", "#000000"), tokens)
        box = block.get("box")
        layer = Image.new("RGBA", cover.size, (0, 0, 0, 0))
        draw = ImageDraw.Draw(layer)
        if box:
            alpha = int(255 * float(box.get("opacity", 1.0)))
            layout["box_color"] = parse_color(box.get("color", "#000000"), tokens)
            draw.rounded_rectangle(layout["box"], radius=int(box.get("radius", 0)),
                                   fill=(*layout["box_color"], alpha))
        if block.get("shadow"):
            shadow = Image.new("RGBA", cover.size, (0, 0, 0, 0))
            _draw_lines(ImageDraw.Draw(shadow), layout, offset=(0, max(3, layout["font"].size // 24)),
                        fill=(0, 0, 0, 160), outline=0)
            layer = Image.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(6)), layer)
            draw = ImageDraw.Draw(layer)
        _draw_lines(draw, layout, offset=(0, 0), fill=(*layout["color"], 255), outline=layout["outline"],
                    outline_fill=(*layout["outline_color"], 255))
        cover = Image.alpha_composite(cover, layer)
        layouts.append(layout)
    return cover.convert("RGB"), background, layouts


def _draw_lines(draw: ImageDraw.ImageDraw, layout: dict[str, Any], *, offset: tuple[int, int], fill: tuple,
                outline: int, outline_fill: tuple = (0, 0, 0, 255)) -> None:
    block_w = layout["text_box"][2] - layout["text_box"][0]
    for number, (line, width) in enumerate(zip(layout["lines"], layout["widths"])):
        if layout["align"] == "left":
            x = layout["x0"]
        elif layout["align"] == "right":
            x = layout["x0"] + block_w - width
        else:
            x = layout["x0"] + (block_w - width) / 2
        y = layout["y0"] + number * layout["line_height"]
        draw.text((x + offset[0], y + offset[1]), line, font=layout["font"], fill=fill,
                  stroke_width=outline, stroke_fill=outline_fill if outline else None)


# ---------- checks ----------

def grid_window(spec: dict[str, Any]) -> tuple[int, int, int, int]:
    visible = GRID_CROPS[spec.get("grid_crop", "3:4")]
    top = (HEIGHT - visible) // 2
    return (0, top, WIDTH, top + visible)


def _luminance(rgb: tuple[float, float, float]) -> float:
    def channel(value: float) -> float:
        value /= 255
        return value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4
    r, g, b = (channel(v) for v in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    la, lb = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def _overlaps(a: tuple, b: tuple) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def check_layout(spec: dict[str, Any], background: Image.Image, layouts: list[dict[str, Any]]) -> list[dict[str, str]]:
    """PASS/WARN/FAIL checks in Ukrainian. FAIL must be fixed before showing the cover."""
    results: list[dict[str, str]] = []

    def add(status: str, check: str, detail: str) -> None:
        results.append({"status": status, "check": check, "detail": detail})

    grid = grid_window(spec)
    if not layouts:
        add("WARN", "текст", "на обкладинці немає тексту")
    for layout in layouts:
        name = f"«{layout['id']}»"
        x0, y0, x1, y1 = layout["box"]
        if x0 < 0 or y0 < 0 or x1 > WIDTH or y1 > HEIGHT:
            add("FAIL", "у межах кадру", f"{name} виходить за край обкладинки ({x0},{y0})–({x1},{y1})")
        elif x0 < SAFE_SIDE or x1 > WIDTH - SAFE_SIDE:
            add("WARN", "відступи", f"{name} ближче ніж {SAFE_SIDE} px до бокового краю")
        else:
            add("PASS", "у межах кадру", f"{name} повністю в кадрі")
        if y0 < grid[1] or y1 > grid[3]:
            add("FAIL", f"сітка профілю {spec.get('grid_crop', '3:4')}",
                f"{name} обріжеться в сітці профілю: видно лише y {grid[1]}–{grid[3]}, а текст {y0}–{y1}")
        else:
            add("PASS", f"сітка профілю {spec.get('grid_crop', '3:4')}", f"{name} видно в сітці")
        for zone in REELS_UI_ZONES:
            if _overlaps(layout["box"], zone["box"]):
                add("WARN", "інтерфейс Reels", f"{name} заходить у зону «{zone['name']}» — у плеєрі його може закрити")
        size = layout["font"].size
        if size < MIN_READABLE_SIZE:
            add("WARN", "розмір у сітці", f"{name}: {size} px — у плитці сітки (третина екрана) буде дрібно")
        if layout.get("box_color") is not None:
            under = layout["box_color"]
        else:
            crop = background.crop(tuple(max(0, v) for v in (x0, y0, min(WIDTH, x1), min(HEIGHT, y1))))
            under = tuple(ImageStat.Stat(crop.convert("RGB")).mean) if crop.width and crop.height else (0, 0, 0)
        ratio = contrast_ratio(layout["color"], under)
        if ratio < 3 and layout["outline"] < 3:
            add("WARN", "контраст", f"{name}: контраст {ratio:.1f}:1 — додай плашку, обведення, затемнення або інший колір")
        else:
            add("PASS", "контраст", f"{name}: {ratio:.1f}:1" + (" (з обведенням)" if ratio < 3 else ""))
    for i, a in enumerate(layouts):
        for b in layouts[i + 1:]:
            if _overlaps(a["text_box"], b["text_box"]):
                add("WARN", "накладання", f"«{a['id']}» і «{b['id']}» накладаються")
    return results


def guides_image(cover: Image.Image, spec: dict[str, Any], layouts: list[dict[str, Any]]) -> Image.Image:
    """Cover with guides (left, 540x960) + how the tile looks in the profile grid (right)."""
    marked = cover.convert("RGBA")
    overlay = Image.new("RGBA", marked.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    for zone in REELS_UI_ZONES:
        draw.rectangle(zone["box"], fill=(255, 40, 40, 70))
    grid = grid_window(spec)
    draw.rectangle((0, 0, WIDTH, grid[1]), fill=(0, 0, 0, 120))
    draw.rectangle((0, grid[3], WIDTH, HEIGHT), fill=(0, 0, 0, 120))
    draw.rectangle(grid, outline=(0, 220, 255, 255), width=6)
    label_font = ImageFont.truetype(BUILTIN_FONTS["title"], 34)
    for layout in layouts:
        draw.rectangle(layout["box"], outline=(255, 230, 0, 255), width=4)
        draw.text((layout["box"][0] + 6, max(0, layout["box"][1] - 42)), layout["id"], font=label_font,
                  fill=(255, 230, 0, 255), stroke_width=3, stroke_fill=(0, 0, 0, 255))
    marked = Image.alpha_composite(marked, overlay).convert("RGB").resize((540, 960), Image.LANCZOS)
    tile_w = 300
    tile = cover.crop(grid).resize((tile_w, round(tile_w * (grid[3] - grid[1]) / WIDTH)), Image.LANCZOS)
    sheet = Image.new("RGB", (540 + 40 + tile_w + 40, 960), (245, 245, 245))
    sheet.paste(marked, (0, 0))
    sheet.paste(tile, (540 + 40, 120))
    note = ImageDraw.Draw(sheet)
    small = ImageFont.truetype(BUILTIN_FONTS["regular"], 22)
    note.text((540 + 40, 40), "У сітці профілю", font=small, fill=(30, 30, 30))
    note.text((540 + 40, 72), f"(обрізання {spec.get('grid_crop', '3:4')})", font=small, fill=(90, 90, 90))
    note.text((540 + 40, 140 + tile.height), "Блакитна рамка —\nвидно в сітці.\n\nЧервоне — інтерфейс\nReels.\n\n"
              "Жовте — текстові\nблоки.", font=small, fill=(60, 60, 60), spacing=6)
    return sheet


def report_markdown(results: list[dict[str, str]], spec_path: str) -> str:
    counts = {s: sum(1 for r in results if r["status"] == s) for s in ("FAIL", "WARN", "PASS")}
    lines = [f"# Перевірка обкладинки", "", f"Файл: `{spec_path}`", "",
             f"FAIL: {counts['FAIL']} · WARN: {counts['WARN']} · PASS: {counts['PASS']}", "",
             "| Статус | Перевірка | Деталі |", "|---|---|---|"]
    order = {"FAIL": 0, "WARN": 1, "PASS": 2}
    for item in sorted(results, key=lambda r: order[r["status"]]):
        lines.append(f"| {item['status']} | {item['check']} | {item['detail']} |")
    lines += ["", "Зони інтерфейсу Reels і обрізання сітки приблизні: остаточно перевір у застосунку Instagram."]
    return "\n".join(lines) + "\n"


# ---------- edits ----------

def _block(spec: dict[str, Any], text_id: str) -> dict[str, Any]:
    for block in spec.get("texts", []):
        if block.get("id") == text_id:
            return block
    ids = ", ".join(b.get("id", "?") for b in spec.get("texts", [])) or "немає"
    raise CoverError(f"no text block '{text_id}' (є: {ids})")


def apply_edits(spec: dict[str, Any], text_id: str | None, *, add: str | None = None, remove: bool = False,
                text: str | None = None, move: list[str] | None = None, place: str | None = None,
                halign: str | None = None, size: str | None = None, font: str | None = None,
                color: str | None = None, outline: int | None = None, box: str | None = None,
                width: int | None = None, base_dir: Path | None = None,
                tokens: dict[str, Any] | None = None, weight: int | None = None) -> list[str]:
    """Change one text block in place; returns a human-readable change list (Ukrainian)."""
    changes: list[str] = []
    spec.setdefault("texts", [])
    if add is not None:
        if not text_id:
            raise CoverError("give --text ID for the new block")
        if any(b.get("id") == text_id for b in spec["texts"]):
            raise CoverError(f"text block '{text_id}' already exists")
        spec["texts"].append(default_text(text_id, add))
        changes.append(f"додано блок «{text_id}»")
    if not text_id:
        raise CoverError("give --text ID")
    if remove:
        spec["texts"] = [b for b in spec["texts"] if b.get("id") != text_id]
        return changes + [f"видалено блок «{text_id}»"]
    block = _block(spec, text_id)
    if text is not None:
        if not text.strip():
            raise CoverError("text must not be empty")
        block["text"] = text.replace("\\n", "\n")
        changes.append("змінено текст")
    if font is not None:
        if base_dir is not None:
            resolve_font(font, base_dir, tokens)
        block["font"] = font
        changes.append(f"шрифт: {font}")
    if weight is not None:
        if not 100 <= weight <= 900:
            raise CoverError("weight must be 100–900")
        block["weight"] = weight
        changes.append(f"товщина: {weight}")
    if size is not None:
        current = int(block.get("size", 96))
        value = size.strip()
        if value.startswith(("+", "-")):
            new = current + int(value)
        elif value.lower().startswith(("x", "×", "*")):
            new = round(current * float(value[1:].replace(",", ".")))
        elif value.endswith("%"):
            new = round(current * (1 + float(value[:-1].replace(",", ".")) / 100))
        else:
            new = int(value)
        if not 24 <= new <= 320:
            raise CoverError(f"size {new} is outside 24–320")
        block["size"] = new
        changes.append(f"розмір: {current} → {new}")
    if color is not None:
        parse_color(color, tokens)
        block["color"] = color
        changes.append(f"колір: {color}")
    if outline is not None:
        if not 0 <= outline <= 16:
            raise CoverError("outline must be 0–16")
        block["outline"] = outline
        changes.append(f"обведення: {outline}")
    if width is not None:
        if not 200 <= width <= WIDTH:
            raise CoverError(f"width must be 200–{WIDTH}")
        block["max_width"] = width
        changes.append(f"ширина рядка: {width}")
    if box is not None:
        if box == "off":
            block.pop("box", None)
            changes.append("плашку прибрано")
        else:
            parse_color(box, tokens)
            block["box"] = {"color": box, "opacity": 0.9, "padding": 28, "radius": 18}
            changes.append(f"плашка: {box}")
    if halign is not None:
        presets = {"left": (90, "left"), "center": (WIDTH // 2, "center"), "right": (WIDTH - 90, "right")}
        if halign not in presets:
            raise CoverError("--align must be left, center or right")
        block["x"], block["align"] = presets[halign]
        changes.append(f"вирівнювання: {halign}")
    if place is not None:
        if base_dir is None:
            raise CoverError("internal: base_dir is needed to place a block")
        layout = layout_block(block, base_dir, tokens)
        height = layout["box"][3] - layout["box"][1]
        top, bottom = grid_window(spec)[1], grid_window(spec)[3]
        margin = 80
        targets = {"top": top + margin, "middle": (HEIGHT - height) // 2, "bottom": bottom - margin - height}
        if place not in targets:
            raise CoverError("--place must be top, middle or bottom")
        block["y"] = int(targets[place] + (block.get("y", 0) - layout["box"][1]))
        changes.append(f"позиція: {place} (у видимій частині сітки)")
    for step in move or []:
        try:
            direction, amount = step.split(":") if ":" in step else (step, "40")
            pixels = int(amount)
        except ValueError as exc:
            raise CoverError(f"--move expects DIRECTION:PIXELS, e.g. up:40 (got {step!r})") from exc
        if direction not in {"up", "down", "left", "right"} or not 1 <= pixels <= 1000:
            raise CoverError("--move direction must be up, down, left or right, pixels 1–1000")
        if direction in {"up", "down"}:
            block["y"] = int(block.get("y", 760)) + (pixels if direction == "down" else -pixels)
        else:
            block["x"] = int(block.get("x", WIDTH // 2)) + (pixels if direction == "right" else -pixels)
        label = {"up": "вгору", "down": "вниз", "left": "ліворуч", "right": "праворуч"}[direction]
        changes.append(f"зсув {label} на {pixels} px")
    validate_spec(spec)
    return changes


def load_tokens(path: Path | None) -> dict[str, Any] | None:
    if path is None:
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("status") != "approved":
        raise CoverError(f"design tokens {path} are not approved (status: {data.get('status')!r})")
    return data
