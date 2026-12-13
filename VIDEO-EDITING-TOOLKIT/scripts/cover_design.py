#!/usr/bin/env python3
"""Automatic Reels cover → an editable Design canvas in the person's own design system.

`auto_cover.py suggest` picks the frame and the title; this module turns one of those covers into the files of a
Design canvas (Claude's Design artifact): `project/canvas.json` + `project/Main.dc.html`, one 1080×1920 artboard
with the frame full-bleed, a darkening gradient, the title, an optional second line in the script font and one key
word marked in the accent colour. The person changes anything there (text, colours, position, another picture);
Claude publishes the folder as a Design canvas and installs the person's design system into it, so the canvas
Theme menu shows their colours.

Look: only from the design system that is passed in — a Design System artifact's `project/tokens.json`, or an
approved Carousel Kit `design-tokens.json`. Nothing passed: a neutral, clearly temporary look. Never another
person's fonts or colours.

The canvas shows the 4:5 profile-grid window as a guide (y 285–1635): the title stays inside it.

  python3 cover_design.py --report D/auto-cover.json --number 1 --out CANVAS_DIR [--tokens T.json]
                          [--frame-url /_blob/<id>] [--title "Заголовок"]
Without --frame-url the artboard gets a picture slot: drop the frame (D/frames/… or the cover PNG) on it.
"""
from __future__ import annotations

import argparse
import html
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

W, H = 1080, 1920
GRID_TOP, GRID_BOTTOM = 285, 1635
NEUTRAL = {"title_font": "Montserrat", "script_font": None, "accent": "#FFD23F", "title_color": "#FFFFFF",
           "source": "neutral"}
HEX = re.compile(r"^#[0-9A-Fa-f]{6}$")


# ---------- the person's design system ----------

def _family(value: str | None) -> str | None:
    if not value:
        return None
    first = value.split(",")[0].strip().strip('"').strip("'")
    return first or None


def brand_from_tokens(tokens: dict[str, Any] | None) -> dict[str, Any]:
    """Title font, script font, accent colour from either tokens format. Unknown or empty → neutral."""
    brand = dict(NEUTRAL)
    if not isinstance(tokens, dict):
        return brand
    if isinstance(tokens.get("color"), dict):                       # Design System artifact project/tokens.json
        named = {}
        for tok in tokens["color"].get("tokens") or []:
            value = tok.get("value")
            value = value.get("light") if isinstance(value, dict) else value
            if isinstance(value, str) and HEX.match(value[:7]):
                named[str(tok.get("name", "")).lower()] = (value[:7], str(tok.get("usage", "")).lower())
        accent = next((v for n, (v, u) in named.items() if "one accent" in u or n in ("accent", "orange")), None) \
            or next((v for n, (v, u) in named.items() if "accent" in n or "accent" in u), None)
        families = (tokens.get("type") or {}).get("families") or {}
        brand.update({k: v for k, v in {
            "accent": accent,
            "title_font": _family(families.get("display") or families.get("heading") or families.get("sans")),
            "script_font": _family(families.get("script")),
        }.items() if v})
        brand["source"] = "design-system:" + str(tokens.get("name") or "")
        return brand
    if tokens.get("status") == "approved":                          # Carousel Kit design-tokens.json
        colors, fonts = tokens.get("colors") or {}, tokens.get("fonts") or {}
        heading = (fonts.get("heading") or {}) if isinstance(fonts.get("heading"), dict) else {}
        script = (fonts.get("script") or {}) if isinstance(fonts.get("script"), dict) else {}
        if isinstance(colors.get("accent"), str) and HEX.match(colors["accent"]):
            brand["accent"] = colors["accent"]
        brand["title_font"] = heading.get("family") or brand["title_font"]
        brand["script_font"] = script.get("family") or None
        brand["source"] = "design-tokens"
    return brand


# ---------- the artboard ----------

def key_word(title: str) -> str:
    """The word that gets the hand-drawn accent ellipse: the longest one (ties: the last)."""
    words = [w.strip(",.!?…:;«»\"") for w in title.split()]
    words = [w for w in words if len(w) >= 4]
    return max(reversed(words), key=len) if words else ""


def _fonts_link(brand: dict[str, Any]) -> str:
    fams = [f"family={brand['title_font'].replace(' ', '+')}:wght@700;800"]
    if brand.get("script_font"):
        fams.append(f"family={brand['script_font'].replace(' ', '+')}")
    return f'<link rel="stylesheet" href="https://fonts.googleapis.com/css2?{"&amp;".join(fams)}&amp;display=swap">'


def artboard(title: str, second_line: str, brand: dict[str, Any], band: tuple[int, int], frame_url: str | None,
             focus_y: float = 0.5) -> str:
    accent = brand["accent"]
    word = key_word(title)
    esc = html.escape(title.upper())
    if word:
        esc = esc.replace(html.escape(word.upper()),
                          f'<span style="display: inline-block; padding: 0 18px; border: 6px solid {accent}; '
                          f'border-radius: 50%; transform: rotate(-2deg)">{html.escape(word.upper())}</span>', 1)
    picture = (f'<img src="{html.escape(frame_url)}" alt="Кадр з ролика" style="position: absolute; inset: 0; '
               f'width: 100%; height: 100%; object-fit: cover; object-position: 50% {round(focus_y * 100)}%">'
               if frame_url else
               '<div data-picture-slot style="position: absolute; inset: 0; background: #3a3a3a; color: #ffffff; '
               'display: flex; align-items: center; justify-content: center; font-size: 40px">Кадр з ролика</div>')
    script = ""
    if second_line and brand.get("script_font"):
        script = (f'<p style="margin: 8px 0 0; font-family: \'{brand["script_font"]}\', cursive; font-size: 96px; '
                  f'line-height: 1.1; color: {brand["title_color"]}">{html.escape(second_line)}</p>')
    elif second_line:
        script = (f'<p style="margin: 16px 0 0; font-weight: 700; font-size: 52px; line-height: 1.2; '
                  f'color: {brand["title_color"]}">{html.escape(second_line)}</p>')
    shade_from = "bottom" if (band[0] + band[1]) / 2 > H * 0.4 else "top"
    gradient = ("linear-gradient(180deg, rgba(0,0,0,0) 30%, rgba(0,0,0,0.35) 55%, rgba(0,0,0,0.6) 100%)"
                if shade_from == "bottom" else
                "linear-gradient(0deg, rgba(0,0,0,0) 40%, rgba(0,0,0,0.35) 65%, rgba(0,0,0,0.6) 100%)")
    return f"""<!doctype html>
<html lang="uk">
<head>
<meta charset="utf-8">
<title>Обкладинка Reels</title>
<script src="./support.js"></script>
</head>
<body>
<x-dc>
<helmet>
{_fonts_link(brand)}
<style>
body{{margin:0}}
</style>
</helmet>
<div style="position: relative; width: {W}px; height: {H}px; overflow: hidden; font-family: '{brand['title_font']}', system-ui, sans-serif; background: #000000">
{picture}
<div aria-hidden="true" style="position: absolute; inset: 0; background: {gradient}"></div>
<div style="position: absolute; left: 70px; right: 70px; top: {band[0]}px; height: {band[1] - band[0]}px; display: flex; flex-direction: column; justify-content: center; align-items: center; text-align: center">
<h1 style="margin: 0; font-weight: 800; font-size: 92px; line-height: 1.12; text-transform: uppercase; color: {brand['title_color']}; text-shadow: 0 4px 18px rgba(0,0,0,0.45)">{esc}</h1>
{script}
</div>
</div>
</x-dc>
<script type="text/x-dc" data-dc-script data-props='{{"$preview":{{"width":{W},"height":{H}}}}}'>
class Component extends DCLogic {{
renderVals() {{
return {{}};
}}
}}
</script>
</body>
</html>
"""


def canvas_index(title: str) -> dict[str, Any]:
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"v": 3, "createdOnFiles": {"v": 1, "at": now}, "title": title, "launch": {"view": "canvas"},
            "pages": [],
            "boards": {"Main.dc.html": {"x": 0, "y": 0, "w": W, "h": H, "title": "Обкладинка Reels 1080×1920",
                                        "guides": [{"kind": "rows", "count": 1, "gutter": 0, "margin": GRID_TOP,
                                                    "color": "rgba(0, 200, 255, 0.12)"}]}},
            "order": ["Main.dc.html"],
            "notes": {"grid": {"x": W + 80, "y": 0, "w": 520, "size": "m", "fill": "blue",
                               "text": "Блакитна смуга — те, що видно в сітці профілю (4:5). Заголовок тримай у ній. "
                                       "Знизу й праворуч у Reels — підпис і кнопки."}},
            "designSystems": []}


def ds_folder(name: str) -> str:
    folder = re.sub(r"[^a-z0-9_]+", "-", name.lower()).strip("-_")
    return (folder or "ds")[:64]


def write_canvas(report: dict[str, Any], number: int, out: Path, tokens: dict[str, Any] | None = None,
                 frame_url: str | None = None, title: str | None = None,
                 ds_title: str | None = None, ds_address: str | None = None) -> dict[str, Any]:
    cover = next((c for c in report["covers"] if c["number"] == number), None)
    if cover is None:
        raise SystemExit(f"no cover number {number} in the report")
    brand = brand_from_tokens(tokens)
    import auto_cover  # local: keeps this module importable without OpenCV
    band = auto_cover.title_band(cover["frame"].get("face"))
    text = (title or report["title"]).strip()
    second = report.get("second_line", "") if not title else ""
    (out / "project").mkdir(parents=True, exist_ok=True)
    (out / "project" / "Main.dc.html").write_text(artboard(text, second, brand, band, frame_url), encoding="utf-8")
    index = canvas_index(f"Обкладинка «{text}»")
    if ds_title and ds_address:   # install record; Claude copies the system's project/tokens.json to project/ds/<folder>/
        index["designSystems"].append({"title": ds_title, "namespace": ds_folder(ds_title), "artifact": ds_address,
                                       "version": None, "copiedAt": index["createdOnFiles"]["at"]})
    (out / "project" / "canvas.json").write_text(json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"canvas": str(out), "brand": brand, "band": band, "title": text, "second_line": second,
            "key_word": key_word(text),
            "ds_tokens_path": f"project/ds/{ds_folder(ds_title)}/tokens.json" if ds_title and ds_address else None}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--report", required=True)
    ap.add_argument("--number", type=int, default=1)
    ap.add_argument("--out", required=True)
    ap.add_argument("--tokens")
    ap.add_argument("--frame-url")
    ap.add_argument("--title")
    ap.add_argument("--ds-title", help="the person's Design System artifact title (for the canvas Theme menu)")
    ap.add_argument("--ds-address", help="that artifact's address as listed (claude.ai/artifact/<id>)")
    a = ap.parse_args(argv)
    report = json.loads(Path(a.report).read_text(encoding="utf-8"))
    tokens = json.loads(Path(a.tokens).read_text(encoding="utf-8")) if a.tokens else None
    print(json.dumps(write_canvas(report, a.number, Path(a.out), tokens, a.frame_url, a.title,
                                  a.ds_title, a.ds_address), ensure_ascii=False,
                     indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
