"""REEL AI STUDIO V2 — reel cover from the review page.

The page's «Обкладинка» block stores its settings in `state/cover`. `page_to_spec` turns them into the
V1 Cover Studio spec (`job/cover.json`), so the PNG, the profile-grid and Reels checks and the cover approval
all stay the V1 ones (`video_toolkit.py cover` / `cover-approve`). Nothing here renders text itself.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fonts"))
import font_library  # noqa: E402

W, H = 1080, 1920
HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
INTER = "/usr/share/fonts/opentype/inter/Inter-{}.otf"
LOCAL = Path("~/.local/share/fonts").expanduser()
# the same families as the page preview and the «Свій вигляд» subtitles (installed by v2/setup_fonts.sh)
FONT_FILES = {
    ("sans", 300): INTER.format("Light"), ("sans", 600): INTER.format("SemiBold"), ("sans", 900): INTER.format("Black"),
    ("serif", 300): str(LOCAL / "PT_Serif-Web-Regular.ttf"), ("serif", 600): str(LOCAL / "PT_Serif-Web-Bold.ttf"),
    ("serif", 900): str(LOCAL / "PT_Serif-Web-Bold.ttf"),
    ("script", 300): str(LOCAL / "GreatVibes-Regular.ttf"), ("script", 600): str(LOCAL / "GreatVibes-Regular.ttf"),
    ("script", 900): str(LOCAL / "GreatVibes-Regular.ttf"),
}
TEXT_IDS = ("title", "sub")
MAX_TEXT = 160


class CoverPageError(ValueError):
    pass


def _num(raw: Any, lo: float, hi: float, default: float) -> float:
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return default
    return min(hi, max(lo, value))


def _hex(raw: Any, default: str) -> str:
    return raw.upper() if isinstance(raw, str) and HEX.match(raw) else default


def output_to_source(t: float, timeline: list[dict[str, float]]) -> float:
    """A time on the final (post-cut) timeline -> the same moment in the source video."""
    acc = 0.0
    for seg in timeline:
        length = seg["end"] - seg["start"]
        if t < acc + length or seg is timeline[-1]:
            return seg["start"] + min(max(0.0, t - acc), length)
        acc += length
    raise CoverPageError("empty timeline")


def page_texts(raw: Any) -> list[dict[str, Any]]:
    texts = []
    for block in raw if isinstance(raw, list) else []:
        if not isinstance(block, dict) or block.get("id") not in TEXT_IDS:
            continue
        text = str(block.get("text", "")).replace("\r", "").strip()
        if not text:
            continue
        if len(text) > MAX_TEXT:
            raise CoverPageError(f"cover text '{block['id']}' is longer than {MAX_TEXT} characters")
        library = font_library.fonts()
        font = block.get("font") if block.get("font") in ("sans", "serif", "script", *library) else "sans"
        weight = int(_num(block.get("weight"), 300, 900, 900))
        weight = min((300, 600, 900), key=lambda w: abs(w - weight))
        align = block.get("align") if block.get("align") in ("left", "center") else "center"
        max_width = int(_num(block.get("max_width"), 200, 1000, 900))
        x = int(_num(block.get("x"), 0, W, W / 2 if align == "center" else 90))
        font_path = str(font_library.font_file(font)) if font in library else FONT_FILES[(font, weight)]
        out = {"id": block["id"], "text": text, "font": font_path,
               "size": int(_num(block.get("size"), 32, 240, 110)), "color": _hex(block.get("color"), "#FFFFFF"),
               "x": x, "y": int(_num(block.get("y"), 0, H - 40, 700)), "align": align, "max_width": max_width,
               "outline": int(_num(block.get("outline"), 0, 16, 0))}
        if font in library:
            out["weight"] = font_library.nearest_weight(library[font], weight)
        if block.get("upper"):
            out["uppercase"] = True
        box = block.get("box")
        if isinstance(box, dict) and box.get("on"):
            out["box"] = {"color": _hex(box.get("color"), "#000000"), "opacity": round(_num(box.get("opacity"), 0.2, 1, 0.9), 2),
                          "padding": 24, "radius": 16}
        texts.append(out)
    if not texts:
        raise CoverPageError("the cover has no text: add a heading on the page")
    return texts


def page_to_spec(page: dict[str, Any], source: Path, timeline: list[dict[str, float]],
                 photo: Path | None = None) -> dict[str, Any]:
    """state/cover from the page -> V1 cover spec. `photo` is the downloaded page asset for bg = photo."""
    if not isinstance(page, dict):
        raise CoverPageError("state/cover must be an object")
    bg = page.get("bg")
    if bg == "frame":
        out_t = _num(page.get("at"), 0, 1e6, 0)
        background: dict[str, Any] = {"type": "video_frame", "video": str(source),
                                      "at": round(output_to_source(out_t, timeline), 3)}
    elif bg == "photo":
        if photo is None or not Path(photo).is_file():
            raise CoverPageError("bg is photo but the photo file was not downloaded")
        background = {"type": "image", "path": str(photo)}
    elif bg == "color":
        background = {"type": "color", "color": _hex(page.get("color"), "#111111")}
    else:
        raise CoverPageError("bg must be frame, photo or color")
    spec: dict[str, Any] = {"version": 1, "background": background, "grid_crop": "3:4",
                            "darken": round(_num(page.get("darken"), 0, 0.8, 0), 2), "texts": page_texts(page.get("texts"))}
    if page.get("gradient") in ("top", "bottom"):
        spec["gradient"] = page["gradient"]
    if bg == "photo":
        spec["focus"] = {"x": round(_num(page.get("focus_x"), 0, 1, 0.5), 3), "y": round(_num(page.get("focus_y"), 0, 1, 0.4), 3)}
        spec["zoom"] = round(_num(page.get("zoom"), 1, 3, 1), 2)
    return spec


def reel_cover(page: dict[str, Any], image: Path) -> dict[str, Any] | None:
    """The plan's `cover` entry when the person ticked «на початок ролика» (V1 render check does the rest)."""
    if not isinstance(page, dict) or not page.get("in_reel"):
        return None
    return {"image": str(image), "duration": round(_num(page.get("duration"), 0.1, 3.0, 0.5), 2)}
