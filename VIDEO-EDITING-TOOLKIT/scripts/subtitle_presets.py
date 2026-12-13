"""Word-by-word subtitle style presets for Reels (styles A, C–H).

Turns approved subtitle segments into an ASS document drawn word by word:
  a_full   A «Повна транскрипція»  every spoken word, ≤2 words a line, ≤2 lines
  c_word   C «По одному слову»     one word at a time on an orange tag
  d_blocks D «Блоки»               plate · thin line · big orange word sliding in
  e_case   E «Кейс»                bold CAPS + thin lowercase, groups pile up, orange key word
  f_type   F «Друк і рукопис»      thin text typed letter by letter, one Great Vibes word wiped in
  g_stack  G «Стос»                dense white block, CAPS key lines, stair alignment
  h_label  H «Мітка й пояснення»   CAPS label rises from a mask, thin explanation slides up

Nothing here changes the approved words: presets only lay them out (line breaks, letter case,
no punctuation, which word is drawn larger). Word timings come from the segment's `words`
(Whisper) when they match its text, otherwise they are spread over the segment by length.
Accent words are the segment `parts` marked gold (spoken emphasis). Layout is measured with the
real font files, so no line ever runs past the safe width. Every screen sits in the lower free part of
the frame (LOWER_TOP..BOTTOM), never on the face and never under Instagram's caption and buttons.

Used by video_toolkit.subtitle_ass when the style config has "subtitles": {"preset": "<key>"}.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from functools import lru_cache
from pathlib import Path
from typing import Any

W, H = 1080, 1920
SAFE_LEFT, SAFE_RIGHT, SAFE_TOP, SAFE_BOTTOM = 60, 120, 220, 1500   # Instagram safe zone
# Subtitles always sit in the lower free part of the frame, never on the face.
# In a chest-up talking-head shots the chin is at about y 800 and the hair ends near 1000, so text never
# goes above LOWER_TOP; each screen is anchored with its last line ending on BOTTOM (120 px above SAFE_BOTTOM,
# where Instagram's caption and buttons start).
LOWER_TOP, BOTTOM = 1000, 1380
WHITE = "#FFFFFF"

# Readable on a phone: no subtitle text is drawn smaller than MIN_TEXT px on the
# 1080x1920 frame; main lines are 64-70 px, the size most Reels caption guides give for muted viewing.
# Too long for the width? The line wraps; it never shrinks below MIN_TEXT.
MIN_TEXT = 52
PRESETS: dict[str, dict[str, Any]] = {
    "a_full": {"title": "A · Повна транскрипція", "font": "Montserrat", "size": 66},
    "c_word": {"title": "C · По одному слову", "font": "Montserrat", "size": 64},
    "d_blocks": {"title": "D · Блоки", "font": "Montserrat", "size": 62},
    "e_case": {"title": "E · Кейс", "font": "Montserrat", "size": 88},
    "f_type": {"title": "F · Друк і рукопис", "font": "Montserrat", "size": 62},
    "g_stack": {"title": "G · Стос", "font": "Montserrat", "size": 96},
    "h_label": {"title": "H · Мітка й пояснення", "font": "Montserrat", "size": 100},
}
DEFAULT_PRESET = "a_full"

PUNCT = re.compile(r"[^\w\s\-ʼ'’]|(?<!\w)[-ʼ'’]|[-ʼ'’](?!\w)", re.UNICODE)


# ---------------------------------------------------------------- fonts and measuring

@lru_cache(maxsize=64)
def _font(family: str, weight: int, size: int):
    from PIL import ImageFont  # Pillow ships with the Toolkit requirements
    path = subprocess.run(["fc-match", "-f", "%{file}", f"{family}:weight={_fc_weight(weight)}"],
                          capture_output=True, text=True, check=False).stdout.strip()
    font = ImageFont.truetype(path, size)
    try:
        axes = font.get_variation_axes()
        font.set_variation_by_axes([weight if a.get("name") in (b"Weight", "Weight") else a["default"] for a in axes])
    except Exception:  # static font: nothing to set
        pass
    return font


def _fc_weight(weight: int) -> int:
    # CSS weight -> fontconfig weight scale
    table = {100: 0, 200: 40, 300: 50, 400: 80, 500: 100, 600: 180, 700: 200, 800: 205, 900: 210}
    return table.get(int(round(weight / 100.0)) * 100, 80)


def text_width(text: str, family: str, weight: int, size: int) -> float:
    """Width in ASS pixels: the font's own advance widths, scaled to how libass sizes \\fs."""
    try:
        probe = _font(family, weight, 100)
        return float(probe.getlength(text)) * size / 100.0 * _libass_scale(family, weight)
    except Exception:
        return 0.55 * size * len(text)   # no font file: conservative estimate


@lru_cache(maxsize=64)
def _libass_scale(family: str, weight: int) -> float:
    """libass sizes a font by its line height, not its em, and fonts differ. Measured once per font:
    a reference word is drawn by FFmpeg's libass and compared with Pillow's width at the same size."""
    import tempfile
    from pathlib import Path
    sample = "відповідей можете"
    try:
        with tempfile.TemporaryDirectory() as tmp:
            ass = Path(tmp) / "m.ass"
            png = Path(tmp) / "m.png"
            ass.write_text("\n".join([
                "[Script Info]", "ScriptType: v4.00+", "PlayResX: 1600", "PlayResY: 200", "",
                "[V4+ Styles]",
                "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
                "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
                f"Style: S,{family},100,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,1,0,0,7,0,0,0,1", "",
                "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
                f"Dialogue: 0,0:00:00.00,0:00:01.00,S,,0,0,0,,{{\\pos(20,20)\\b{weight}}}{sample}"]) + "\n", encoding="utf-8")
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=black:s=1600x200", "-vf",
                            f"ass={ass}", "-frames:v", "1", str(png)], check=True, capture_output=True)
            from PIL import Image
            img = Image.open(png).convert("L").point(lambda v: 255 if v > 60 else 0)
            box = img.getbbox()
            ref = _font(family, weight, 100)
            ink = ref.getbbox(sample)
            if not box or not ink:
                return 1.0
            return (box[2] - box[0]) / float(ink[2] - ink[0])
    except Exception:
        return 0.8   # typical libass/Pillow ratio for Google fonts


# ---------------------------------------------------------------- ASS helpers

def ass_time(seconds: float) -> str:
    cs = max(0, int(round(seconds * 100)))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def colour(hex_value: str, alpha: int = 0) -> str:
    v = hex_value.lstrip("#")
    return f"&H{alpha:02X}{v[4:6]}{v[2:4]}{v[0:2]}&".upper()


def esc(text: str) -> str:
    return text.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")


class Doc:
    def __init__(self, font: str):
        self.font = font
        self.events: list[str] = []
        self.boxes: list[dict[str, Any]] = []   # final resting place of every text line, for safe_zone_problems
        self.shapes: list[tuple[float, float]] = []   # top and bottom of every plate / tag

    def extent(self) -> tuple[float, float] | None:
        """Top and bottom of everything drawn (text with its soft shadow, plates)."""
        spans = [(b["top"], b["bottom"] + 8) for b in self.boxes] + self.shapes
        return (min(t for t, _ in spans), max(b for _, b in spans)) if spans else None

    def text(self, start: float, end: float, x: float, y: float, txt: str, *, size: int, weight: int = 700,
             color: str = WHITE, align: int = 7, font: str | None = None, extra: str = "", shadow: bool = True,
             layer: int = 1) -> None:
        """One line of text, top-left (align 7), top-centre (8) or top-right (9) at x,y, with a soft black shadow."""
        if end <= start or not txt.strip():
            return
        fn = font or self.font
        self.boxes.append(_box(x, y, text_width(txt, fn, weight, size), size, align, txt))
        base = f"\\an{align}\\fn{fn}\\b{weight}\\fs{size}\\bord0\\shad0"
        if shadow:   # soft neutral black shadow only, no outline, no glow
            sx = extra.replace("\\1c", "\\XX")  # keep motion/clip, drop colour overrides for the shadow copy
            self.events.append(f"Dialogue: {layer - 1},{ass_time(start)},{ass_time(end)},S,,0,0,0,,"
                               f"{{{base}\\pos({x:.0f},{y + 4:.0f})\\1c&H000000&\\1a&H90&\\blur7{_shift(sx, 0, 4)}}}{esc(txt)}")
        self.events.append(f"Dialogue: {layer},{ass_time(start)},{ass_time(end)},S,,0,0,0,,"
                           f"{{{base}\\pos({x:.0f},{y:.0f})\\1c{colour(color)}{extra}}}{esc(txt)}")

    def box(self, start: float, end: float, x: float, y: float, w: float, h: float, color: str, *, extra: str = "",
            radius: int = 8, layer: int = 0, alpha: int = 0) -> None:
        """A filled rounded rectangle drawn with ASS vector drawing (\\p1)."""
        if end <= start:
            return
        self.shapes.append((y, y + h + (8 if "blur" in extra else 0)))
        r = min(radius, h / 2, w / 2)
        path = (f"m {r:.0f} 0 l {w - r:.0f} 0 b {w:.0f} 0 {w:.0f} 0 {w:.0f} {r:.0f} l {w:.0f} {h - r:.0f} "
                f"b {w:.0f} {h:.0f} {w:.0f} {h:.0f} {w - r:.0f} {h:.0f} l {r:.0f} {h:.0f} b 0 {h:.0f} 0 {h:.0f} 0 {h - r:.0f} "
                f"l 0 {r:.0f} b 0 0 0 0 {r:.0f} 0")
        self.events.append(f"Dialogue: {layer},{ass_time(start)},{ass_time(end)},S,,0,0,0,,"
                           f"{{\\an7\\pos({x:.0f},{y:.0f})\\bord0\\shad0\\1c{colour(color)}\\1a&H{alpha:02X}&{extra}\\p1}}{path}")

    def render(self) -> str:
        head = ["[Script Info]", "ScriptType: v4.00+", f"PlayResX: {W}", f"PlayResY: {H}", "WrapStyle: 2",
                "ScaledBorderAndShadow: yes", "", "[V4+ Styles]",
                "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
                "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
                f"Style: S,{self.font},60,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,1,0,0,7,0,0,0,1",
                "", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]
        return "\n".join(head + self.events) + "\n"


def _box(x: float, y: float, w: float, size: int, align: int, txt: str) -> dict[str, Any]:
    left = x if align in (1, 4, 7) else x - w / 2 if align in (2, 5, 8) else x - w
    return {"left": left, "right": left + w, "top": y, "bottom": y + size, "size": size, "text": txt}


def safe_zone_problems(boxes: list[dict[str, Any]]) -> list[str]:
    """Text outside the Instagram safe zone or smaller than MIN_TEXT."""
    out = []
    for b in boxes:
        if b["left"] < SAFE_LEFT - 1 or b["right"] > W - SAFE_RIGHT + 1:
            out.append(f"outside safe width: {b['text']!r} ({b['left']:.0f}–{b['right']:.0f})")
        if b["top"] < SAFE_TOP or b["bottom"] > SAFE_BOTTOM:
            out.append(f"outside safe height: {b['text']!r} ({b['top']:.0f}–{b['bottom']:.0f})")
        elif b["top"] < LOWER_TOP - 1:
            out.append(f"above the lower zone, may cover the face: {b['text']!r} (top {b['top']:.0f})")
        if b["size"] < MIN_TEXT:
            out.append(f"too small ({b['size']} px): {b['text']!r}")
    return out


def _shift(extra: str, dx: int, dy: int) -> str:
    """Move \\move(...) coordinates of the shadow copy by dx,dy; drop colour overrides (\\XX...)."""
    extra = re.sub(r"\\XX&H[0-9A-Fa-f]+&", "", extra)

    def mv(m: re.Match) -> str:
        n = [float(v) for v in m.group(1).split(",")]
        n[0] += dx; n[1] += dy; n[2] += dx; n[3] += dy
        return "\\move(" + ",".join(f"{v:.0f}" for v in n) + ")"
    return re.sub(r"\\move\(([^)]*)\)", mv, extra)


# ---------------------------------------------------------------- words

def _clean(word: str, *, lower: bool, first: bool) -> str:
    w = PUNCT.sub("", word.strip())
    if not lower or not w:
        return w
    # Lower case except proper names: a capital letter that is not at the start of a sentence stays.
    if not first and w[:1].isupper() and not w.isupper():
        return w
    if w.isupper() and len(w) > 1:   # an acronym (AI, CAE) stays
        return w
    return w.lower()


def segment_words(seg: dict[str, Any], *, lower: bool = True) -> list[dict[str, Any]]:
    """Words of one approved segment with start/end and accent flag; text is the approved text."""
    accent: set[str] = set()
    if seg.get("parts"):
        text = "".join(p.get("text", "") for p in seg["parts"])
        for p in seg["parts"]:
            if p.get("style") in ("gold", "gold_script"):
                accent.update(_clean(t, lower=True, first=False).lower() for t in p.get("text", "").split())
    else:
        text = str(seg.get("text", ""))
    raw = text.split()
    start, end = float(seg["start"]), float(seg["end"])
    timed = [w for w in (seg.get("words") or []) if str(w.get("text", "")).strip()]
    times: list[tuple[float, float]]
    if timed and len(timed) == len(raw):
        times = [(float(w["start"]), float(w["end"])) for w in timed]
    else:   # spread over the segment by letters (the approved text may differ from the raw words)
        total = sum(len(w) + 1 for w in raw) or 1
        times, t = [], start
        for w in raw:
            d = (end - start) * (len(w) + 1) / total
            times.append((t, t + d)); t += d
    out = []
    sentence_start = True
    for word, (a, b) in zip(raw, times):
        clean = _clean(word, lower=lower, first=sentence_start)
        sentence_start = bool(re.search(r"[.!?…]$", word))
        if not clean:
            continue
        out.append({"t": clean, "start": max(start, a), "end": min(end, max(b, a + 0.05)),
                    "accent": clean.lower() in accent, "brk": bool(re.search(r"[,.;:!?…–—]$", word))})
    return out


def _is_key(word: dict[str, Any]) -> bool:
    return word["accent"]


# ---------------------------------------------------------------- layout helpers

def chunk(words: list[dict[str, Any]], per_line: int, lines: int, gap: float = 0.45) -> list[list[list[dict[str, Any]]]]:
    """Split words into screens of ≤`lines` lines with ≤`per_line` words; a long pause starts a new screen."""
    screens: list[list[list[dict[str, Any]]]] = []
    cur: list[list[dict[str, Any]]] = []
    line: list[dict[str, Any]] = []
    prev = None
    for w in words:
        if prev is not None and w["start"] - prev["end"] >= gap and (line or cur):
            if line: cur.append(line)
            screens.append(cur); cur, line = [], []
        line.append(w)
        if len(line) == per_line or w.get("brk"):   # a comma or full stop also ends the line
            cur.append(line); line = []
            if len(cur) == lines or (w.get("brk") and sum(map(len, cur)) >= 2):   # ... and the screen
                screens.append(cur); cur = []
        prev = w
    if line: cur.append(line)
    if cur: screens.append(cur)
    return screens


def fit(text: str, family: str, weight: int, size: int, max_w: float, min_size: int = MIN_TEXT) -> int:
    """Largest size ≤ size (not below min_size) at which text fits max_w (§3: never past the frame edge)."""
    s = max(size, min_size)
    while s - 2 >= min_size and text_width(text, family, weight, s) > max_w:
        s -= 2
    return s


def wrap_fit(words: list[dict[str, Any]], family: str, weight: int, size: int, max_w: float,
             min_size: int = MIN_TEXT, upper: bool = False) -> list[tuple[list[dict[str, Any]], int]]:
    """Lines of words at a readable size: shrink a little (down to min_size), then wrap onto a new line."""
    size = max(size, min_size)

    def txt(ws):
        t = " ".join(w["t"] for w in ws)
        return t.upper() if upper else t
    lines, cur = [], []
    for w in words:
        if cur and text_width(txt(cur + [w]), family, weight, min_size) > max_w:
            lines.append(cur); cur = []
        cur.append(w)
    if cur:
        lines.append(cur)
    return [(ln, fit(txt(ln), family, weight, size, max_w, min_size)) for ln in lines]


def screen_ends(screens, seg_end: float) -> list[float]:
    """Each screen stays until the next one starts (or the segment ends)."""
    ends = []
    for i, sc in enumerate(screens):
        nxt = screens[i + 1][0][0]["start"] if i + 1 < len(screens) else seg_end
        ends.append(max(nxt, sc[-1][-1]["end"]))
    return ends


# ---------------------------------------------------------------- presets

# ---------------------------------------------------------------- whose fonts and colours

# The look belongs to the person who edits, never to somebody else (CLAUDE.md: a voice or design is not carried
# from one person to another). Order: keys in the style config; then a video look the person fixed on purpose
# (PERSONAL-PROFILES/video-subtitle-brand.json, only if the person created it); then the person's approved design system
# (.user-profile/design-tokens.json, or the file named by AI_LAB_DESIGN_TOKENS); then a neutral look that is
# nobody's brand.
NEUTRAL_BRAND = {"font": "Montserrat", "script_font": "Great Vibes", "accent": "#FFD23F",
                 "tag_text": "#1A1A1A", "plate_text": "#1A1A1A", "brand_source": "neutral"}
REPO_ROOT = Path(__file__).resolve().parents[2]
HEX = re.compile(r"^#[0-9A-Fa-f]{6}$")


def _readable_on(hex_value: str) -> str:
    r, g, b = (int(hex_value[i:i + 2], 16) for i in (1, 3, 5))
    return "#1A1A1A" if 0.299 * r + 0.587 * g + 0.114 * b > 150 else "#FFFFFF"


def font_installed(family: str) -> bool:
    got = subprocess.run(["fc-match", "-f", "%{family}", family], capture_output=True, text=True, check=False).stdout
    return family.strip().lower() in [x.strip().lower() for x in got.split(",")]


def brand_from_tokens(tokens: dict[str, Any]) -> dict[str, str]:
    """Subtitle fonts and colours from an approved design-tokens.json (the Carousel Kit format).
    Only values that are really there and usable: a font that is not installed is left out, so the caller's
    fallback applies and brand_problems() can say so. Body text stays white with a shadow: it lies on video."""
    out: dict[str, str] = {}
    if tokens.get("status") != "approved":
        return out
    fonts, colors = tokens.get("fonts") or {}, tokens.get("colors") or {}
    for role, key in (("heading", "font"), ("script", "script_font")):
        family = ((fonts.get(role) or {}).get("family") or "").strip()
        if family:
            out[key if font_installed(family) else key + "_missing"] = family
    accent = (colors.get("accent") or "").strip()
    if HEX.match(accent):
        out["accent"] = accent.upper()
        on_accent = (colors.get("accent_text") or "").strip()
        out["tag_text"] = out["plate_text"] = on_accent.upper() if HEX.match(on_accent) else _readable_on(accent)
    return out


@lru_cache(maxsize=4)
def _file_brand(tokens_path: str, owner_path: str) -> dict[str, str]:
    for path, source in ((owner_path, "owner"), (tokens_path, "design-tokens")):
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8")) if path else None
        except (OSError, ValueError):
            data = None
        if not isinstance(data, dict):
            continue
        found = brand_from_tokens(data) if source == "design-tokens" else {
            k: v for k, v in data.items() if k in NEUTRAL_BRAND and isinstance(v, str)}
        if found:
            return {**found, "brand_source": source}
    return {}


def brand_of(style: dict[str, Any]) -> dict[str, str]:
    """Fonts and colours for this render (see the order above)."""
    tokens = os.environ.get("AI_LAB_DESIGN_TOKENS") or str(REPO_ROOT / ".user-profile" / "design-tokens.json")
    brand = {**NEUTRAL_BRAND, **_file_brand(tokens, str(REPO_ROOT / "PERSONAL-PROFILES" / "video-subtitle-brand.json"))}
    explicit = {"font": style.get("font_name") if style.get("font_override") else None,
                "script_font": style.get("script_font_name") if style.get("font_override") else None,
                "accent": style.get("accent_color_hex"), "tag_text": style.get("accent_text_color_hex"),
                "plate_text": style.get("accent_text_color_hex")}
    for key, value in explicit.items():
        if isinstance(value, str) and value.strip() and (key.endswith("font") or HEX.match(value.strip())):
            brand[key] = value.strip()
    return brand


def brand_problems(style: dict[str, Any]) -> list[str]:
    """What of the person's design system could not be used (empty list = all of it is in the picture)."""
    brand = brand_of(style)
    out = [f"font {brand[k]!r} from the design system is not installed; {brand[k[:-8]]!r} is used instead"
           for k in ("font_missing", "script_font_missing") if k in brand]
    out += [f"font {brand[k]!r} is not installed" for k in ("font", "script_font") if not font_installed(brand[k])]
    return out


def _place(doc: Doc, cfg, draw, block, end: float, *, splittable: bool = True) -> None:
    """Draw one screen in the lower zone, its last line on cfg["bottom"] (subtitles sit
    in the lower free part of the frame, never on the face, never under Instagram's caption and buttons).
    The whole screen is measured first (also lines that appear later), so nothing jumps while it builds up.
    Too tall for the zone? Shrink a little (to 85 %), then split the words into two screens."""
    size0, bottom_at = cfg["size"], cfg["bottom"]
    for k in range(4):
        s = max(MIN_TEXT, int(round(size0 * (1 - 0.05 * k))))
        probe = Doc(doc.font)
        draw(probe, s, 0.0, block, end)
        ext = probe.extent()
        if ext is None:
            return
        top, bottom = ext
        if bottom - top <= bottom_at - LOWER_TOP or k == 3 and not (splittable and len(block) > 1):
            draw(doc, s, bottom_at - bottom, block, end)
            return
    half = len(block) // 2
    _place(doc, cfg, draw, block[:half], block[half]["start"], splittable=splittable)
    _place(doc, cfg, draw, block[half:], end, splittable=splittable)


def p_a_full(doc: Doc, segs, cfg) -> None:
    fam = cfg["font"]
    max_w = W - SAFE_LEFT - SAFE_RIGHT - 80

    def draw(d: Doc, size: int, y: float, sc, end: float) -> None:
        start, lh = sc[0][0]["start"], int(size * 1.18)
        for line in sc:
            txts = [(w["t"].upper() if w["accent"] else w["t"]) for w in line]
            s = fit(" ".join(txts), fam, 800 if any(w["accent"] for w in line) else 700, size, max_w)
            runs = "".join(
                (f"{{\\b800\\1c{colour(cfg['accent'])}}}" if w["accent"] else f"{{\\b700\\1c{colour(WHITE)}}}") + esc(t) + " "
                for w, t in zip(line, txts)).rstrip()
            _runs_line(d, start, end, W / 2, y, runs, s, fam)
            y += lh

    for seg in segs:
        screens = chunk(seg["words"], 2, 2)
        for sc, end in zip(screens, screen_ends(screens, seg["end"])):
            _place(doc, cfg, draw, sc, end, splittable=False)


def _runs_line(doc: Doc, start, end, x, y, runs: str, size: int, fam: str, align: int = 8, extra: str = "") -> None:
    """A centred line made of differently styled runs (already escaped) with the soft shadow."""
    base = f"\\an{align}\\fn{fam}\\fs{size}\\bord0\\shad0"
    plain = re.sub(r"\{[^}]*\}", "", runs).replace("\\{", "{").replace("\\}", "}")
    width, weight = 0.0, 700
    for m in re.finditer(r"(\{[^}]*\})?([^{]*)", runs):   # each run measured at its own weight
        wm = re.search(r"\\b(\d+)", m.group(1) or "")
        weight = int(wm.group(1)) if wm else weight
        width += text_width(m.group(2).replace("\\", ""), fam, weight, size) if m.group(2) else 0.0
    doc.boxes.append(_box(x, y, width, size, align, plain))
    shadow_runs = re.sub(r"\\1c&H[0-9A-F]+&", "", runs)
    doc.events.append(f"Dialogue: 0,{ass_time(start)},{ass_time(end)},S,,0,0,0,,"
                      f"{{{base}\\pos({x:.0f},{y + 4:.0f})\\1c&H000000&\\1a&H90&\\blur7\\fad(60,0){_shift(extra, 0, 4)}}}"
                      + re.sub(r"\{\\b(\d+)[^}]*\}", r"{\\b\1}", shadow_runs))
    doc.events.append(f"Dialogue: 1,{ass_time(start)},{ass_time(end)},S,,0,0,0,,"
                      f"{{{base}\\pos({x:.0f},{y:.0f})\\fad(60,0){extra}}}{runs}")
    del plain


def _key_index(block) -> int:
    for i, w in enumerate(block):
        if w["accent"]:
            return i
    if len(block) == 1:
        return 0
    # the longest word after the plate's first word becomes the big one
    return max(range(1, len(block)), key=lambda i: (len(block[i]["t"]), i))


def _blocks(words, seg_end: float, size: int):
    """Split a segment into blocks of ≤size words at the longest pauses; each block lasts until the next."""
    blocks, cur = [], []
    for w in words:   # close a block at a comma/full stop once it holds 3+ words, or when full
        cur.append(w)
        if len(cur) >= size or (w.get("brk") and len(cur) >= 3):
            blocks.append(cur); cur = []
    if cur:
        if blocks and len(cur) < 3 and len(blocks[-1]) + len(cur) <= size + 2:   # no tiny trailing block
            blocks[-1].extend(cur)
        else:
            blocks.append(cur)
    out = []
    for i, b in enumerate(blocks):
        end = blocks[i + 1][0]["start"] if i + 1 < len(blocks) else max(seg_end, b[-1]["end"])
        out.append((b, end))
    return out


def _groups(words, max_n: int = 3):
    """Groups of 1–3 words; a key (accent) word closes its group."""
    groups, cur = [], []
    for w in words:
        cur.append(w)
        if len(cur) == max_n or w["accent"] or w.get("brk"):
            groups.append(cur); cur = []
    if cur:
        if groups and len(cur) == 1 and len(groups[-1]) < max_n:
            groups[-1].extend(cur)
        else:
            groups.append(cur)
    return groups


def p_c_word(doc: Doc, segs, cfg) -> None:
    fam = cfg["font"]
    words = [w for seg in segs for w in seg["words"]]

    def draw(d: Doc, size: int, y: float, one, end: float) -> None:
        w = one[0]
        tw = text_width(w["t"], fam, 700, size)
        pad_x, pad_y = 18, 10
        bw, bh = tw + 2 * pad_x, size * 1.02 + 2 * pad_y
        x = (W - bw) / 2
        d.box(w["start"], end, x, y + 6, bw, bh, "#000000", alpha=0xA8, extra="\\blur8", layer=0)   # soft shadow
        d.box(w["start"], end, x, y, bw, bh, cfg["accent"], layer=1)
        d.text(w["start"], end, W / 2, y + pad_y - size * 0.06, w["t"], size=size, weight=700, color=cfg["tag_text"],
               align=8, shadow=False, layer=2)

    for i, w in enumerate(words):
        end = words[i + 1]["start"] if i + 1 < len(words) and words[i + 1]["start"] - w["end"] < 0.6 else w["end"] + 0.25
        _place(doc, cfg, draw, [w], end, splittable=False)


def p_d_blocks(doc: Doc, segs, cfg) -> None:
    fam = cfg["font"]
    left, right = SAFE_LEFT + 30, W - SAFE_RIGHT - 20
    max_w = right - left

    def draw(d: Doc, size: int, y: float, block, end: float) -> None:
        start = block[0]["start"]
        key_i = _key_index(block)
        plate = block[:min(2, key_i)] or block[:1]
        key = block[key_i]
        thin = [w for w in block if w not in plate and w is not key and w["start"] < key["start"]]
        after = [w for w in block if w not in plate and w is not key and w["start"] > key["start"]]
        if key in plate:
            plate = [w for w in plate if w is not key] or []
        for ln, ps in wrap_fit(plate, fam, 700, size, max_w - 40):   # orange plate with the first words
            ptxt = " ".join(w["t"] for w in ln)
            pw = text_width(ptxt, fam, 700, ps) + 40
            d.box(start, end, left, y, pw, ps * 1.05 + 20, cfg["accent"], layer=1)
            d.text(start, end, left + 20, y + 8, ptxt, size=ps, weight=700, color=cfg["plate_text"], shadow=False, layer=2)
            y += ps * 1.05 + 34
        for ln, s in wrap_fit(thin, fam, 400, size, max_w):
            d.text(ln[0]["start"], end, left, y, " ".join(w["t"] for w in ln), size=s, weight=400)
            y += s * 1.2
        ks = fit(key["t"], fam, 800, int(size * 2.0), max_w)
        d.text(key["start"], end, right, y, key["t"], size=ks, weight=800, color=cfg["accent"], align=9,
               extra=f"\\move({right + 90:.0f},{y:.0f},{right:.0f},{y:.0f},0,220)\\fad(120,0)")
        y += ks * 1.08
        lines = wrap_fit(after, fam, 400, int(size * 0.85), max_w - 30)
        for i, (ln, s) in enumerate(lines):
            t = " ".join(w["t"] for w in ln)
            t = ("[" if i == 0 else "") + t + ("]" if i == len(lines) - 1 else "")
            d.text(ln[0]["start"], end, right, y, t, size=s, weight=400, align=9)
            y += s * 1.2

    for seg in segs:
        for block, end in _blocks(seg["words"], seg["end"], 6):
            _place(doc, cfg, draw, block, end)


def p_e_case(doc: Doc, segs, cfg) -> None:
    fam = cfg["font"]
    left, max_w = SAFE_LEFT + 30, W - SAFE_LEFT - SAFE_RIGHT - 60

    def draw(d: Doc, size: int, y: float, block, end: float) -> None:
        for gi, g in enumerate(_groups(block)):
            if gi % 2 == 0 or any(w["accent"] for w in g):   # bold CAPS, key word orange
                for ln, s in wrap_fit(g, fam, 800, size, max_w, min_size=72, upper=True):
                    runs = "".join((f"{{\\1c{colour(cfg['accent'])}}}" if w["accent"] else f"{{\\1c{colour(WHITE)}}}")
                                   + esc(w["t"].upper()) + " " for w in ln).rstrip()
                    _runs_line(d, ln[0]["start"], end, left, y, "{\\b800}" + runs, s, fam, align=7)
                    y += s * 1.08
            else:   # thin lowercase continuation
                for ln, s in wrap_fit(g, fam, 300, max(MIN_TEXT, int(size * 0.66)), max_w):
                    d.text(ln[0]["start"], end, left + 4, y + 4, " ".join(w["t"] for w in ln), size=s, weight=300)
                    y += s * 1.35

    for seg in segs:
        for block, end in _blocks(seg["words"], seg["end"], 7):
            _place(doc, cfg, draw, block, end)


def p_f_type(doc: Doc, segs, cfg) -> None:
    fam, script = cfg["font"], cfg["script_font"]
    left, max_w = SAFE_LEFT + 30, W - SAFE_LEFT - SAFE_RIGHT - 60
    cps = 1 / 0.05   # ≈50 ms a letter

    def draw(d: Doc, size: int, y: float, block, end: float) -> None:
        def wrap(ws):
            lines, line = [], []
            for w in ws:
                if line and text_width(" ".join(x["t"] for x in line + [w]), fam, 300, size) > max_w:
                    lines.append(line); line = []
                line.append(w)
            if line: lines.append(line)
            return lines

        def typed(ln, y):
            txt = " ".join(w["t"] for w in ln)
            t0 = ln[0]["start"]
            for n in range(1, len(txt) + 1):   # one event per typed letter, no cursor
                a = t0 + (n - 1) / cps
                b = t0 + n / cps if n < len(txt) else end
                d.text(a, max(b, a + 0.01), left, y, txt[:n], size=size, weight=300)

        ki = next((i for i, w in enumerate(block) if w["accent"]), None)
        if ki is None:
            ki = max(range(len(block)), key=lambda i: (len(block[i]["t"]), -i))
        key = block[ki]
        for ln in wrap(block[:ki]):
            typed(ln, y); y += size * 1.3
        ks = fit(key["t"], script, 400, int(size * 3.0), max_w)
        kw = text_width(key["t"], script, 400, ks)
        top, bottom = y - 30, y + ks * 1.5
        clip_from = f"\\clip({left - 30:.0f},{top:.0f},{left - 29:.0f},{bottom:.0f})"
        clip_to = f"\\clip({left - 30:.0f},{top:.0f},{left + kw + 40:.0f},{bottom:.0f})"
        d.text(key["start"], end, left, y - ks * 0.12, key["t"], size=ks, weight=400, color=cfg["accent"], font=script,
               extra=f"{clip_from}\\t(0,380,{clip_to})")
        y += ks * 0.95
        for ln in wrap(block[ki + 1:]):
            typed(ln, y); y += size * 1.3

    for seg in segs:
        for block, end in _blocks(seg["words"], seg["end"], 7):
            _place(doc, cfg, draw, block, end)


def p_g_stack(doc: Doc, segs, cfg) -> None:
    fam = cfg["font"]
    left, right, max_w = SAFE_LEFT + 30, W - SAFE_RIGHT - 20, W - SAFE_LEFT - SAFE_RIGHT - 50
    aligns = [(7, left), (8, (left + right) / 2), (9, right), (7, left)]

    def draw(d: Doc, size: int, y: float, block, end: float) -> None:
        for gi, g in enumerate(_groups(block)):
            al, x = aligns[gi % 4]
            if gi % 2 == 0 or any(w["accent"] for w in g):
                for li, (ln, s) in enumerate(wrap_fit(g, fam, 800, size, max_w, min_size=72, upper=True)):
                    extra = (f"\\move({x - 160:.0f},{y:.0f},{x:.0f},{y:.0f},0,570)\\fad(370,0)"
                             if gi == 0 and li == 0 else "")
                    d.text(ln[0]["start"], end, x, y, " ".join(w["t"] for w in ln).upper(), size=s, weight=800,
                           align=al, extra=extra)
                    y += s * 1.02
            else:
                for ln, s in wrap_fit(g, fam, 700, max(MIN_TEXT, int(size * 0.66)), max_w):
                    d.text(ln[0]["start"], end, x, y + 6, " ".join(w["t"] for w in ln), size=s, weight=700, align=al)
                    y += s * 1.25

    for seg in segs:
        for block, end in _blocks(seg["words"], seg["end"], 7):
            _place(doc, cfg, draw, block, end)


def p_h_label(doc: Doc, segs, cfg) -> None:
    fam = cfg["font"]
    left, max_w = SAFE_LEFT + 30, W - SAFE_LEFT - SAFE_RIGHT - 60

    def draw(d: Doc, size: int, y: float, block, end: float) -> None:
        groups = _groups(block)
        label, rest = groups[0], [w for g in groups[1:] for w in g]
        for ln, ls in wrap_fit(label, fam, 800, size, max_w, min_size=72, upper=True):
            mask = f"\\clip({left - 20:.0f},{y - 10:.0f},{W - SAFE_RIGHT:.0f},{y + ls * 1.12:.0f})"
            d.text(ln[0]["start"], end, left, y, " ".join(w["t"] for w in ln).upper(), size=ls, weight=800,
                   extra=f"{mask}\\move({left:.0f},{y + ls:.0f},{left:.0f},{y:.0f},0,200)")
            y += ls * 1.1
        for ln, s in wrap_fit(rest, fam, 300, max(MIN_TEXT, int(size * 0.6)), max_w):
            runs = "".join((f"{{\\b800\\1c{colour(cfg['accent'])}}}" + esc(w["t"].upper()) if w["accent"]
                            else f"{{\\b300\\1c{colour(WHITE)}}}" + esc(w["t"])) + " " for w in ln).rstrip()
            _runs_line(d, ln[0]["start"], end, left, y, runs, s, fam, align=7,
                       extra=f"\\move({left:.0f},{y + 22:.0f},{left:.0f},{y:.0f},0,190)")
            y += s * 1.3

    for seg in segs:
        for block, end in _blocks(seg["words"], seg["end"], 7):
            _place(doc, cfg, draw, block, end)


RENDERERS = {"a_full": p_a_full, "c_word": p_c_word, "d_blocks": p_d_blocks, "e_case": p_e_case,
             "f_type": p_f_type, "g_stack": p_g_stack, "h_label": p_h_label}


def size_scale_of(style: dict[str, Any]) -> float:
    """Size relative to the preset's own sizes. An older plain-style font_size (58 = the Toolkit default) is
    read as a scale. Never below 0.82, so even C's 64 px tag stays above MIN_TEXT; never above 1.4."""
    if isinstance(style.get("size_scale"), (int, float)):
        scale = float(style["size_scale"])
    elif isinstance(style.get("font_size"), (int, float)) and "preset" in style:
        scale = float(style["font_size"]) / 58.0
    else:
        scale = 1.0
    return max(0.82, min(1.4, scale))


def preset_ass(segments: list[dict[str, Any]], style: dict[str, Any]) -> str:
    """ASS for already time-mapped segments (output timeline) in the chosen preset."""
    key = style.get("preset") or DEFAULT_PRESET
    if key not in RENDERERS:
        raise ValueError(f"Unknown subtitle preset: {key}. Known: {', '.join(RENDERERS)}")
    cfg = {**PRESETS[key], **brand_of(style)}
    cfg["size"] = int(round(cfg["size"] * size_scale_of(style)))
    cfg["bottom"] = BOTTOM
    if isinstance(style.get("bottom"), (int, float)):   # raise the subtitles a little, never into the face zone
        cfg["bottom"] = max(LOWER_TOP + 200, min(BOTTOM, int(style["bottom"])))
    lower = style.get("lowercase", True)
    segs = []
    for seg in segments:
        segs.append({"start": float(seg["start"]), "end": float(seg["end"]), "words": segment_words(seg, lower=lower)})
    doc = Doc(cfg["font"])
    RENDERERS[key](doc, segs, cfg)
    return doc.render()


def preset_check(segments: list[dict[str, Any]], style: dict[str, Any]) -> list[str]:
    """Safe-zone and minimum-size problems of a preset on these segments (empty list = PASS)."""
    key = style.get("preset") or DEFAULT_PRESET
    cfg = {**PRESETS[key], **brand_of(style), "bottom": BOTTOM}
    cfg["size"] = int(round(cfg["size"] * size_scale_of(style)))
    doc = Doc(cfg["font"])
    segs = [{"start": float(x["start"]), "end": float(x["end"]),
             "words": segment_words(x, lower=style.get("lowercase", True))} for x in segments]
    RENDERERS[key](doc, segs, cfg)
    return safe_zone_problems(doc.boxes) + brand_problems(style)
