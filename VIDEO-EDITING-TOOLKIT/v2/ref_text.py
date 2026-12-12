"""REEL AI STUDIO V2 — copy the subtitle look and motion of a reference video.

Three measurements, all on frames of the reference (numpy + Pillow + FFmpeg/libass, no extra packages):

1. look  (`measure_look`): text colour, outline colour and width, shadow offset, plate colour and opacity,
   text height, lines, alignment and place in the frame, measured in pixels of one steady frame.
2. font  (`match_font`): the reference text (typed by Claude from the frame; used only for matching, never drawn
   in the reel) is drawn with every candidate font (AI LAB library, Google Fonts with Ukrainian letters, or the
   person's own font file) and compared with the measured glyphs; then the libass size that gives the same text
   height is found by drawing it (`calibrate_size`).
3. motion (`track`): every frame of a short stretch is compared with an empty background frame; per frame the
   text's opacity, offset, scale, rotation and softness relative to its steady state give a keyframe curve
   (whole subtitle and every word), plus when each word appears.

The result is a `custom` look with `motion.curve` for look.py/motion.py. The same tracker is run on the rendered
sample to compare both curves (`compare`). Measurements are estimates (about one frame in time, one or two
pixels in size); a moving background, a busy picture behind the text, compression and small text make them less
exact: say so and check by eye.
"""
from __future__ import annotations

import json
import math
import re
import subprocess
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFont

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fonts"))
import font_library  # noqa: E402

W, H = 1080, 1920
GOOGLE_DIR = Path("~/.local/share/fonts/ai-lab-google").expanduser()
# Google Fonts families that usually have Cyrillic; each one is checked for і ї є ґ after download.
GOOGLE_FAMILIES = [
    "Roboto", "Roboto Condensed", "Roboto Slab", "Open Sans", "Montserrat", "Montserrat Alternates", "Raleway",
    "Nunito", "Nunito Sans", "Rubik", "Manrope", "Inter", "Inter Tight", "Oswald", "PT Sans", "PT Sans Narrow",
    "PT Serif", "Fira Sans", "Fira Sans Condensed", "Ubuntu", "Exo 2", "Comfortaa", "Lobster", "Pacifico", "Caveat",
    "Bad Script", "Marck Script", "Russo One", "Unbounded", "Golos Text", "Onest", "Geologica", "Jost", "Play",
    "Prosto One", "Yanone Kaffeesatz", "Lora", "Playfair Display", "Cormorant Garamond", "EB Garamond", "Merriweather",
    "Noto Sans", "Noto Serif", "Source Sans 3", "IBM Plex Sans", "Mulish", "Philosopher", "Neucha", "Amatic SC",
    "Rubik Mono One", "Dela Gothic One", "Days One", "Tenor Sans", "Forum", "Alumni Sans", "Seymour One", "Overpass",
    "Literata", "Spectral", "Alegreya Sans", "Arsenal", "Scada", "Didact Gothic", "Poiret One", "Kurale",
    "Yeseva One", "Bitter", "Podkova", "Wix Madefor Display", "Anton", "Bebas Neue", "Advent Pro", "Sofia Sans",
    "Sofia Sans Condensed", "Commissioner", "Montserrat Subrayada", "Ysabeau", "Raleway Dots", "Shantell Sans",
    "Climate Crisis", "Train One", "Stick", "Rampart One", "Reggae One", "RocknRoll One", "Ruslan Display",
]
WEIGHTS = (300, 400, 500, 600, 700, 800, 900)


class RefError(Exception):
    pass


# ---------------------------------------------------------------- frames

def _run(cmd: list[str]) -> bytes:
    res = subprocess.run(cmd, capture_output=True)
    if res.returncode != 0:
        raise RefError(res.stderr.decode("utf-8", "replace")[-800:])
    return res.stdout


def probe(video: Path) -> dict[str, Any]:
    out = _run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                "stream=width,height,r_frame_rate", "-of", "json", str(video)])
    s = json.loads(out)["streams"][0]
    num, den = s["r_frame_rate"].split("/")
    return {"width": int(s["width"]), "height": int(s["height"]), "fps": float(num) / float(den or 1)}


def box_px(box: list[float], width: int, height: int) -> tuple[int, int, int, int]:
    """[x, y, w, h] as fractions of the frame -> even pixel box inside the frame."""
    x, y, w, h = box
    if not (0 <= x < 1 and 0 <= y < 1 and 0 < w <= 1 and 0 < h <= 1):
        raise RefError("box must be fractions of the frame: x y w h between 0 and 1")
    px, py = int(x * width) // 2 * 2, int(y * height) // 2 * 2
    pw = max(8, min(width - px, int(w * width)) // 2 * 2)
    ph = max(8, min(height - py, int(h * height)) // 2 * 2)
    return px, py, pw, ph


def frames(video: Path, start: float, duration: float, box: list[float] | None = None) -> tuple[np.ndarray, float, tuple]:
    """All frames of [start, start+duration] (RGB uint8, N x h x w x 3), cropped to box; with fps and the pixel box."""
    info = probe(video)
    bx = box_px(box, info["width"], info["height"]) if box else (0, 0, info["width"], info["height"])
    x, y, w, h = bx
    raw = _run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", f"{start:.3f}", "-t", f"{duration:.3f}",
                "-i", str(video), "-vf", f"crop={w}:{h}:{x}:{y}", "-fps_mode", "passthrough",
                "-f", "rawvideo", "-pix_fmt", "rgb24", "-"])
    n = len(raw) // (w * h * 3)
    if n == 0:
        raise RefError("no frames in that stretch")
    return np.frombuffer(raw[: n * w * h * 3], np.uint8).reshape(n, h, w, 3), info["fps"], bx


def frame_at(video: Path, t: float, box: list[float] | None = None) -> np.ndarray:
    arr, _, _ = frames(video, t, 0.5, box)
    return arr[0]


# ---------------------------------------------------------------- look

def kmeans(px: np.ndarray, k: int, iters: int = 15) -> tuple[np.ndarray, np.ndarray]:
    px = px.astype(np.float32)
    # deterministic start: spread over brightness
    order = np.argsort(px.sum(1))
    centers = px[order[np.linspace(0, len(px) - 1, k).astype(int)]].copy()
    for _ in range(iters):
        d = ((px[:, None, :] - centers[None]) ** 2).sum(2)
        lab = d.argmin(1)
        for i in range(k):
            sel = px[lab == i]
            if len(sel):
                centers[i] = sel.mean(0)
    return centers, lab


def _shift_any(mask: np.ndarray) -> np.ndarray:
    out = mask.copy()
    out[1:] |= mask[:-1]; out[:-1] |= mask[1:]; out[:, 1:] |= mask[:, :-1]; out[:, :-1] |= mask[:, 1:]
    return out


def _erode(mask: np.ndarray) -> np.ndarray:
    return ~_shift_any(~mask)


def depth_map(fg: np.ndarray, limit: int = 40) -> np.ndarray:
    """Steps of erosion each foreground pixel survives (distance to the background, 4-neighbour)."""
    d = np.zeros(fg.shape, np.int32)
    cur = fg.copy()
    for i in range(1, limit + 1):
        if not cur.any():
            break
        d[cur] = i
        cur = _erode(cur)
    return d


def hex_of(rgb: Any) -> str:
    r, g, b = (int(round(min(255, max(0, v)))) for v in rgb)
    return f"#{r:02X}{g:02X}{b:02X}"


def _open(mask: np.ndarray) -> np.ndarray:
    """Remove single-pixel specks (noise) and keep the shapes."""
    return _shift_any(_erode(mask)) & mask


def _side_extras(outer: np.ndarray, inner: np.ndarray) -> tuple[list[int], list[int]]:
    """Per row, how far `outer` reaches beyond `inner` on the left and on the right."""
    left, right = [], []
    for r in range(inner.shape[0]):
        ic = np.nonzero(inner[r])[0]
        oc = np.nonzero(outer[r])[0]
        if len(ic) and len(oc):
            left.append(int(ic.min() - oc.min()))
            right.append(int(oc.max() - ic.max()))
    return left, right


def _dilations(mask: np.ndarray, n: int) -> list[np.ndarray]:
    """mask grown by 0..n px, alternating cross and square steps (close to a round outline, like libass)."""
    out = [mask]
    cur = mask
    for i in range(n):
        if i % 2:
            sq = cur.copy()
            sq[1:, 1:] |= cur[:-1, :-1]; sq[:-1, :-1] |= cur[1:, 1:]; sq[1:, :-1] |= cur[:-1, 1:]; sq[:-1, 1:] |= cur[1:, :-1]
            cur = _shift_any(sq)
        else:
            cur = _shift_any(cur)
        out.append(cur)
    return out


def _shift(mask: np.ndarray, dx: int, dy: int) -> np.ndarray:
    out = np.zeros_like(mask)
    h, w = mask.shape
    ys, yd = (slice(0, h - dy), slice(dy, h)) if dy >= 0 else (slice(-dy, h), slice(0, h + dy))
    xs, xd = (slice(0, w - dx), slice(dx, w)) if dx >= 0 else (slice(-dx, w), slice(0, w + dx))
    out[yd, xd] = mask[ys, xs]
    return out


def fit_outline_shadow(fill: np.ndarray, body: np.ndarray, max_w: int = 16, max_d: int = 10) -> tuple[int, int, int, float]:
    """Outline width w and shadow offset (dx, dy) whose drawing best covers the measured letters+outline+shadow:
    body ≈ fill grown by w, plus the same shape moved by (dx, dy). Returns (w, dx, dy, overlap 0..1)."""
    grown = _dilations(fill, max_w)
    def iou(a: np.ndarray) -> float:
        u = float((a | body).sum())
        return float((a & body).sum()) / u if u else 0.0
    w = max(range(max_w + 1), key=lambda k: iou(grown[k]))
    best = (w, 0, 0, iou(grown[w]))
    for dy in range(-max_d, max_d + 1):
        for dx in range(-max_d, max_d + 1):
            if dx or dy:
                sc = iou(grown[w] | _shift(grown[w], dx, dy))
                if sc > best[3] + 0.002:
                    best = (w, dx, dy, sc)
    w0, dx, dy, _ = best
    for k in range(max(0, w0 - 3), min(max_w, w0 + 3) + 1):
        sc = iou(grown[k] | (_shift(grown[k], dx, dy) if dx or dy else grown[k]))
        if sc > best[3] + 0.002:
            best = (k, dx, dy, sc)
    return best


def measure_look(img: np.ndarray, empty: np.ndarray | None = None, outer: np.ndarray | None = None,
                 bg_moving: bool = False) -> dict[str, Any]:
    """Look of the text in a crop that holds just the subtitle block (with a little margin around it).

    img: RGB crop at the steady moment; empty: the same crop without text (strongly recommended: then the text
    is found as what differs from the picture, which works on any background)."""
    h, w, _ = img.shape
    ring = np.zeros((h, w), bool)
    ring[:3], ring[-3:], ring[:, :3], ring[:, -3:] = True, True, True, True
    result: dict[str, Any] = {}
    plate = False
    # outer: pixels just outside the box at the same moment; bg_moving: the picture outside the box changed
    # between the empty moment and this one (then the empty frame cannot show what is text)
    if bg_moving:
        empty = None
    if empty is not None:
        diff = np.abs(img.astype(np.int16) - empty.astype(np.int16)).max(-1)
        fg = _open(diff > 40)
        ring_even = float(np.std(img[ring].astype(np.float32), axis=0).mean()) < 14
        if fg[ring].mean() > 0.6 and ring_even:        # the whole box changed to one colour: a plate
            plate = True
            plate_col = np.median(img[ring], axis=0)
            under = np.median(empty[ring], axis=0).astype(np.float32)
            span = float(np.abs(plate_col.astype(np.float32) - under).max())
            result["plate_color"] = hex_of(plate_col)
            result["plate_opacity_estimate"] = round(min(1.0, max(0.2, span / 200)), 2)
            fg = _open(np.abs(img.astype(np.int16) - plate_col.astype(np.int16)).max(-1) > 40)
    else:
        centers0, lab0 = kmeans(img.reshape(-1, 3), 5)
        lab0 = lab0.reshape(h, w)
        bg_ids = [i for i in range(len(centers0)) if (lab0[ring] == i).mean() > 0.12]
        fg = _open(~np.isin(lab0, bg_ids))
        ring_col = np.median(img[ring], axis=0).astype(np.float32)
        differs = outer is None or float(np.abs(ring_col - np.median(outer, axis=0).astype(np.float32)).max()) > 25
        if float(np.std(img[ring].astype(np.float32), axis=0).mean()) < 10 and differs:
            plate = True
            result["plate_color"] = hex_of(ring_col)
    if fg.sum() < 30:
        raise RefError("no text found in the box: give a box around the subtitle at a moment it is fully visible")
    px = img[fg]
    centers, lab = kmeans(px, 3)
    full = np.full((h, w), -1); full[fg] = lab
    depth = depth_map(fg)
    count = np.array([(lab == i).sum() for i in range(len(centers))])
    # text does not run into the edge of the box; a colour that does is picture (or plate), not letters
    on_ring = {i: float((full[ring] == i).sum()) / max(1, ring.sum()) for i in range(len(centers))}
    cand = [i for i in range(len(centers)) if count[i] > 0.04 * len(px) and on_ring[i] < 0.05]
    if not cand:
        cand = [i for i in range(len(centers)) if count[i] > 0.04 * len(px)]
    mean_depth = {i: float(depth[full == i].mean()) for i in cand}
    fill_id = max(cand, key=lambda i: (mean_depth[i], count[i]))
    fill = _open(full == fill_id)
    if not fill.any():
        raise RefError("the letters are too thin or too small in this box: take a moment where the text is larger, "
                       "or a tighter box")
    inner = _erode(fill)
    result["text_color"] = hex_of(np.median(img[inner if inner.sum() > 20 else fill], axis=0))
    result["plate"] = plate
    # outline: the colour right next to the letters, grown outward while the colour stays the same
    near = _shift_any(_shift_any(fill)) & ~fill
    rows_f = np.nonzero(fill.any(1))[0]
    fill_h = float(rows_f.max() - rows_f.min() + 1)
    outline_mask = np.zeros_like(fill)
    if near.any() and not plate:
        ol_col = np.median(img[near], axis=0).astype(np.float32)
        bg_ref = (np.median(empty[near], axis=0).astype(np.float32) if empty is not None
                  else np.median(img[ring], axis=0).astype(np.float32))
        if np.abs(ol_col - np.median(img[fill], axis=0)).max() > 60 and np.abs(ol_col - bg_ref).max() > 35:
            close = np.abs(img.astype(np.float32) - ol_col).max(-1) < 45
            cur = fill.copy()
            for _ in range(int(0.6 * fill_h)):
                grown = _shift_any(cur) & (close | cur)
                if (grown == cur).all():
                    break
                cur = grown
            outline_mask = cur & ~fill
            result["outline_color"] = hex_of(ol_col)
    if outline_mask.any():
        body = fill | outline_mask
        w, dx, dy, fit = fit_outline_shadow(fill, body)
        result["outline_px"] = float(w)
        result["shadow_offset_px"] = [dx, dy]
        result["outline_fit"] = round(fit, 3)
        fg = body
    else:
        result["outline_px"] = 0
        result["shadow_offset_px"] = [0, 0]
        fg = fill
    # half-transparent shadow: the picture got darker right next to the letters, more on one side
    if empty is not None and not plate:
        lum = lambda a: a.astype(np.float32) @ np.array([0.299, 0.587, 0.114], np.float32)
        dark = lum(empty) - lum(img)
        band = fg.copy()
        for _ in range(max(2, int(0.35 * fill_h))):
            band = _shift_any(band)
        shadow = _open(band & ~fg & (dark > 18))
        if shadow.sum() > 0.05 * fg.sum():
            base_body = fg
            grown = _dilations(fill, 16)
            w = int(result.get("outline_px", 0))
            def iou(a: np.ndarray, b: np.ndarray) -> float:
                u = float((a | b).sum())
                return float((a & b).sum()) / u if u else 0.0
            target = base_body | shadow
            best = (0, 0, iou(base_body, target))
            for sy in range(-12, 13):
                for sx in range(-12, 13):
                    if sx or sy:
                        sc = iou(base_body | _shift(grown[w], sx, sy), target)
                        if sc > best[2] + 0.002:
                            best = (sx, sy, sc)
            if best[0] or best[1]:
                result["shadow_offset_px"] = [best[0], best[1]]
                lum_e = lum(empty)
                base_l = float(lum_e[shadow].mean()) or 1
                result["shadow_alpha"] = round(min(1.0, float(dark[shadow].mean()) / base_l), 2)
                result["shadow_color"] = "#000000"
    # lines, text height (letters only, without outline) and alignment
    text = fg
    rows = np.nonzero(text.any(1))[0]
    lines = []
    if len(rows):
        a0 = prev = rows[0]
        for r in rows[1:]:
            if r - prev > max(2, 0.04 * h):
                lines.append((a0, prev)); a0 = r
            prev = r
        lines.append((a0, prev))
    boxes = []
    for a, b in lines:
        cols = np.nonzero(text[a:b + 1].any(0))[0]
        frows = np.nonzero(fill[a:b + 1].any(1))[0]
        fh = int(frows.max() - frows.min() + 1) if len(frows) else b - a + 1
        boxes.append({"top": int(a), "bottom": int(b), "left": int(cols.min()), "right": int(cols.max()), "fill_h": fh})
    result["lines"] = len(boxes)
    if boxes:
        result["line_height_px"] = round(float(np.median([b["fill_h"] for b in boxes])), 1)
        result["line_gap_px"] = round(float(np.median([boxes[i + 1]["top"] - boxes[i]["bottom"]
                                                         for i in range(len(boxes) - 1)])), 1) if len(boxes) > 1 else None
        lefts = [b["left"] for b in boxes]; mids = [(b["left"] + b["right"]) / 2 for b in boxes]
        result["align"] = ("left" if len(boxes) > 1 and np.ptp(lefts) < 0.5 * np.ptp(mids) else "center")
        result["block_px"] = {"left": min(lefts), "top": boxes[0]["top"], "right": max(b["right"] for b in boxes),
                              "bottom": boxes[-1]["bottom"]}
    result["_masks"] = {"fill": fill, "text": text}
    return result


# ---------------------------------------------------------------- fonts

def font_files_for(path: Path) -> str:
    return _run(["fc-query", "-i", "0", "-f", "%{family[0]}", str(path)]).decode().strip()


def full_name(path: Path) -> str:
    """Full font name (e.g. 'Rubik ExtraBold'): libass picks the exact weight by it."""
    out = _run(["fc-query", "-i", "0", "-f", "%{fullname[0]}", str(path)]).decode().strip()
    return out or font_files_for(path)


def google_fetch(family: str, weight: int) -> Path | None:
    """Static TTF of one Google Fonts family and weight (cached); None when that weight does not exist."""
    GOOGLE_DIR.mkdir(parents=True, exist_ok=True)
    target = GOOGLE_DIR / f"{family.replace(' ', '')}-{weight}.ttf"
    if target.is_file() and target.stat().st_size > 1000:
        return target
    miss = GOOGLE_DIR / f".{target.name}.missing"
    if miss.exists():
        return None
    url = "https://fonts.googleapis.com/css2?family=" + urllib.parse.quote(family) + f":wght@{weight}"
    try:
        with urllib.request.urlopen(url, timeout=30) as resp:  # noqa: S310 (fixed Google Fonts API host)
            css = resp.read().decode()
        m = re.search(r"url\((https://fonts\.gstatic\.com/[^)]+\.ttf)\)", css)
        if not m:
            miss.touch(); return None
        with urllib.request.urlopen(m.group(1), timeout=60) as resp:  # noqa: S310
            target.write_bytes(resp.read())
    except OSError:
        miss.touch()
        return None
    if font_library.has_ukrainian(target):
        target.unlink(); miss.touch()
        return None
    return target


def candidates(google: bool = True, families: list[str] | None = None, own: list[Path] | None = None) -> list[dict[str, Any]]:
    """Fonts to try: own files first, then the AI LAB library, then Google Fonts (downloaded and checked)."""
    out = []
    for p in own or []:
        out.append({"source": "own", "family": font_files_for(p), "name": full_name(p), "weight": None, "file": str(p)})
    for key, entry in font_library.fonts().items():
        for w in sorted({int(x) for x in entry["instances"]} & set(WEIGHTS)) or [400]:
            f = font_library.font_file(key)
            if f.is_file():
                out.append({"source": "library", "key": key, "family": entry["family"], "weight": w, "file": str(f),
                            "name": font_library.instance_name(key, w)})
    if google:
        for fam in families or GOOGLE_FAMILIES:
            for w in WEIGHTS:
                p = google_fetch(fam, w)
                if p:
                    out.append({"source": "google", "family": fam, "weight": w, "file": str(p), "name": full_name(p)})
    return out


def _load_font(c: dict[str, Any], size: int) -> ImageFont.FreeTypeFont:
    f = ImageFont.truetype(c["file"], size)
    if c.get("weight") and c["source"] == "library":
        try:   # variable library fonts: set the weight axis
            f.set_variation_by_axes([c["weight"]])
        except (OSError, ValueError):
            pass
    return f


def _glyph_mask(text: str, c: dict[str, Any], size: int = 120) -> np.ndarray:
    font = _load_font(c, size)
    l, t, r, b = font.getbbox(text)
    im = Image.new("L", (max(1, r - l + 8), max(1, b - t + 8)), 0)
    ImageDraw.Draw(im).text((4 - l, 4 - t), text, font=font, fill=255)
    a = np.asarray(im) > 127
    ys, xs = np.nonzero(a)
    return a[ys.min(): ys.max() + 1, xs.min(): xs.max() + 1] if len(ys) else a


def _crop(mask: np.ndarray) -> np.ndarray:
    ys, xs = np.nonzero(mask)
    return mask[ys.min(): ys.max() + 1, xs.min(): xs.max() + 1]


def _resize(mask: np.ndarray, w: int, h: int) -> np.ndarray:
    return np.asarray(Image.fromarray(mask.astype(np.uint8) * 255).resize((w, h), Image.BILINEAR)) > 127


def shape_score(ref: np.ndarray, cand: np.ndarray) -> float:
    """1 = same glyph shapes. Height normalised; width difference and pixel overlap both count."""
    ref, cand = _crop(ref), _crop(cand)
    rh, rw = ref.shape
    cw = max(1, round(cand.shape[1] * rh / cand.shape[0]))
    width_pen = math.exp(-abs(math.log(cw / rw)) * 4)
    c = _resize(cand, rw, rh)
    inter, union = float((c & ref).sum()), float((c | ref).sum())
    # stroke thickness (weight): mean distance to the edge inside the letters
    tr, tc = float(depth_map(ref)[ref].mean()), float(depth_map(c)[c].mean()) if c.any() else 0.0
    weight_pen = math.exp(-abs(math.log(max(tc, 0.1) / max(tr, 0.1))) * 3)
    return round((inter / union if union else 0) * width_pen * weight_pen, 4)


def match_font(fill_line: np.ndarray, text: str, cands: list[dict[str, Any]], top: int = 5) -> list[dict[str, Any]]:
    """Rank candidate fonts by how well `text` drawn with them matches the measured glyphs of one line."""
    if not text.strip():
        raise RefError("type the reference text of that line exactly (it is used only to compare shapes)")
    scored = []
    for c in cands:
        try:
            scored.append({**c, "score": shape_score(fill_line, _glyph_mask(text, c))})
        except (OSError, ValueError):
            continue
    scored.sort(key=lambda c: -c["score"])
    return scored[:top]


def calibrate_size(family: str, text: str, target_px: float, workdir: Path) -> int:
    """libass font size whose drawn `text` is target_px tall on the 1080x1920 canvas (measured, not guessed)."""
    def height_at(size: int) -> float:
        ass = workdir / "cal.ass"
        ass.write_text("[Script Info]\nScriptType: v4.00+\nPlayResX: 1080\nPlayResY: 1920\n\n[V4+ Styles]\n"
                       "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, "
                       "Italic, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
                       f"Style: S,{family},{size},&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,1,0,0,5,10,10,10,1\n\n"
                       "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
                       f"Dialogue: 0,0:00:00.00,0:00:01.00,S,,0,0,0,,{{\\q2\\pos(540,960)}}{text}\n", encoding="utf-8")
        raw = _run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "color=black:s=1080x1920:d=1",
                    "-vf", f"ass='{ass}'", "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "gray", "-"])
        a = np.frombuffer(raw, np.uint8).reshape(1920, 1080) > 127
        rows = np.nonzero(a.any(1))[0]
        return float(rows.max() - rows.min() + 1) if len(rows) else 0.0
    h100 = height_at(100)
    if h100 <= 0:
        raise RefError(f"font {family} draws nothing (not installed for libass?)")
    size = max(8, round(100 * target_px / h100))
    got = height_at(size)
    if got > 0:
        size = max(8, round(size * target_px / got))
    return size


def calibrate_outline(name: str, size: int, text: str, text_hex: str, outline_hex: str, measured: float,
                      workdir: Path) -> int:
    """libass outline width that, drawn with this font and size and measured the same way, gives `measured`."""
    def ass_col(h: str) -> str:
        return f"&H00{h[5:7]}{h[3:5]}{h[1:3]}"
    def measure(w: int) -> float:
        ass = workdir / "ol.ass"
        ass.write_text("[Script Info]\nScriptType: v4.00+\nPlayResX: 1080\nPlayResY: 1920\nScaledBorderAndShadow: yes\n\n"
                       "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
                       "Bold, Italic, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
                       f"Style: S,{name},{size},{ass_col(text_hex)},{ass_col(text_hex)},{ass_col(outline_hex)},&H00000000,0,0,1,{w},0,5,10,10,10,1\n\n"
                       "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
                       f"Dialogue: 0,0:00:00.00,0:00:01.00,S,,0,0,0,,{{\\q2\\pos(540,960)}}{text}\n", encoding="utf-8")
        raw = _run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "color=0x808080:s=1080x1920:d=1",
                    "-vf", f"ass='{ass}'", "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"])
        img = np.frombuffer(raw, np.uint8).reshape(1920, 1080, 3)
        rows = np.nonzero((np.abs(img.astype(np.int16) - 128).max(-1) > 40).any(1))[0]
        crop = img[max(0, rows.min() - 20): rows.max() + 20]
        m = measure_look(crop, outer=np.full((10, 3), 128, np.uint8))   # plain grey around: no plate
        return float(m.get("outline_px", 0))
    best, best_err = round(measured), float("inf")
    for w in range(max(0, round(measured) - 1), round(measured) + 5):
        err = abs(measure(w) - measured)
        if err < best_err:
            best, best_err = w, err
    return best


# ---------------------------------------------------------------- motion

def _box_blur(a: np.ndarray, r: int) -> np.ndarray:
    """Mean over a (2r+1)^2 window, edges clamped (a: h x w float)."""
    r = max(1, r)
    p = np.pad(a, r, mode="edge")
    c = np.cumsum(np.cumsum(p, 0), 1)
    c = np.pad(c, ((1, 0), (1, 0)))
    k = 2 * r + 1
    return (c[k:, k:] - c[:-k, k:] - c[k:, :-k] + c[:-k, :-k]) / (k * k)


def background(frame: np.ndarray, empty: np.ndarray, texty: np.ndarray, ring: np.ndarray, r: int) -> np.ndarray:
    """The picture behind the text in this frame: the empty frame while the picture stands still, otherwise the
    frame itself with the text-coloured pixels filled from their surroundings."""
    f = frame.astype(np.float32)
    if float(np.abs(f[ring] - empty.astype(np.float32)[ring]).mean()) < 12:
        return empty.astype(np.float32)
    keep = (~texty).astype(np.float32)
    w = _box_blur(keep, r)
    out = np.empty_like(f)
    for ch in range(3):
        out[..., ch] = _box_blur(f[..., ch] * keep, r) / np.maximum(w, 1e-3)
    return out


def alpha_map(frame: np.ndarray, bg: np.ndarray, fill: np.ndarray) -> np.ndarray:
    """How much of the text colour is present in each pixel (0..1), against the picture behind it."""
    d = fill[None, None, :] - bg
    norm = (d ** 2).sum(-1)
    a = ((frame.astype(np.float32) - bg) * d).sum(-1) / np.maximum(norm, 1)
    a[norm < 40 ** 2] = 0
    return np.clip(a, 0, 1)


def stats(mask: np.ndarray, weight: np.ndarray | None = None) -> dict[str, float] | None:
    wgt = mask.astype(np.float32) if weight is None else weight * mask
    m = float(wgt.sum())
    if m < 8:
        return None
    ys, xs = np.indices(mask.shape)
    cx, cy = float((xs * wgt).sum() / m), float((ys * wgt).sum() / m)
    sxx = float(((xs - cx) ** 2 * wgt).sum() / m); syy = float(((ys - cy) ** 2 * wgt).sum() / m)
    sxy = float(((xs - cx) * (ys - cy) * wgt).sum() / m)
    angle = 0.5 * math.degrees(math.atan2(2 * sxy, sxx - syy))
    return {"mass": m, "cx": cx, "cy": cy, "spread": math.sqrt(sxx + syy), "angle": angle}


def alpha_stack(stack: np.ndarray, empty: np.ndarray, fill_rgb: Any, text_h: float) -> np.ndarray:
    fill = np.array(fill_rgb, np.float32)
    h, w = stack.shape[1:3]
    ring = np.zeros((h, w), bool)
    ring[:3], ring[-3:], ring[:, :3], ring[:, -3:] = True, True, True, True
    out = np.zeros(stack.shape[:3], np.float32)
    r = int(max(4, text_h * 0.8))
    for i, fr in enumerate(stack):
        # light 3x3 smoothing: compression noise must not count as text
        fr = np.stack([_box_blur(fr[..., c].astype(np.float32), 1) for c in range(3)], -1)
        texty = np.abs(fr - fill).max(-1) < 90
        texty = _shift_any(_shift_any(texty))
        out[i] = alpha_map(fr, background(fr, empty, texty, ring, r), fill)
    return out


def core_height(mask: np.ndarray) -> float:
    """Height of the letters without descenders and accents (rows with at least 40 % of the busiest row):
    the unit for offsets, the same for any text in the same font and size."""
    rows = mask.sum(1).astype(np.float32)
    if not rows.any():
        return 1.0
    core = np.nonzero(rows >= 0.4 * rows.max())[0]
    return float(core.max() - core.min() + 1)


def track(stack: np.ndarray, empty: np.ndarray, steady_index: int, fps: float, fill_rgb: Any,
          words: list[tuple[int, int]] | None = None) -> dict[str, Any]:
    """Keyframes of the whole text (and of every word box) relative to the steady frame.

    Every frame: o = opacity, dx/dy = offset of the centre in text heights, s = scale, r = rotation (deg,
    clockwise), soft = share of half-transparent text pixels (blur), all relative to the steady frame."""
    rough = np.abs(stack[steady_index].astype(np.float32) - np.array(fill_rgb, np.float32)).max(-1) < 60
    rows = np.nonzero(rough.any(1))[0]
    if not len(rows):
        raise RefError("the text colour is not found at --steady-at: check the time, the box and the look")
    text_h = float(rows.max() - rows.min() + 1)
    alphas = alpha_stack(stack, empty, fill_rgb, text_h)
    ref_a = alphas[steady_index]
    ref_mask = ref_a > 0.5
    if ref_mask.sum() < 8:
        raise RefError("the steady frame shows no text against the picture behind it")
    text_h = core_height(ref_mask)
    ref_level = float(ref_a[ref_mask].mean())

    def one(region: np.ndarray | None) -> list[dict[str, float]]:
        ref_m = ref_mask if region is None else ref_mask & region
        ref_s = stats(ref_m)
        ref_m_dil = ref_m.copy()
        for _ in range(int(text_h)):
            ref_m_dil = _shift_any(ref_m_dil)
        out = []
        for i in range(len(stack)):
            a = alphas[i] if region is None else alphas[i] * region
            peak = float(np.percentile(a[ref_m_dil], 95)) if ref_m_dil.any() else 0.0
            peak = max(peak, float(np.percentile(a, 99.5)))
            m = a > 0.5 * peak
            if peak < 0.12 or m.sum() < 0.03 * ref_m.sum():
                out.append({"t": round(i / fps * 1000), "o": 0.0}); continue
            st = stats(m)
            if st is None or ref_s is None:
                out.append({"t": round(i / fps * 1000), "o": 0.0}); continue
            o = min(1.0, float(a[m].mean()) / ref_level)
            s = st["spread"] / ref_s["spread"] if ref_s["spread"] else 1.0
            soft = float(((a > 0.15 * peak) & (a < 0.75 * peak)).sum()) / max(1.0, float((a > 0.15 * peak).sum()))
            out.append({"t": round(i / fps * 1000), "o": round(o, 3), "dx": round((st["cx"] - ref_s["cx"]) / text_h, 3),
                        "dy": round((st["cy"] - ref_s["cy"]) / text_h, 3), "s": round(s, 3),
                        "r": round(st["angle"] - ref_s["angle"], 1), "soft": round(soft, 3)})
        return out

    result: dict[str, Any] = {"fps": fps, "text_height_px": text_h, "frames": len(stack), "group": one(None)}
    if words:
        result["words"] = []
        for (x0, x1) in words:
            region = np.zeros(ref_mask.shape, bool)
            pad = int(text_h * 0.6)
            region[:, max(0, x0 - pad): x1 + pad] = True
            curve = one(region)
            appear = next((k["t"] for k in curve if k.get("o", 0) >= 0.5), None)
            result["words"].append({"x0": x0, "x1": x1, "appear_ms": appear, "curve": curve})
    result["_steady_mask"] = ref_mask
    return result


def word_spans(mask: np.ndarray, text_h: float) -> list[tuple[int, int]]:
    """Columns of words in a one-line text mask: gaps wider than a quarter of the text height split words."""
    cols = mask.any(0)
    spans, start, gap = [], None, 0
    for x, on in enumerate(cols):
        if on:
            if start is None:
                start = x
            gap = 0
            end = x
        elif start is not None:
            gap += 1
            if gap > 0.25 * text_h:
                spans.append((start, end)); start = None
    if start is not None:
        spans.append((start, end))
    return spans


def _settled(k: dict[str, float]) -> bool:
    return (k.get("o", 0) >= 0.97 and abs(k.get("dx", 0)) < 0.04 and abs(k.get("dy", 0)) < 0.04
            and abs(k.get("s", 1) - 1) < 0.03 and abs(k.get("r", 0)) < 1.5)


GEOM = ("dx", "dy", "s", "r")


def _fix_faint(seq: list[dict[str, float]], faint: float = 0.25) -> None:
    """Nearly transparent frames give unreliable shapes: continue the motion of the nearest two reliable frames."""
    good = [i for i, k in enumerate(seq) if k.get("o", 0) >= faint and "dx" in k]
    if len(good) < 2:
        return
    for i, k in enumerate(seq):
        if i in good or "dx" not in k:
            continue
        a, b = (good[0], good[1]) if i < good[0] else (good[-2], good[-1])
        k["soft"] = seq[a if i < good[0] else b].get("soft", 0.0)
        span = seq[b]["t"] - seq[a]["t"] or 1
        for g in GEOM:
            slope = (seq[b][g] - seq[a][g]) / span
            k[g] = round(seq[a][g] + slope * (k["t"] - seq[a]["t"]), 3)


def entrance(curve: list[dict[str, float]], fps: float) -> list[dict[str, float]]:
    """From the last frame without text (o = 0, geometry of the first visible frame) to the first settled frame."""
    first = next((i for i, k in enumerate(curve) if k.get("o", 0) > 0.03 and "dx" in k), None)
    if first is None:
        return []
    last = next((i for i in range(first, len(curve)) if _settled(curve[i]) and
                 (i + 1 >= len(curve) or _settled(curve[i + 1]))), len(curve) - 1)
    seq = [dict(k) for k in curve[first: last + 1]]
    _fix_faint(seq)
    lead = {**seq[0], "o": 0.0, "t": seq[0]["t"] - 1000 / fps} if first > 0 else None
    seq = ([lead] if lead else []) + seq
    t0 = seq[0]["t"]
    return [{**k, "t": round(k["t"] - t0)} for k in seq]


def leaving(curve: list[dict[str, float]], steady_index: int, fps: float) -> list[dict[str, float]]:
    """From the last settled frame after the steady moment to the first frame without text."""
    after = curve[steady_index:]
    start = next((i for i, k in enumerate(after) if not _settled(k) and
                  (k.get("o", 1) < 0.9 or abs(k.get("dx", 0)) > 0.12 or abs(k.get("dy", 0)) > 0.12
                   or abs(k.get("s", 1) - 1) > 0.08)), None)
    if start is None:
        return []
    seq = [dict(k) for k in after[max(0, start - 1):]]
    _fix_faint(seq)
    end = next((i for i, k in enumerate(seq) if k.get("o", 0) <= 0.03), None)
    if end is None:
        seq = seq
    else:
        prev = seq[end - 1] if end > 0 else seq[0]
        seq = seq[:end] + [{**{key: prev.get(key, d) for key, d in (("dx", 0), ("dy", 0), ("s", 1), ("r", 0), ("soft", 0))},
                             "t": seq[end]["t"], "o": 0.0}]
    t0 = seq[0]["t"]
    return [{**{"dx": 0, "dy": 0, "s": 1, "r": 0, "soft": 0}, **k, "t": round(k["t"] - t0)} for k in seq]


def summarize(tr: dict[str, Any], steady_index: int) -> dict[str, Any]:
    """motion.curve for motion.py: enter keyframes, exit keyframes and the word stagger."""
    fps = tr["fps"]
    enter = entrance(tr["group"], fps) or [{"t": 0, "o": 1, "dx": 0, "dy": 0, "s": 1, "r": 0, "soft": 0}]
    exit_ = leaving(tr["group"], steady_index, fps)
    unit, stagger, word_enter = "group", None, None
    if tr.get("words"):
        ap = [w["appear_ms"] for w in tr["words"] if w["appear_ms"] is not None]
        if len(ap) > 1 and max(ap) - min(ap) > 2 * 1000 / fps:
            unit = "word"
            stagger = {"appear_ms": [a - min(ap) for a in ap],
                       "median_gap_ms": float(np.median([b - a for a, b in zip(ap, ap[1:])]))}
            word_enter = entrance(tr["words"][0]["curve"], fps)
    return {"unit": unit, "enter": enter, "exit": exit_, "stagger": stagger, "word_enter": word_enter,
            "text_height_px": tr["text_height_px"], "fps": fps}


def length_ms(curve: list[dict[str, float]]) -> float:
    return float(curve[-1]["t"]) if curve else 0.0


def compare_tracks(a: list[dict[str, float]], b: list[dict[str, float]], fps: float, max_lag: int = 6) -> dict[str, Any]:
    """Two raw per-frame tracks of the same stretch: the time shift that lines up their opacity best, then the
    mean differences of every value over the frames where either shows text (geometry only where both do)."""
    def val(seq: list[dict[str, float]], i: int, key: str, default: float) -> float | None:
        if 0 <= i < len(seq):
            k = seq[i]
            if key == "o":
                return k.get("o", 0.0)
            return k.get(key) if "dx" in k and k.get("o", 0) >= 0.25 else None
        return 0.0 if key == "o" else None
    best, best_err = 0, float("inf")
    for lag in range(-max_lag, max_lag + 1):
        idx = [i for i in range(len(a)) if a[i].get("o", 0) > 0.03 or val(b, i + lag, "o", 0) > 0.03]
        if not idx:
            continue
        err = float(np.mean([abs(a[i].get("o", 0) - (val(b, i + lag, "o", 0) or 0)) for i in idx]))
        if err < best_err - 1e-9:
            best, best_err = lag, err
    out: dict[str, Any] = {"time_shift_ms": round(best * 1000 / fps), "o": round(best_err, 3)}
    for key, default in (("dx", 0.0), ("dy", 0.0), ("s", 1.0), ("r", 0.0)):
        diffs = [abs(va - vb) for i in range(len(a))
                 for va, vb in [(val(a, i, key, default), val(b, i + best, key, default))] if va is not None and vb is not None]
        out[key] = round(float(np.mean(diffs)), 3) if diffs else None
    return out


def curve_distance(a: list[dict[str, float]], b: list[dict[str, float]]) -> dict[str, float]:
    """Mean absolute difference of two keyframe curves (sampled at the same times, ms)."""
    def at(curve: list[dict[str, float]], t: float, key: str, default: float) -> float:
        pts = [(k["t"], k.get(key, default)) for k in curve]
        if not pts:
            return default
        if t <= pts[0][0]:
            return pts[0][1]
        for (ta, va), (tb, vb) in zip(pts, pts[1:]):
            if ta <= t <= tb:
                return va + (vb - va) * ((t - ta) / (tb - ta) if tb > ta else 1)
        return pts[-1][1]
    end = max([k["t"] for k in a + b] or [0])
    times = np.linspace(0, end, 25) if end else [0]
    out = {}
    for key, default in (("o", 1.0), ("dx", 0.0), ("dy", 0.0), ("s", 1.0), ("r", 0.0)):
        out[key] = round(float(np.mean([abs(at(a, t, key, default) - at(b, t, key, default)) for t in times])), 3)
    out["duration_ms"] = [max([k["t"] for k in a] or [0]), max([k["t"] for k in b] or [0])]
    return out


def save_mask_png(mask: np.ndarray, path: Path) -> None:
    Image.fromarray(mask.astype(np.uint8) * 255).save(path)


def temp_dir() -> Path:
    return Path(tempfile.mkdtemp(prefix="ref-text-"))
