#!/usr/bin/env python3
"""Matte-based Motion Effects: per-frame compositing on top of the person matte.

Layer order for every frame inside the effect window:
    background (original frame, or a replacement) -> behind-layer graphics
    -> person (original pixels through the matte) -> front graphics
Subtitles (ASS) and preview labels are burned afterwards by FFmpeg in motion_effects.py.

Everything here is deterministic and driven only by the frame time `t` (seconds from the start
of the rendered window), the source frame and its matte, so it can be unit-tested with a
synthetic frame + synthetic mask without the segmentation model.

Dependencies: numpy, opencv-python-headless, Pillow (requirements-matte.txt).
Fonts: OFL fonts from setup_cloud_environment.sh (Montserrat, Playfair Display, Caveat, Oswald) in
~/.local/share/fonts; DejaVu (system) is the fallback, so tests run without downloads.
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

WIDTH, HEIGHT, FPS = 1080, 1920, 30
SAFE_TOP, SAFE_BOTTOM, SAFE_RIGHT = 220, 380, 140
SAFE_LEFT = 40
# Big background type lives in the upper half, clear of the right-hand button column (which sits
# lower on the screen), so it may use the full width minus this margin on both sides.
TOP_ZONE_MARGIN = 50
MIN_VISIBLE = 0.7   # behind-the-person text must stay at least this visible to remain readable
ENTRANCE, EXIT = 0.3, 0.25

FONT_DIRS = [Path.home() / ".local" / "share" / "fonts", Path("/usr/share/fonts/truetype/dejavu"),
             Path("/usr/share/fonts/truetype")]
FONT_ROLES: dict[str, list[tuple[str, str | None]]] = {
    "display": [("Montserrat[wght].ttf", "Black"), ("DejaVuSans-Bold.ttf", None)],
    "bold": [("Montserrat[wght].ttf", "Bold"), ("DejaVuSans-Bold.ttf", None)],
    "text": [("Montserrat[wght].ttf", "SemiBold"), ("DejaVuSans.ttf", None)],
    "serif": [("PlayfairDisplay[wght].ttf", "Black"), ("DejaVuSerif-Bold.ttf", None)],
    "condensed": [("Oswald[wght].ttf", "Bold"), ("DejaVuSansCondensed-Bold.ttf", None), ("DejaVuSans-Bold.ttf", None)],
    "marker": [("Caveat[wght].ttf", "Bold"), ("DejaVuSans-Bold.ttf", None)],
}


class EffectInputError(ValueError):
    """Raised for unusable effect inputs (missing images, hidden text...)."""


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def find_font_file(name: str) -> Path | None:
    for folder in FONT_DIRS:
        candidate = folder / name
        if candidate.is_file():
            return candidate
    return None


def load_font(role: str, size: int) -> tuple[ImageFont.FreeTypeFont, str]:
    for name, variation in FONT_ROLES[role]:
        path = find_font_file(name)
        if not path:
            continue
        font = ImageFont.truetype(str(path), size)
        if variation:
            try:
                font.set_variation_by_name(variation)
            except (OSError, ValueError):
                pass
        return font, path.name
    return ImageFont.load_default(size), "PIL default"


def fonts_report() -> dict[str, str]:
    return {role: load_font(role, 20)[1] for role in FONT_ROLES}


def hex_rgb(value: str) -> tuple[int, int, int]:
    value = value.strip().lstrip("#")
    if len(value) != 6 or any(c not in "0123456789abcdefABCDEF" for c in value):
        raise EffectInputError(f"Colour must be #RRGGBB, got {value!r}")
    return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]


def clamp01(x: float) -> float:
    return 0.0 if x < 0 else 1.0 if x > 1 else x


def ease_out_cubic(p: float) -> float:
    p = clamp01(p)
    return 1 - (1 - p) ** 3


def ease_out_back(p: float, s: float = 1.4) -> float:
    p = clamp01(p) - 1
    return 1 + (s + 1) * p ** 3 + s * p ** 2


def smoothstep(p: float) -> float:
    p = clamp01(p)
    return p * p * (3 - 2 * p)


def envelope(t: float, t0: float, t1: float, fade_in: float = ENTRANCE, fade_out: float = EXIT) -> float:
    if t < t0 or t > t1:
        return 0.0
    return min(smoothstep((t - t0) / fade_in), smoothstep((t1 - t) / fade_out))


def boil_seed(t: float, rate: float = 8.0) -> int:
    """Hand-drawn 'boil': the jitter pattern changes `rate` times per second (stop-motion feel)."""
    return int(math.floor(t * rate + 1e-6))


# Sprites are premultiplied float32 arrays: rgb*alpha (0..255) and alpha (0..1).

class Sprite:
    __slots__ = ("rgb", "a")

    def __init__(self, rgb: np.ndarray, a: np.ndarray):
        self.rgb, self.a = rgb, a

    @classmethod
    def from_pil(cls, image: Image.Image) -> "Sprite":
        arr = np.asarray(image.convert("RGBA"), dtype=np.float32)
        a = arr[..., 3] / 255.0
        return cls(arr[..., :3] * a[..., None], a)

    @property
    def size(self) -> tuple[int, int]:
        return self.a.shape[1], self.a.shape[0]

    def transformed(self, scale: float = 1.0, angle: float = 0.0) -> "Sprite":
        if abs(scale - 1) < 1e-3 and abs(angle) < 1e-3:
            return self
        w, h = self.size
        m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, scale)
        cos, sin = abs(m[0, 0]), abs(m[0, 1])
        nw, nh = int(h * sin + w * cos) + 2, int(h * cos + w * sin) + 2
        m[0, 2] += nw / 2 - w / 2
        m[1, 2] += nh / 2 - h / 2
        rgba = np.dstack([self.rgb, self.a])
        out = cv2.warpAffine(rgba, m, (nw, nh), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=0)
        return Sprite(out[..., :3], out[..., 3])


def blend(canvas: np.ndarray, sprite: Sprite, cx: float, cy: float, opacity: float = 1.0) -> None:
    """Alpha-blend a premultiplied sprite centred at (cx, cy) into a float32 canvas, in place."""
    if opacity <= 0.002:
        return
    w, h = sprite.size
    x0, y0 = int(round(cx - w / 2)), int(round(cy - h / 2))
    x1, y1 = x0 + w, y0 + h
    cx0, cy0 = max(0, x0), max(0, y0)
    cx1, cy1 = min(canvas.shape[1], x1), min(canvas.shape[0], y1)
    if cx0 >= cx1 or cy0 >= cy1:
        return
    sx0, sy0 = cx0 - x0, cy0 - y0
    sx1, sy1 = sx0 + (cx1 - cx0), sy0 + (cy1 - cy0)
    a = sprite.a[sy0:sy1, sx0:sx1, None] * opacity
    roi = canvas[cy0:cy1, cx0:cx1]
    roi *= (1 - a)
    roi += sprite.rgb[sy0:sy1, sx0:sx1] * opacity


def text_sprite(text: str, font: ImageFont.FreeTypeFont, fill: tuple[int, int, int], *, stroke: int = 0,
                stroke_fill: tuple[int, int, int] = (0, 0, 0), pad: int = 8, shadow: float = 0.0,
                shadow_blur: int = 10) -> Sprite:
    box = font.getbbox(text, stroke_width=stroke)
    w, h = box[2] - box[0] + 2 * pad, box[3] - box[1] + 2 * pad
    extra = shadow_blur * 2 if shadow else 0
    image = Image.new("RGBA", (w + 2 * extra, h + 2 * extra), (0, 0, 0, 0))
    origin = (pad + extra - box[0], pad + extra - box[1])
    sprite_text = Image.new("RGBA", image.size, (0, 0, 0, 0))
    ImageDraw.Draw(sprite_text).text(origin, text, font=font, fill=fill + (255,), stroke_width=stroke,
                                     stroke_fill=stroke_fill + (255,))
    if shadow:
        alpha = np.asarray(sprite_text, dtype=np.float32)[..., 3]
        soft = cv2.GaussianBlur(alpha, (0, 0), shadow_blur) * shadow
        shadow_img = np.zeros(alpha.shape + (4,), np.uint8)
        shadow_img[..., 3] = np.clip(soft, 0, 255).astype(np.uint8)
        image = Image.alpha_composite(Image.fromarray(shadow_img, "RGBA"), sprite_text)
    else:
        image = sprite_text
    return Sprite.from_pil(image)


def label_sprite(text: str, font: ImageFont.FreeTypeFont, fill: tuple[int, int, int], box: tuple[int, int, int],
                 pad_x: int = 18, pad_y: int = 10) -> Sprite:
    """Text on a solid box (readable on any background)."""
    bbox = font.getbbox(text)
    w, h = bbox[2] - bbox[0] + 2 * pad_x, bbox[3] - bbox[1] + 2 * pad_y
    image = Image.new("RGBA", (w, h), box + (255,))
    ImageDraw.Draw(image).text((pad_x - bbox[0], pad_y - bbox[1]), text, font=font, fill=fill + (255,))
    return Sprite.from_pil(image)


def fit_font(text: str, role: str, max_w: int, max_size: int, min_size: int = 40) -> ImageFont.FreeTypeFont:
    size = max_size
    while size > min_size:
        font, _ = load_font(role, size)
        box = font.getbbox(text)
        if box[2] - box[0] <= max_w:
            return font
        size = int(size * 0.94)
    return load_font(role, min_size)[0]


def wrap_text(text: str, font: ImageFont.FreeTypeFont, max_w: int, max_lines: int) -> list[str]:
    words, lines, current = text.split(), [], ""
    for word in words:
        trial = f"{current} {word}".strip()
        if font.getlength(trial) <= max_w or not current:
            current = trial
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    if len(lines) > max_lines:
        raise EffectInputError(f"Text does not fit in {max_lines} lines: {text!r}")
    return lines


def rounded_card(w: int, h: int, *, fill=(255, 255, 255), radius: int = 22, shadow: float = 0.35,
                 shadow_blur: int = 18, shadow_offset: int = 10) -> tuple[Image.Image, int]:
    """Card with a soft drop shadow. Returns (image, margin) where margin = shadow space around the card."""
    m = shadow_blur * 2 + shadow_offset
    image = Image.new("RGBA", (w + 2 * m, h + 2 * m), (0, 0, 0, 0))
    if shadow:
        shadow_layer = np.zeros((h + 2 * m, w + 2 * m), np.float32)
        cv2.rectangle(shadow_layer, (m, m + shadow_offset), (m + w, m + h + shadow_offset), 255 * shadow, -1)
        shadow_layer = cv2.GaussianBlur(shadow_layer, (0, 0), shadow_blur)
        rgba = np.zeros(shadow_layer.shape + (4,), np.uint8)
        rgba[..., 3] = np.clip(shadow_layer, 0, 255).astype(np.uint8)
        image = Image.fromarray(rgba, "RGBA")
    ImageDraw.Draw(image).rounded_rectangle((m, m, m + w, m + h), radius=radius, fill=tuple(fill) + (255,))
    return image, m


def cover_fit(image: np.ndarray, w: int, h: int) -> np.ndarray:
    ih, iw = image.shape[:2]
    scale = max(w / iw, h / ih)
    resized = cv2.resize(image, (max(w, int(round(iw * scale))), max(h, int(round(ih * scale)))),
                         interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC)
    y0 = (resized.shape[0] - h) // 2
    x0 = (resized.shape[1] - w) // 2
    return resized[y0:y0 + h, x0:x0 + w]


def load_user_image(path: str | Path) -> np.ndarray:
    p = Path(path).expanduser()
    if not p.is_file():
        raise EffectInputError(f"Image not found: {p}")
    try:
        with Image.open(p) as im:
            return np.asarray(im.convert("RGB"))
    except OSError as exc:
        raise EffectInputError(f"Cannot read image {p}: {exc}") from exc


def luminance(rgb: np.ndarray) -> float:
    return float((rgb[..., 0] * 0.2126 + rgb[..., 1] * 0.7152 + rgb[..., 2] * 0.0722).mean())


def analyse(mattes: list[np.ndarray]) -> dict[str, Any]:
    """Person geometry over the window (full-res float mattes). Uses the highest head position."""
    boxes = []
    for m in mattes[:: max(1, len(mattes) // 8)]:
        mask = m >= 0.5
        rows = np.where(mask.sum(axis=1) >= 6)[0]
        cols = np.where(mask.any(axis=0))[0]
        if rows.size and cols.size:
            top = int(rows[0])
            band = mask[top:top + 160]
            xs = np.where(band.any(axis=0))[0]
            row = mask[min(mask.shape[0] - 1, top + 140)]
            boxes.append({"top": top, "bottom": int(rows[-1]), "left": int(cols[0]), "right": int(cols[-1]),
                          "head_x": int(xs.mean()) if xs.size else int(cols.mean()),
                          "head_w": int(row.sum())})
    if not boxes:
        raise EffectInputError("No person found in the matte for this effect window (check the matte QA sheet).")
    return {
        "head_top": min(b["top"] for b in boxes),
        "head_x": int(np.median([b["head_x"] for b in boxes])),
        "left": min(b["left"] for b in boxes),
        "right": max(b["right"] for b in boxes),
        "bottom": max(b["bottom"] for b in boxes),
        "head_w": int(np.median([b["head_w"] for b in boxes])),
        # Rough chin line: a head is about 1.4x as tall as it is wide (no face detector in V1).
        "face_bottom": min(b["top"] for b in boxes) + int(1.45 * np.median([b["head_w"] for b in boxes])),
        "samples": len(boxes),
    }


def visible_ratio(sprite: Sprite, cx: float, cy: float, mattes: list[np.ndarray]) -> float:
    """Share of a behind-layer sprite that stays visible (not covered by the person) on average."""
    canvas_a = np.zeros((HEIGHT, WIDTH, 3), np.float32)
    white = Sprite(np.dstack([sprite.a] * 3), sprite.a)
    blend(canvas_a, white, cx, cy)
    total = canvas_a[..., 0].sum()
    if total <= 0:
        return 0.0
    ratios = []
    for m in mattes[:: max(1, len(mattes) // 6)]:
        ratios.append(float((canvas_a[..., 0] * (1 - m)).sum() / total))
    return float(np.mean(ratios))


def sprite_mask(sprite: Sprite, cx: float, cy: float) -> np.ndarray:
    canvas = np.zeros((HEIGHT, WIDTH, 3), np.float32)
    blend(canvas, Sprite(np.dstack([sprite.a] * 3), sprite.a), cx, cy)
    return canvas[..., 0]


# ---------------------------------------------------------------------------
# Effect base class and compositor
# ---------------------------------------------------------------------------

def tighten(alpha: np.ndarray, low: float = 0.12, high: float = 0.9) -> np.ndarray:
    """Narrow the soft edge band of the matte (less halo when the background is replaced)."""
    return np.clip((alpha - low) / (high - low), 0.0, 1.0)


def decontaminate(frame: np.ndarray, alpha: np.ndarray) -> np.ndarray:
    """Estimate foreground colour at soft edges: F = (I - (1 - a) * B) / a, with the local original
    background B from normalised convolution of the frame outside the person (quarter resolution).
    Removes the grey/coloured fringe of the old room when the background is replaced."""
    q = (WIDTH // 4, HEIGHT // 4)
    small = cv2.resize(frame, q, interpolation=cv2.INTER_AREA)
    inv = cv2.resize(1.0 - alpha, q, interpolation=cv2.INTER_AREA)
    inv = np.clip(inv - 0.1, 0, 1)
    num = cv2.GaussianBlur(small * inv[..., None], (0, 0), 6)
    den = cv2.GaussianBlur(inv, (0, 0), 6)[..., None]
    bg = cv2.resize(num / np.maximum(den, 1e-3), (WIDTH, HEIGHT), interpolation=cv2.INTER_LINEAR)
    a = np.maximum(alpha, 0.08)[..., None]
    fg = (frame - (1 - a) * bg) / a
    edge = ((alpha > 0.02) & (alpha < 0.98))[..., None]
    return np.where(edge, np.clip(fg, 0, 255), frame)


class MatteEffect:
    """Override any of background / behind / person_alpha / front."""
    effect_id = "base"

    def __init__(self, params: dict[str, Any], t0: float, t1: float, mattes: list[np.ndarray],
                 frames: list[np.ndarray]):
        self.p, self.t0, self.t1 = params, t0, t1
        self.geo = analyse(mattes)
        self.qa: dict[str, Any] = {}
        self.setup(mattes, frames)

    def setup(self, mattes: list[np.ndarray], frames: list[np.ndarray]) -> None:
        pass

    def active(self, t: float) -> bool:
        return self.t0 - 1e-6 <= t <= self.t1 + 1e-6

    def env(self, t: float) -> float:
        return envelope(t, self.t0, self.t1)

    def background(self, t: float, frame: np.ndarray, alpha: np.ndarray) -> np.ndarray:
        return frame

    def behind(self, t: float, canvas: np.ndarray, alpha: np.ndarray) -> None:
        pass

    def person_alpha(self, t: float, alpha: np.ndarray) -> np.ndarray:
        return alpha

    def person_pixels(self, t: float, frame: np.ndarray) -> np.ndarray:
        return frame

    def front(self, t: float, canvas: np.ndarray, alpha: np.ndarray) -> None:
        pass


def composite(effect: MatteEffect, t: float, frame: np.ndarray, alpha: np.ndarray) -> np.ndarray:
    """frame: uint8 HxWx3 RGB; alpha: float32 HxW 0..1 (person). Returns uint8 HxWx3."""
    if not effect.active(t):
        return frame
    f = frame.astype(np.float32)
    canvas = effect.background(t, f, alpha)
    if canvas is f:
        canvas = f.copy()
    effect.behind(t, canvas, alpha)
    a = effect.person_alpha(t, alpha)[..., None]
    person = effect.person_pixels(t, f)
    out = canvas * (1 - a) + person * a
    effect.front(t, out, a[..., 0])
    return np.clip(out, 0, 255).astype(np.uint8)


# ---------------------------------------------------------------------------
# Effects
# ---------------------------------------------------------------------------

def auto_text_colour(frames: list[np.ndarray], mask: np.ndarray, explicit: str | None) -> tuple[int, int, int]:
    if explicit:
        return hex_rgb(explicit)
    weights = mask > 0.3
    if not weights.any():
        return (255, 255, 255)
    lum = luminance(frames[0][weights].reshape(-1, 1, 3).astype(np.float32))
    return (20, 20, 22) if lum > 150 else (255, 255, 255)


def place_behind_text(geo: dict[str, Any], sprite: Sprite, overlap: float) -> tuple[float, float]:
    """Centre for a big word so the head covers roughly `overlap` of its height from below."""
    w, h = sprite.size
    lo, hi = TOP_ZONE_MARGIN + w / 2, WIDTH - TOP_ZONE_MARGIN - w / 2
    cx = min(max(float(geo["head_x"]), lo), hi) if lo <= hi else WIDTH / 2
    top = geo["head_top"] - h * (1 - overlap)
    top = max(top, SAFE_TOP - 20)
    return cx, top + h / 2


class TextBehindHead(MatteEffect):
    effect_id = "text-behind-head"

    def setup(self, mattes, frames):
        text = self.p["text"]
        font = fit_font(text, "display", WIDTH - 2 * TOP_ZONE_MARGIN - 16, 420)
        probe = text_sprite(text, font, (255, 255, 255))
        self.cx, self.cy = place_behind_text(self.geo, probe, 0.38)
        colour = auto_text_colour(frames, sprite_mask(probe, self.cx, self.cy), self.p.get("color"))
        dark = sum(colour) < 200
        self.sprite = text_sprite(text, font, colour, shadow=0.0 if dark else 0.35, shadow_blur=14)
        ratio = visible_ratio(self.sprite, self.cx, self.cy, mattes)
        # Share of the word's height behind the head: above ~55% the head sits in the middle of the word.
        tucked = (self.cy + probe.size[1] / 2 - self.geo["head_top"]) / probe.size[1]
        self.qa = {"text_visible_ratio": round(ratio, 3), "head_overlap": round(tucked, 3), "font_px": font.size,
                   "colour": "#%02X%02X%02X" % colour}
        if tucked > 0.55:
            raise EffectInputError(
                "The head is too close to the top of the frame: it would cover the middle of the word. "
                "Use a shot with more headroom, or another effect.")
        if ratio < MIN_VISIBLE:
            raise EffectInputError(
                f"Only {ratio:.0%} of the word stays visible behind the person (head too high / framing too tight). "
                "Use a shorter word, a shot with more headroom, or another effect.")

    def behind(self, t, canvas, alpha):
        e = self.env(t)
        p = (t - self.t0) / ENTRANCE
        scale = 1.18 - 0.18 * ease_out_cubic(p) + 0.03 * clamp01((t - self.t0) / max(0.1, self.t1 - self.t0))
        blend(canvas, self.sprite.transformed(scale), self.cx, self.cy, e)


def occupancy(mattes: list[np.ndarray], cell: int = 8) -> np.ndarray:
    """Where the person is at any time in the window (max over sampled mattes), on a coarse grid."""
    occ = np.zeros((HEIGHT // cell, WIDTH // cell), np.float32)
    for m in mattes[:: max(1, len(mattes) // 10)]:
        occ = np.maximum(occ, cv2.resize((m > 0.3).astype(np.float32), (WIDTH // cell, HEIGHT // cell), interpolation=cv2.INTER_AREA))
    return occ


def right_margin_at(y_bottom: float) -> int:
    """Right-hand reserve: the platform's button column only covers the lower part of the screen."""
    return TOP_ZONE_MARGIN if y_bottom < 1050 else SAFE_RIGHT


def layout_cards(builders: list[Any], mattes: list[np.ndarray], *, widths: tuple[int, ...], top: int, bottom: int,
                 min_visible: float = 0.75, inset: tuple[int, int, int, int] = (0, 0, 0, 0), gap: int = 14,
                 max_overlap: float = 0.0, max_content_cover: float = 0.01,
                 cell: int = 8) -> list[tuple[Sprite, int, float, float]]:
    """Place cards beside/above the person without covering each other.

    builders[i](width) -> (sprite_with_shadow_margin, margin, card_w, card_h). For each card the
    widest width that fits is used. A card fits where its content area (the card minus `inset`
    = left, top, right, bottom padding) stays clear of the person over the whole window (so text is
    never cut), at least `min_visible` of the whole card stays visible (it may tuck behind an edge),
    and it does not touch earlier cards (or, with `max_overlap` > 0, lies on top of them by at most that
    share and never over an earlier card's content area - a pile where every card stays readable). Cards are spread top-to-bottom,
    alternating left/right.
    Raises EffectInputError when a card cannot be placed readably.
    """
    occ = occupancy(mattes, cell)
    ii_occ = np.pad(occ, ((1, 0), (1, 0))).cumsum(0).cumsum(1)
    taken = np.zeros_like(occ)
    content_taken = np.zeros_like(occ)
    n = len(builders)
    placed = []
    for i, build_card in enumerate(builders):
        ii_taken = np.pad(taken, ((1, 0), (1, 0))).cumsum(0).cumsum(1)
        ii_content = np.pad(content_taken, ((1, 0), (1, 0))).cumsum(0).cumsum(1)
        target_y = top + (bottom - top) * (i + 0.5) / n
        prefer_left = i % 2 == 0
        best, best_score = None, -1e9
        for width in widths:
            try:
                sprite, margin, w, h = build_card(width)
            except EffectInputError:
                continue  # text does not wrap into this width
            gw, gh, gp = -(-w // cell), -(-h // cell), max(1, gap // cell)
            il, it = inset[0] // cell, inset[1] // cell
            ir, ib = gw - (inset[2] // cell), gh - (inset[3] // cell)
            for gy in range(top // cell, (bottom - h) // cell + 1):
                for gx in range(SAFE_LEFT // cell, (WIDTH - w) // cell + 1):
                    y1, x1 = gy + gh, gx + gw
                    if x1 * cell > WIDTH - right_margin_at(y1 * cell):
                        break
                    area = gw * gh
                    covered = (ii_occ[y1, x1] - ii_occ[gy, x1] - ii_occ[y1, gx] + ii_occ[gy, gx]) / area
                    if 1 - covered < min_visible:
                        continue
                    a0, b0, a1, b1 = gy + it, gx + il, gy + ib, gx + ir
                    content = (ii_occ[a1, b1] - ii_occ[a0, b1] - ii_occ[a1, b0] + ii_occ[a0, b0]) / max(1, (a1 - a0) * (b1 - b0))
                    if content > max_content_cover:
                        continue
                    if max_overlap <= 0:
                        ty0, tx0 = max(0, gy - gp), max(0, gx - gp)
                        ty1, tx1 = min(taken.shape[0], y1 + gp), min(taken.shape[1], x1 + gp)
                        overlap = 0.0
                        if ii_taken[ty1, tx1] - ii_taken[ty0, tx1] - ii_taken[ty1, tx0] + ii_taken[ty0, tx0] > 0:
                            continue
                    else:
                        overlap = (ii_taken[y1, x1] - ii_taken[gy, x1] - ii_taken[y1, gx] + ii_taken[gy, gx]) / area
                        if overlap > max_overlap:
                            continue
                        if ii_content[y1, x1] - ii_content[gy, x1] - ii_content[y1, gx] + ii_content[gy, gx] > 0:
                            continue  # would hide text of an earlier card
                    cx, cy = (gx + gw / 2) * cell, (gy + gh / 2) * cell
                    side_ok = (cx < WIDTH / 2) == prefer_left
                    score = ((1 - covered) * 0.5 - abs(cy - target_y) / 1200 + (0.15 if side_ok else 0) + width / 4000
                             - overlap * 0.6)
                    if score > best_score:
                        best, best_score = (sprite, margin, gx, gy, gw, gh, cx, cy, (it, il, ib, ir)), score
            if best is not None and best[0] is sprite:
                break  # the widest card that fits wins
        if best is None:
            raise EffectInputError(
                f"Card {i + 1} of {n} does not fit beside the person without being hidden by them. "
                "Use fewer or shorter items, or a shot with more free background around the speaker.")
        sprite, margin, gx, gy, gw, gh, cx, cy, (it, il, ib, ir) = best
        taken[gy:gy + gh, gx:gx + gw] = 1
        content_taken[gy + it:gy + ib, gx + il:gx + ir] = 1
        placed.append((sprite, margin, float(cx), float(cy)))
    return placed


class HeadlineWall(MatteEffect):
    effect_id = "headline-wall"

    def setup(self, mattes, frames):
        items: list[str] = self.p["items"]
        accent = hex_rgb(self.p.get("color") or "#FFC95C")
        font, _ = load_font("bold", 34)

        def builder(item):
            def build_card(card_w):
                lines = wrap_text(item, font, card_w - 66, 4)
                line_h = 44
                h = 52 + line_h * len(lines) + 20
                image, m = rounded_card(card_w, h, radius=18)
                draw = ImageDraw.Draw(image)
                draw.rounded_rectangle((m, m, m + 12, m + h), radius=6, fill=accent + (255,))
                draw.rounded_rectangle((m + 38, m + 22, m + 170, m + 33), radius=6, fill=(205, 205, 210, 255))
                for j, line in enumerate(lines):
                    draw.text((m + 38, m + 48 + j * line_h), line, font=font, fill=(17, 17, 20, 255))
                return Sprite.from_pil(image), m, card_w, h
            return build_card

        placed = layout_cards([builder(i) for i in items], mattes, widths=(520, 440, 380, 330, 290),
                              top=SAFE_TOP + 10, bottom=HEIGHT - SAFE_BOTTOM - 100, inset=(30, 16, 12, 12),
                              max_overlap=0.45)
        self.cards = [p[0] for p in placed]
        self.slots = [(x, y, (-3.0 if x < WIDTH / 2 else 2.5) * (1 if k % 3 else 0.5)) for k, (_, _, x, y) in enumerate(placed)]
        duration = self.t1 - self.t0
        self.step = min(0.45, max(0.15, (duration - 0.8) / max(1, len(items))))
        ratios = [visible_ratio(c.transformed(1, a), x, y, mattes) for c, (x, y, a) in zip(self.cards, self.slots)]
        self.qa = {"card_visible_ratio_min": round(min(ratios), 3), "step_s": round(self.step, 3)}

    def background(self, t, frame, alpha):
        return frame * (1 - 0.25 * self.env(t))

    def behind(self, t, canvas, alpha):
        out = clamp01((self.t1 - t) / EXIT)
        for i, (sprite, (cx, cy, angle)) in enumerate(zip(self.cards, self.slots)):
            p = (t - self.t0 - i * self.step) / 0.28
            if p <= 0:
                continue
            scale = 0.8 + 0.2 * ease_out_back(p)
            blend(canvas, sprite.transformed(scale, angle), cx, cy, clamp01(p * 1.6) * out)


class CouchWall(MatteEffect):
    """Proof collage: the user's own photos/screenshots pile up behind the speaker as polaroids."""
    effect_id = "couch-wall"

    def setup(self, mattes, frames):
        images = [load_user_image(path) for path in self.p["images"]]
        rng = np.random.default_rng(len(images))

        def builder(img):
            def build_card(size):
                photo = cover_fit(img, size, size) if img.shape[0] / img.shape[1] < 1.6 else cover_fit(img, size, int(size * 1.25))
                ph, pw = photo.shape[:2]
                border, bottom = max(10, size // 26), max(34, size // 8)
                card, m = rounded_card(pw + 2 * border, ph + border + bottom, radius=4, shadow=0.45)
                card.paste(Image.fromarray(photo), (m + border, m + border))
                return Sprite.from_pil(card), m, pw + 2 * border, ph + border + bottom
            return build_card

        placed = layout_cards([builder(i) for i in images], mattes, widths=(420, 360, 300, 250),
                              top=SAFE_TOP + 10, bottom=HEIGHT - SAFE_BOTTOM - 80, min_visible=0.7,
                              max_overlap=0.35, max_content_cover=0.25)
        self.photos = [p[0] for p in placed]
        self.slots = [(x, y, float(rng.uniform(4, 8)) * (-1 if x < WIDTH / 2 else 1)) for _, _, x, y in placed]
        duration = self.t1 - self.t0
        self.step = min(0.45, max(0.15, (duration - 0.8) / max(1, len(images))))
        ratios = [visible_ratio(c, x, y, mattes) for c, (x, y, _) in zip(self.photos, self.slots)]
        self.qa = {"photo_visible_ratio_min": round(min(ratios), 3), "images": len(images)}

    def background(self, t, frame, alpha):
        return frame * (1 - 0.2 * self.env(t))

    def behind(self, t, canvas, alpha):
        out = clamp01((self.t1 - t) / EXIT)
        for i, (sprite, (cx, cy, angle)) in enumerate(zip(self.photos, self.slots)):
            p = (t - self.t0 - i * self.step) / 0.3
            if p <= 0:
                continue
            e = ease_out_cubic(p)
            blend(canvas, sprite.transformed(1.12 - 0.12 * e, angle * (0.4 + 0.6 * e)), cx, cy - 40 * (1 - e),
                  clamp01(p * 2) * out)


class GreenScreen(MatteEffect):
    effect_id = "green-screen"

    def setup(self, mattes, frames):
        # Optional slow vertical scroll (px/s), e.g. a Pinterest or course page drifting behind the
        # speaker: the image is fitted taller than the frame and a window slides down it.
        self.scroll = float(self.p.get("bg_scroll") or 0)
        travel = int(round(self.scroll * max(0.0, self.t1 - self.t0)))
        bg = cover_fit(load_user_image(self.p["background"]), WIDTH, HEIGHT + travel).astype(np.float32)
        blur = float(self.p.get("bg_blur") or 0)
        if blur > 0:
            bg = cv2.GaussianBlur(bg, (0, 0), blur)
        self.travel = travel
        self.bg_full = bg
        self.wrap_full = cv2.GaussianBlur(bg, (0, 0), 25)
        self.bg = bg[:HEIGHT]
        self.wrap = self.wrap_full[:HEIGHT]

    def _window(self, t):
        if self.travel <= 0:
            return
        y = int(round(min(self.travel, max(0.0, self.scroll * (t - self.t0)))))
        self.bg = self.bg_full[y:y + HEIGHT]
        self.wrap = self.wrap_full[y:y + HEIGHT]

    def background(self, t, frame, alpha):
        self._window(t)
        e = self.env(t)
        if e >= 0.999:
            return self.bg.copy()
        return frame * (1 - e) + self.bg * e

    def person_alpha(self, t, alpha):
        e = self.env(t)
        self._raw_alpha = alpha
        return tighten(alpha) * e + alpha * (1 - e)

    def person_pixels(self, t, frame):
        e = self.env(t)
        if e <= 0:
            return frame
        clean = decontaminate(frame, self._raw_alpha)
        return clean * e + frame * (1 - e)

    def front(self, t, canvas, alpha):
        # Gentle light wrap: the new background bleeds into the outermost edge only.
        e = self.env(t)
        edge = (alpha * (1 - alpha) * 4.0)[..., None] * 0.15 * e
        canvas *= (1 - edge)
        canvas += self.wrap * edge


class ChartGrow(MatteEffect):
    """Line chart from the user's own verified numbers, growing behind the speaker.

    The panel is placed in free background (above/beside the person) so that every value label
    stays readable; if no such place exists the effect is refused instead of hiding numbers."""
    effect_id = "chart-grow"
    SS = 2  # supersampling for smooth lines

    def setup(self, mattes, frames):
        self._cache: dict[tuple[int, int], dict[str, Any]] = {}

        sizes = [(980, 580), (980, 480), (980, 400), (980, 330), (980, 290), (900, 270)]

        def build_card(variant):
            pw, ph = sizes[variant]
            return self._build(pw, ph)["panel"], 0, pw, ph

        placed = layout_cards([build_card], mattes, widths=tuple(range(len(sizes))),
                              top=SAFE_TOP - 20, bottom=HEIGHT - SAFE_BOTTOM - 80, min_visible=0.9,
                              inset=(16, 16, 16, 2), max_content_cover=0.003)
        sprite, _, cx, cy = placed[0]
        built = next(v for v in self._cache.values() if v["panel"] is sprite)
        self.__dict__.update(built)
        pw, ph = self.panel.size
        self.px, self.py = cx - pw / 2, cy - ph / 2
        self.qa = {"panel_visible_ratio": round(visible_ratio(self.panel, cx, cy, mattes), 3),
                   "panel_px": [pw, ph], "values": self.p["values"]}

    def _build(self, pw: int, ph: int) -> dict[str, Any]:
        if (pw, ph) in self._cache:
            return self._cache[(pw, ph)]
        values: list[float] = self.p["values"]
        labels: list[str] = self.p.get("labels") or []
        unit = self.p.get("unit") or ""
        accent = hex_rgb(self.p.get("color") or "#FFC95C")
        s, k = self.SS, min(pw / 980, ph / 470)
        panel = Image.new("RGBA", (pw * s, ph * s), (0, 0, 0, 0))
        d = ImageDraw.Draw(panel)
        d.rounded_rectangle((0, 0, pw * s - 1, ph * s - 1), radius=int(28 * s * k), fill=(10, 12, 16, 180))
        title = self.p.get("title")
        tfont = fit_font(title, "bold", int((pw - 80) * s), int(44 * s * k), 20) if title else None
        if title:
            d.text((int(40 * s * k), int(30 * s * k)), title, font=tfont, fill=(255, 255, 255, 255))
        lfont, _ = load_font("text", int(30 * s * k))
        vfont, _ = load_font("bold", int(36 * s * k))
        x0, x1 = int(70 * s * k), int((pw - 70 * k) * s)
        y0, y1 = int((150 if title else 90) * s * k), int((ph - 80 * k) * s)
        lo, hi = min(values), max(values)
        lo = min(lo, 0) if lo >= 0 and hi > 0 and lo / max(hi, 1e-9) < 0.5 else lo - (hi - lo) * 0.15
        hi = hi + (hi - lo) * 0.12 if hi > lo else hi + 1
        for g in range(4):
            gy = y1 - (y1 - y0) * g / 3
            d.line((x0, gy, x1, gy), fill=(255, 255, 255, 40), width=2 * s)
        n = len(values)
        pts = [(x0 + (x1 - x0) * i / (n - 1), y1 - (y1 - y0) * (v - lo) / (hi - lo)) for i, v in enumerate(values)]
        for i, lab in enumerate(labels):
            bx = lfont.getbbox(lab)
            d.text((pts[i][0] - (bx[2] - bx[0]) / 2, y1 + int(20 * s * k)), lab, font=lfont, fill=(255, 255, 255, 200))
        line = Image.new("RGBA", (pw * s, ph * s), (0, 0, 0, 0))
        dl = ImageDraw.Draw(line)
        dl.polygon([(pts[0][0], y1)] + pts + [(pts[-1][0], y1)], fill=accent + (60,))
        dl.line(pts, fill=accent + (255,), width=int(10 * s * k), joint="curve")
        dot_r = int(20 * k)
        dots, value_labels = [], []
        for i, v in enumerate(values):
            dot = Image.new("RGBA", (2 * dot_r * s, 2 * dot_r * s), (0, 0, 0, 0))
            ImageDraw.Draw(dot).ellipse((4 * s, 4 * s, (2 * dot_r - 4) * s, (2 * dot_r - 4) * s), fill=(255, 255, 255, 255),
                                        outline=accent + (255,), width=int(6 * s * k))
            dots.append(Sprite.from_pil(dot.resize((2 * dot_r, 2 * dot_r), Image.LANCZOS)))
            text = format_value(v) + unit
            value_labels.append(text_sprite(text, vfont if i == n - 1 else lfont, (255, 255, 255)).transformed(1 / s))
        built = {"panel": Sprite.from_pil(panel.resize((pw, ph), Image.LANCZOS)),
                 "line": Sprite.from_pil(line.resize((pw, ph), Image.LANCZOS)),
                 "points": [(x / s, y / s) for x, y in pts], "x_range": (x0 / s, x1 / s),
                 "dots": dots, "value_labels": value_labels, "label_lift": int(46 * k)}
        self._cache[(pw, ph)] = built
        return built

    def behind(self, t, canvas, alpha):
        e = self.env(t)
        if e <= 0:
            return
        pw, ph = self.panel.size
        cx, cy = self.px + pw / 2, self.py + ph / 2
        blend(canvas, self.panel, cx, cy, e)
        span = max(0.4, (self.t1 - self.t0) * 0.6)
        grow = smoothstep((t - self.t0 - 0.15) / span)
        x0, x1 = self.x_range
        reveal = int(x0 + (x1 - x0) * grow) + 6
        if reveal > x0:
            part = Sprite(self.line.rgb[:, :reveal], self.line.a[:, :reveal])
            blend(canvas, part, self.px + reveal / 2, cy, e)
        for i, (x, y) in enumerate(self.points):
            if x <= reveal + 1e-3:
                age = clamp01((t - self.t0 - 0.15 - (x - x0) / max(1, x1 - x0) * span) / 0.2)
                blend(canvas, self.dots[i], self.px + x, self.py + y, e)
                blend(canvas, self.value_labels[i], self.px + x, self.py + y - self.label_lift, e * smoothstep(age))


def format_value(v: float) -> str:
    if abs(v - round(v)) < 1e-9:
        return f"{int(round(v)):,}".replace(",", " ")
    return f"{v:,.1f}".replace(",", " ")


class FrameBreak(MatteEffect):
    """The shot shrinks into a social-post card; the head breaks out over the card's top edge."""
    effect_id = "frame-break"
    SCALE = 0.74

    def setup(self, mattes, frames):
        s = self.SCALE
        head_top_s = HEIGHT - (HEIGHT - self.geo["head_top"]) * s
        self.win_left = int(math.ceil(WIDTH / 2 * (1 - s))) + 6
        self.win_right = int(WIDTH / 2 * (1 + s)) - 6
        self.win_top = int(head_top_s + 260)
        self.win_bottom = int(HEIGHT - SAFE_BOTTOM - 110)
        self.header_h = 104
        footer_h = 112
        self.card_top = self.win_top - self.header_h
        if self.win_bottom - self.win_top < 420:
            raise EffectInputError("Frame Break needs the speaker's head near the top of the shot "
                                   "(roughly in the top fifth of the frame) so the head can break out of the post.")
        self.card_x = self.win_left - 20
        self.card_w = self.win_right - self.win_left + 40
        card_h = self.win_bottom - self.card_top + footer_h
        card, m = rounded_card(self.card_w, card_h, radius=28, shadow=0.45)
        d = ImageDraw.Draw(card)
        d.ellipse((m + 24, m + 20, m + 88, m + 84), fill=(220, 220, 225, 255), outline=(255, 120, 80, 255), width=5)
        handle = self.p.get("text")
        if handle:
            font, _ = load_font("bold", 36)
            d.text((m + 108, m + 30), handle, font=font, fill=(20, 20, 24, 255))
        else:
            d.rounded_rectangle((m + 108, m + 40, m + 320, m + 60), radius=10, fill=(210, 210, 215, 255))
        fy = m + self.win_bottom - self.card_top + 30
        for x in (m + 26, m + 104, m + 182):
            d.ellipse((x, fy, x + 48, fy + 48), outline=(30, 30, 34, 255), width=6)
        d.rounded_rectangle((m + self.card_w - 84, fy, m + self.card_w - 36, fy + 48), radius=6, outline=(30, 30, 34, 255), width=6)
        self.card = Sprite.from_pil(card)
        self.card_size = (self.card_w, card_h)
        yy = np.arange(HEIGHT, dtype=np.float32)[:, None]
        xx = np.arange(WIDTH, dtype=np.float32)[None, :]
        inside = (yy >= self.win_top) & (yy < self.win_bottom) & (xx >= self.win_left) & (xx < self.win_right)
        # The person may leave the window only upwards (out of the top edge).
        self.region = ((yy < self.win_top) | inside).astype(np.float32)
        self.qa = {"scale": s, "window": [self.win_left, self.win_top, self.win_right, self.win_bottom],
                   "head_above_card_px": int(self.card_top - head_top_s)}

    def _amount(self, t):
        return min(ease_out_cubic((t - self.t0) / 0.4), smoothstep((self.t1 - t) / 0.3))

    def _shrink(self, img, s):
        if s >= 0.999:
            return img
        m = np.float32([[s, 0, WIDTH / 2 * (1 - s)], [0, s, HEIGHT * (1 - s)]])
        return cv2.warpAffine(img, m, (WIDTH, HEIGHT), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT)

    def background(self, t, frame, alpha):
        k = self._amount(t)
        s = 1 - (1 - self.SCALE) * k
        self._k = k
        self._frame_s = self._shrink(frame, s)
        self._alpha_s = self._shrink(alpha, s)
        cover = self._shrink(np.ones((HEIGHT, WIDTH), np.float32), s)[..., None]
        small = cv2.resize(frame, (WIDTH // 8, HEIGHT // 8), interpolation=cv2.INTER_AREA)
        bg = cv2.resize(cv2.GaussianBlur(small, (0, 0), 4), (WIDTH, HEIGHT), interpolation=cv2.INTER_LINEAR) * 0.5
        shot = self._frame_s * cover + bg * (1 - cover)
        return shot * (1 - k) + bg * k

    def behind(self, t, canvas, alpha):
        k = self._k
        if k <= 0:
            return
        cw, ch = self.card_size
        blend(canvas, self.card, self.card_x + cw / 2, self.card_top + ch / 2, k)
        win = canvas[self.win_top:self.win_bottom, self.win_left:self.win_right]
        src = self._frame_s[self.win_top:self.win_bottom, self.win_left:self.win_right]
        win *= (1 - k)
        win += src * k

    def person_alpha(self, t, alpha):
        k = self._k
        return self._alpha_s * (self.region * k + (1 - k))

    def person_pixels(self, t, frame):
        return self._frame_s


class CoverStory(MatteEffect):
    effect_id = "cover-story"

    def setup(self, mattes, frames):
        accent = hex_rgb(self.p.get("color") or "#D7262E")
        font = fit_font(self.p["text"].upper(), "serif", WIDTH - 2 * TOP_ZONE_MARGIN - 10, 330)
        self.mast = text_sprite(self.p["text"].upper(), font, accent)
        w, h = self.mast.size
        # Magazine look: the head may tuck into the bottom of the masthead when there is headroom.
        self.mcx = WIDTH / 2
        self.mcy = max(SAFE_TOP - 10, self.geo["head_top"] - h * 0.8) + h / 2
        ratio = visible_ratio(self.mast, self.mcx, self.mcy, mattes)
        if ratio < MIN_VISIBLE:
            raise EffectInputError(f"Only {ratio:.0%} of the masthead stays visible; the head covers it. Use a shot with more headroom.")
        lines_font, _ = load_font("condensed", 56)
        self.lines = []
        for i, item in enumerate(self.p.get("items") or []):
            # Cover lines on solid boxes: readable on any background.
            fg, box = ((255, 255, 255), accent) if i % 2 == 0 else ((17, 17, 20), (255, 255, 255))
            self.lines.append(label_sprite(item.upper(), lines_font, fg, box))
        self.rule = Sprite(np.full((6, 260, 3), 255, np.float32), np.ones((6, 260), np.float32))
        self.qa = {"masthead_visible_ratio": round(ratio, 3), "masthead_px": font.size}

    def background(self, t, frame, alpha):
        e = self.env(t)
        if e <= 0:
            return frame
        graded = (frame - 128) * 1.08 + 124
        vignette = getattr(self, "_vig", None)
        if vignette is None:
            yy, xx = np.mgrid[0:HEIGHT, 0:WIDTH].astype(np.float32)
            r = np.sqrt(((xx - WIDTH / 2) / WIDTH) ** 2 + ((yy - HEIGHT / 2) / HEIGHT) ** 2)
            self._vig = vignette = (1 - 0.55 * np.clip(r - 0.25, 0, 1))[..., None]
        return frame * (1 - e) + graded * vignette * e

    def behind(self, t, canvas, alpha):
        p = (t - self.t0) / 0.4
        e = self.env(t)
        blend(canvas, self.mast, self.mcx, self.mcy - 30 * (1 - ease_out_cubic(p)), e)

    def front(self, t, canvas, alpha):
        out = clamp01((self.t1 - t) / EXIT)
        base_y = HEIGHT - SAFE_BOTTOM - 84 * len(self.lines) - 30
        for i, sprite in enumerate(self.lines):
            p = (t - self.t0 - 0.25 - i * 0.18) / 0.3
            if p <= 0:
                continue
            e = ease_out_cubic(p)
            w, h = sprite.size
            x = SAFE_LEFT + 10 + w / 2 - 60 * (1 - e)
            y = base_y + i * 84
            blend(canvas, sprite, x, y, clamp01(p * 2) * out)
        if self.lines:
            p = clamp01((t - self.t0 - 0.2) / 0.3)
            blend(canvas, self.rule, SAFE_LEFT + 20 + 130, base_y - 50, p * out)


def contour_points(alpha: np.ndarray, grow: int, step: int = 6) -> list[np.ndarray]:
    """Outline of the person (in 1080x1920 coords) pushed `grow` px outward, without frame-border runs."""
    small = cv2.resize(alpha, (WIDTH // 2, HEIGHT // 2), interpolation=cv2.INTER_AREA)
    mask = (small > 0.5).astype(np.uint8)
    if grow > 0:
        k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (grow + 1, grow + 1))
        mask = cv2.dilate(mask, k)
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    out = []
    for c in sorted(contours, key=cv2.contourArea, reverse=True)[:2]:
        if cv2.contourArea(c) < 2000:
            continue
        pts = c[::step, 0, :].astype(np.float32) * 2
        border = (pts[:, 0] <= 6) | (pts[:, 0] >= WIDTH - 8) | (pts[:, 1] >= HEIGHT - 8) | (pts[:, 1] <= 6)
        runs, current = [], []
        for keep, p in zip(~border, pts):
            if keep:
                current.append(p)
            elif current:
                runs.append(np.array(current))
                current = []
        if current:
            runs.append(np.array(current))
        out.extend(r for r in runs if len(r) > 8)
    return out


def jitter(points: np.ndarray, seed: int, amount: float) -> np.ndarray:
    rng = np.random.default_rng(seed)
    noise = rng.normal(0, amount, points.shape).astype(np.float32)
    if len(points) >= 3:
        k = np.array([0.25, 0.5, 0.25], np.float32)
        for axis in range(2):
            noise[:, axis] = np.convolve(noise[:, axis], k, mode="same")
    return points + noise


def chalk_stroke(canvas: np.ndarray, polylines: list[np.ndarray], colour: tuple[int, int, int], width: int,
                 seed: int, opacity: float, closed: bool = False) -> None:
    if opacity <= 0 or not polylines:
        return
    layer = np.zeros(canvas.shape[:2], np.float32)
    for pts in polylines:
        if len(pts) < 2:
            continue
        cv2.polylines(layer, [np.round(pts).astype(np.int32)], closed, 1.0, width, cv2.LINE_AA)
    rng = np.random.default_rng(seed + 991)
    grain = rng.uniform(0.55, 1.0, (HEIGHT // 4, WIDTH // 4)).astype(np.float32)
    grain = cv2.resize(grain, (WIDTH, HEIGHT), interpolation=cv2.INTER_NEAREST)
    a = (layer * grain * opacity)[..., None]
    canvas *= (1 - a)
    canvas += np.array(colour, np.float32) * a


def doodle_shapes(kind: str, cx: float, cy: float, size: float) -> list[np.ndarray]:
    t = np.linspace(0, 1, 60)
    if kind == "star":
        ang = np.linspace(-math.pi / 2, -math.pi / 2 + 4 * math.pi, 6)
        return [np.stack([cx + size * np.cos(ang), cy + size * np.sin(ang)], 1)]
    if kind == "spiral":
        a = t * 4 * math.pi
        r = size * (0.15 + 0.85 * t)
        return [np.stack([cx + r * np.cos(a), cy + r * np.sin(a)], 1)]
    if kind == "burst":
        lines = []
        for k in range(5):
            ang = -math.pi * (0.15 + 0.7 * k / 4)
            lines.append(np.array([[cx + size * 0.45 * math.cos(ang), cy + size * 0.45 * math.sin(ang)],
                                   [cx + size * math.cos(ang), cy + size * math.sin(ang)]]))
        return lines
    if kind == "arrow":
        shaft = np.stack([cx - size + 2 * size * t, cy + size * 0.25 * np.sin(t * math.pi)], 1)
        tip = shaft[-1]
        return [shaft, np.array([[tip[0] - size * 0.35, tip[1] - size * 0.3], tip, [tip[0] - size * 0.35, tip[1] + size * 0.3]])]
    if kind == "heart":
        a = t * 2 * math.pi
        x = 16 * np.sin(a) ** 3
        y = -(13 * np.cos(a) - 5 * np.cos(2 * a) - 2 * np.cos(3 * a) - np.cos(4 * a))
        return [np.stack([cx + x * size / 17, cy + y * size / 17], 1)]
    if kind == "underline":
        return [np.stack([cx - size + 2 * size * t, cy + 6 * np.sin(t * 9)], 1)]
    raise ValueError(kind)


def partial_polylines(polys: list[np.ndarray], progress: float) -> list[np.ndarray]:
    """Draw-on animation: keep the first `progress` share of the total length."""
    if progress >= 1:
        return polys
    lengths = [float(np.linalg.norm(np.diff(p, axis=0), axis=1).sum()) for p in polys]
    budget = sum(lengths) * clamp01(progress)
    out = []
    for p, length in zip(polys, lengths):
        if budget <= 0:
            break
        if length <= budget:
            out.append(p)
            budget -= length
            continue
        seg = np.linalg.norm(np.diff(p, axis=0), axis=1)
        idx = int(np.searchsorted(np.cumsum(seg), budget)) + 1
        out.append(p[:max(2, idx + 1)])
        break
    return out


class DoodleBoil(MatteEffect):
    effect_id = "doodle-boil"

    def setup(self, mattes, frames):
        self.colour = hex_rgb(self.p.get("color") or "#FFFFFF")
        occ = occupancy(mattes)
        cell = 8
        self.word = None
        if self.p.get("text"):
            font = fit_font(self.p["text"], "marker", WIDTH - 2 * TOP_ZONE_MARGIN - 40, 150)
            word = text_sprite(self.p["text"], font, self.colour, pad=14)

            def build_word(_):
                return word, 0, word.size[0], word.size[1]

            placed = layout_cards([build_word], mattes, widths=(0,), top=SAFE_TOP - 10,
                                  bottom=HEIGHT - SAFE_BOTTOM - 60, min_visible=0.97, max_content_cover=0.003)
            self.word, _, wx, wy = placed[0]
            self.word_pos = (wx, wy)
        taken = np.zeros_like(occ)
        if self.word is not None:
            w, h = self.word.size
            x0, y0 = int(self.word_pos[0] - w / 2) // cell, int(self.word_pos[1] - h / 2) // cell
            taken[max(0, y0):y0 + h // cell + 1, max(0, x0):x0 + w // cell + 1] = 1
        kinds = ["star", "spiral", "heart", "burst", "arrow", "star", "underline", "spiral"]
        self.doodles = []
        rng = np.random.default_rng(11)
        candidates = [(x, y) for y in range(SAFE_TOP + 90, HEIGHT - SAFE_BOTTOM - 90, 40)
                      for x in range(SAFE_LEFT + 90, WIDTH - SAFE_RIGHT - 60, 40)]
        rng.shuffle(candidates)
        for kind in kinds:
            size = 70 if kind not in ("burst", "arrow") else 85
            r = int(size * 1.3) // cell
            for x, y in candidates:
                gx, gy = x // cell, y // cell
                box = (slice(max(0, gy - r), gy + r + 1), slice(max(0, gx - r), gx + r + 1))
                if occ[box].mean() < 0.02 and taken[box].sum() == 0:
                    taken[box] = 1
                    self.doodles.append(doodle_shapes(kind, x, y, size))
                    break
            if len(self.doodles) >= 5:
                break
        if len(self.doodles) < 2:
            raise EffectInputError("Doodle Boil needs some free background around the speaker for the doodles.")
        self.qa = {"doodles": len(self.doodles), "word": bool(self.word is not None)}

    def background(self, t, frame, alpha):
        return frame * (1 - 0.45 * self.env(t))

    def behind(self, t, canvas, alpha):
        e = self.env(t)
        seed = boil_seed(t)
        for i, polys in enumerate(self.doodles):
            p = (t - self.t0 - 0.1 - i * 0.12) / 0.35
            if p <= 0:
                continue
            drawn = partial_polylines(polys, ease_out_cubic(p))
            chalk_stroke(canvas, [jitter(q, seed * 31 + i, 2.2) for q in drawn], self.colour, 7, seed + i, e * 0.95)
        if self.word is not None:
            wobble = (seed % 3 - 1) * 0.8
            blend(canvas, self.word.transformed(1.0, wobble), *self.word_pos, e)

    def front(self, t, canvas, alpha):
        e = self.env(t)
        if e <= 0:
            return
        seed = boil_seed(t)
        lines = contour_points(alpha, grow=14)
        p = ease_out_cubic((t - self.t0) / 0.45)
        lines = partial_polylines(lines, p)
        chalk_stroke(canvas, [jitter(q, seed * 17 + k, 2.5) for k, q in enumerate(lines)], self.colour, 8, seed, e)


def paper_texture(colour: tuple[int, int, int], seed: int = 3) -> np.ndarray:
    rng = np.random.default_rng(seed)
    base = np.ones((HEIGHT, WIDTH, 3), np.float32) * np.array(colour, np.float32)
    coarse = cv2.GaussianBlur(rng.normal(0, 1, (HEIGHT // 16, WIDTH // 16)).astype(np.float32), (0, 0), 3)
    coarse = cv2.resize(coarse / max(1e-6, float(coarse.std())), (WIDTH, HEIGHT), interpolation=cv2.INTER_CUBIC)
    fine = rng.normal(0, 1, (HEIGHT, WIDTH)).astype(np.float32)
    fibres = cv2.GaussianBlur(rng.normal(0, 1, (HEIGHT, WIDTH)).astype(np.float32), (0, 0), sigmaX=5, sigmaY=0.7)
    fibres /= max(1e-6, float(fibres.std()))
    shade = 1 + 0.018 * coarse + 0.018 * fine + 0.02 * fibres
    return np.clip(base * shade[..., None], 0, 255)


def torn_shape(cx: float, cy: float, w: float, h: float, angle: float, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    pts = []
    for side in range(4):
        n = 24
        for k in range(n):
            u = k / n
            x, y = [(-w / 2 + w * u, -h / 2), (w / 2, -h / 2 + h * u), (w / 2 - w * u, h / 2), (-w / 2, h / 2 - h * u)][side]
            nx, ny = [(0, -1), (1, 0), (0, 1), (-1, 0)][side]
            j = rng.uniform(-6, 6)
            pts.append((x + nx * j, y + ny * j))
    pts = np.array(pts, np.float32)
    c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    rot = pts @ np.array([[c, s], [-s, c]], np.float32)
    return rot + np.array([cx, cy], np.float32)


class PaperCut(MatteEffect):
    effect_id = "paper-cut"

    def setup(self, mattes, frames):
        paper = hex_rgb(self.p.get("color") or "#E8DCC4")
        self.paper = paper_texture(paper)
        g = self.geo
        shapes = [((255, 196, 92), g["head_x"] - 180, g["head_top"] + 300, 520, 380, -6, 1),
                  ((120, 170, 230), g["head_x"] + 210, g["head_top"] + 620, 480, 340, 5, 2)]
        for colour, cx, cy, w, h, ang, seed in shapes:
            poly = torn_shape(cx, cy, w, h, ang, seed)
            layer = np.zeros((HEIGHT, WIDTH), np.uint8)
            cv2.fillPoly(layer, [np.round(poly).astype(np.int32)], 255, cv2.LINE_AA)
            a = (layer.astype(np.float32) / 255)[..., None]
            tinted = paper_texture(colour, seed + 10)
            shadow = cv2.GaussianBlur(np.roll(np.roll(a[..., 0], 6, 0), 4, 1), (0, 0), 6)[..., None] * 0.25
            self.paper = self.paper * (1 - shadow) * (1 - a) + tinted * a
        self.text = None
        if self.p.get("text"):
            sizes = (170, 140, 115, 95)

            def build_text(variant):
                font = fit_font(self.p["text"], "marker", WIDTH - 2 * TOP_ZONE_MARGIN - 40, sizes[variant])
                sprite = text_sprite(self.p["text"], font, (25, 25, 30), pad=16).transformed(1, 3)
                return sprite, 0, sprite.size[0], sprite.size[1]

            # Marker text is a front layer: it goes only where it does not cover the person.
            placed = layout_cards([build_text], mattes, widths=tuple(range(len(sizes))), top=SAFE_TOP - 10,
                                  bottom=HEIGHT - SAFE_BOTTOM - 60, min_visible=0.98, max_content_cover=0.002)
            self.text, _, tx, ty = placed[0]
            self.text_pos = (tx, ty)
        self.border = int(self.p.get("border") or 16)

    def background(self, t, frame, alpha):
        e = self.env(t)
        return frame * (1 - e) + self.paper * e

    def _jit(self, t):
        seed = boil_seed(t, 6)
        rng = np.random.default_rng(seed)
        return rng.uniform(-3, 3), rng.uniform(-3, 3)

    def behind(self, t, canvas, alpha):
        e = self.env(t)
        if e <= 0:
            return
        dx, dy = self._jit(t)
        m = np.float32([[1, 0, dx], [0, 1, dy]])
        hard = np.clip((alpha - 0.35) / 0.3, 0, 1)
        k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * self.border + 1, 2 * self.border + 1))
        sticker = cv2.GaussianBlur(cv2.dilate(hard, k), (0, 0), 1.5)
        shadow = cv2.GaussianBlur(cv2.warpAffine(sticker, np.float32([[1, 0, dx + 10], [0, 1, dy + 14]]), (WIDTH, HEIGHT)), (0, 0), 10)
        sticker = cv2.warpAffine(sticker, m, (WIDTH, HEIGHT))
        a = (shadow * 0.35 * e)[..., None]
        canvas *= (1 - a)
        a = (sticker * e)[..., None]
        canvas *= (1 - a)
        canvas += 250 * a
        self._shift = m

    def person_alpha(self, t, alpha):
        e = self.env(t)
        if e <= 0:
            return alpha
        hard = np.clip((alpha - 0.35) / 0.3, 0, 1)
        return cv2.warpAffine(hard, self._shift, (WIDTH, HEIGHT)) * e + alpha * (1 - e)

    def person_pixels(self, t, frame):
        if self.env(t) <= 0:
            return frame
        return cv2.warpAffine(frame, self._shift, (WIDTH, HEIGHT), borderMode=cv2.BORDER_REPLICATE)

    def front(self, t, canvas, alpha):
        if self.text is None:
            return
        p = (t - self.t0 - 0.15) / 0.3
        if p <= 0:
            return
        dx, dy = self._jit(t)
        blend(canvas, self.text, self.text_pos[0] + dx, self.text_pos[1] + dy, clamp01(p * 2) * clamp01((self.t1 - t) / EXIT))


REGISTRY: dict[str, type[MatteEffect]] = {cls.effect_id: cls for cls in (
    TextBehindHead, HeadlineWall, CouchWall, GreenScreen, ChartGrow, FrameBreak, CoverStory,
    DoodleBoil, PaperCut)}


def build(effect_id: str, params: dict[str, Any], t0: float, t1: float, mattes: list[np.ndarray],
          frames: list[np.ndarray]) -> MatteEffect:
    return REGISTRY[effect_id](params, t0, t1, mattes, frames)


def render_frame(effect: MatteEffect, t: float, frame: np.ndarray, alpha: np.ndarray) -> np.ndarray:
    return composite(effect, t, frame, alpha)
