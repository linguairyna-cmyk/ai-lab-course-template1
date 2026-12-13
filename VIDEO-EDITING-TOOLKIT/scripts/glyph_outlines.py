#!/usr/bin/env python3
"""Letter outlines for 3D text (M8 «Скляний текст»): a library font at one weight -> three.js typeface JSON.

Only the letters of the given text are written, so the JSON is small and goes inside the render props.
Variable fonts are first fixed at the asked weight (fontTools instancer). Own code; fontTools is MIT.
"""
from __future__ import annotations

import io
import json
from functools import lru_cache
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]


def _font_library():
    import importlib.util
    spec = importlib.util.spec_from_file_location("font_library", ROOT / "fonts" / "font_library.py")
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


@lru_cache(maxsize=8)
def _font_bytes(family: str, weight: int) -> bytes:
    from fontTools.ttLib import TTFont
    lib = _font_library()
    key = next((k for k, e in lib.fonts().items() if e["family"] == family), None)
    if key is None:
        raise ValueError(f"font «{family}» is not in the AI LAB font library")
    path = lib.font_file(key)
    if not path.is_file():
        raise ValueError(f"font file {path.name} is not installed: run fonts/font_library.py install {key}")
    font = TTFont(str(path))
    if "fvar" in font:
        from fontTools.varLib import instancer
        axes = {a.axisTag: a for a in font["fvar"].axes}
        if "wght" in axes:
            w = min(max(weight, axes["wght"].minValue), axes["wght"].maxValue)
            font = instancer.instantiateVariableFont(font, {"wght": w,
                                                            **{t: None for t in axes if t != "wght"}})
    out = io.BytesIO()
    font.save(out)
    return out.getvalue()


def _outline(glyph_set, name: str) -> str:
    from fontTools.pens.basePen import BasePen

    class Pen(BasePen):
        def __init__(self) -> None:
            super().__init__(glyph_set)
            self.cmds: list[str] = []

        def _moveTo(self, p):
            self.cmds.append(f"m {p[0]:.0f} {p[1]:.0f}")

        def _lineTo(self, p):
            self.cmds.append(f"l {p[0]:.0f} {p[1]:.0f}")

        def _qCurveToOne(self, c, p):       # three.js typeface order: end point first, then control point
            self.cmds.append(f"q {p[0]:.0f} {p[1]:.0f} {c[0]:.0f} {c[1]:.0f}")

        def _curveToOne(self, c1, c2, p):
            self.cmds.append(f"b {p[0]:.0f} {p[1]:.0f} {c1[0]:.0f} {c1[1]:.0f} {c2[0]:.0f} {c2[1]:.0f}")

        def _closePath(self):
            pass

    pen = Pen()
    glyph_set[name].draw(pen)
    return " ".join(pen.cmds)


def typeface(family: str, weight: int, text: str) -> dict[str, Any]:
    """three.js FontLoader JSON with just the letters of `text`."""
    from fontTools.ttLib import TTFont
    font = TTFont(io.BytesIO(_font_bytes(family, weight)))
    cmap, glyph_set, hmtx = font.getBestCmap(), font.getGlyphSet(), font["hmtx"]
    glyphs: dict[str, Any] = {}
    missing = []
    for ch in sorted(set(text)):
        name = cmap.get(ord(ch))
        if name is None:
            if not ch.isspace():
                missing.append(ch)
            continue
        glyphs[ch] = {"ha": hmtx[name][0], "o": _outline(glyph_set, name)}
    if missing:
        raise ValueError(f"font «{family}» has no letters {' '.join(missing)}")
    head, post = font["head"], font["post"]
    return {"familyName": family, "resolution": head.unitsPerEm, "glyphs": glyphs,
            "boundingBox": {"xMin": head.xMin, "yMin": head.yMin, "xMax": head.xMax, "yMax": head.yMax},
            "underlineThickness": post.underlineThickness, "underlinePosition": post.underlinePosition}


if __name__ == "__main__":
    import sys
    print(json.dumps(typeface(sys.argv[1], int(sys.argv[2]), sys.argv[3]), ensure_ascii=False)[:400])
