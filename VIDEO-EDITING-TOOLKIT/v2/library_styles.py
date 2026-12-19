"""REEL AI STUDIO V2 — the styles of the subtitle style library (08-VIDEO-STUDIO/SUBTITLE-STYLE-LIBRARY_UA.md).

«Кейс» (case), «Друк і рукопис» (type_script), «Стос» (stack), «Мітка й пояснення» (label_explain),
«Афіша» (poster: a block in the upper third, small words pushed to the edges, the key word big and narrow,
the handwritten word laid over its lower edge; fonts Oswald and Marck Script from the AI LAB font library).

One layout feeds both the ASS render and the style picker page, so the preview and the reel match:
- every approved subtitle is split into groups of 1–5 words (at most 3 for bold and handwritten lines) (by the approved emphasis: normal, gold, script);
- each group is a line that appears instantly on its first word and stays; lines pile up into a block of up to
  4 lines, left aligned above the Reels caption zone; the whole block disappears at once at the end of the
  subtitle (or when a fifth line would start a new block);
- only the timed motions the library names are animated (a plate sliding in, letters typed, a word wiped in,
  a line rising from under a mask). No karaoke, no text that is not in the approved file.

Roles come only from the approved marks: gold = key words, script = the single handwritten / plate word.
Colours: text white, the accent colour from the look. Fonts: Inter (Light, SemiBold, Display Black),
Great Vibes, all installed by v2/setup_fonts.sh.
"""
from __future__ import annotations

from typing import Any, Callable

W, H = 1080, 1920
SIDE = 140
USABLE = W - 2 * SIDE - 40          # keep clear of the right button column
BOTTOM = 1420                       # block bottom (px): above the caption/buttons zone (79 % of the height)
MAX_LINES = 4

STYLES = {
    "case": "Кейс: суть жирним ВЕЛИКИМ кольором наголосу, решта тонко, емоційне слово на плашці, що виїжджає зліва",
    "type_script": "Друк і рукопис: тонкий текст друкується по літерах, ключове слово рукописним кольором наголосу",
    "stack": "Стос: щільний блок рядків — ключові ВЕЛИКИМИ, сполучні жирними малими, м'які тонко, без кольору",
    "label_explain": "Мітка й пояснення: мітка ВЕЛИКИМИ піднімається з-під маски, пояснення тонко, питання в плашці",
    "poster": "Афіша: блок угорі, дрібні слова до країв, ключове слово ВЕЛИКИМ вузьким шрифтом кольору наголосу, рукописне слово лягає на нього",
}

FONT = {"bold": "Inter Display Black", "semi": "Inter SemiBold", "thin": "Inter Light",
        "script": "Great Vibes", "plate": "Inter SemiBold"}
SIZE = {"bold": 88, "semi": 62, "thin": 46, "script": 104, "plate": 50}
LINE_H = {"bold": 0.98, "semi": 1.08, "thin": 1.3, "script": 1.05, "plate": 1.0}
CHAR_W = {"bold": 0.74, "semi": 0.58, "thin": 0.5, "script": 0.42, "plate": 0.56}   # width per character / size
PLATE_PAD = 16
# per-style overrides (only «Афіша» has its own fonts and sizes)
STYLE_FONT = {"poster": {"bold": "Oswald", "script": "Marck Script"}}
STYLE_SIZE = {"poster": {"bold": 210, "thin": 44, "script": 100}}
STYLE_CHAR_W = {"poster": {"bold": 0.36, "script": 0.4}}
STYLE_WEIGHT = {"poster": {"bold": 700, "thin": 300, "script": 400}}   # the page draws the same weights
POSTER_TOP = 400                    # «Афіша»: block top (px), below the Reels header and a point number
SCRIPT_OVERLAP = 0.6                # the handwritten word starts this far down the big word above it

# approved mark -> line role, per style
ROLES = {
    "case": {"plain": "thin", "strong": "bold", "serif": "plate"},
    "type_script": {"plain": "thin", "strong": "thin", "serif": "script"},
    "stack": {"plain": "semi", "strong": "bold", "serif": "thin"},
    "label_explain": {"plain": "thin", "strong": "bold", "serif": "plate"},
    "poster": {"plain": "thin", "strong": "bold", "serif": "script"},
}
MAX_WORDS = {"bold": 3, "semi": 4, "thin": 5, "script": 3, "plate": 4}


def required_fonts() -> list[str]:
    return sorted(set(FONT.values()) | {f for fonts in STYLE_FONT.values() for f in fonts.values()})


def font(style: str, role: str) -> str:
    return STYLE_FONT.get(style, {}).get(role, FONT[role])


def _size(style: str, role: str) -> float:
    return STYLE_SIZE.get(style, {}).get(role, SIZE[role])


def _char_w(style: str, role: str) -> float:
    return STYLE_CHAR_W.get(style, {}).get(role, CHAR_W[role])


def _kind(tok: dict[str, Any]) -> str:
    return "strong" if tok["style"] == "gold" else "serif" if tok["style"] in {"script", "gold_script"} else "plain"


def _groups(tokens: list[dict[str, Any]], style: str) -> list[tuple[str, list[dict[str, Any]]]]:
    """Consecutive words with the same role, split into lines of at most MAX_WORDS[role] words."""
    out: list[tuple[str, list[dict[str, Any]]]] = []
    for tok in tokens:
        role = ROLES[style][_kind(tok)]
        if out and out[-1][0] == role and len(out[-1][1]) < MAX_WORDS[role]:
            out[-1][1].append(tok)
        else:
            out.append((role, [tok]))
    return out


def _line_colour(style: str, role: str, kind: str) -> str:
    if style == "stack":
        return "text"
    if style == "poster":
        return "accent" if role == "bold" else "text"
    if role == "plate":
        return "bar_text"
    if style in {"case"} and kind == "strong":
        return "accent"
    if style == "type_script" and kind in {"strong", "serif"}:
        return "accent"
    return "text"


def layout(style: str, segments: list[dict[str, Any]], to_out: Callable[[float], float], scale: float = 1.0,
           auto_caps: bool = True) -> list[dict[str, Any]]:
    """Blocks on the output timeline: [{start, end, lines: [{t, role, colour, words, x, y, size, fit, w, h, anim}]}].

    `segments` are look.word_timings(...) results (source times). Positions are px on 1080x1920."""
    if style not in STYLES:
        raise ValueError(f"unknown library style: {style}")
    blocks = []
    for seg in segments:
        s_out, e_out = to_out(seg["start"]), to_out(seg["end"])
        if e_out <= s_out:
            continue
        for i, t in enumerate(seg["tokens"]):
            t["key"] = (seg["n"], i)
        lines = []
        for role, toks in _groups(seg["tokens"], style):
            kind = _kind(toks[0])
            caps = role == "bold" and auto_caps
            text = " ".join(t["text"] for t in toks)
            text = text.upper() if caps else text
            size = _size(style, role) * scale
            est = len(text) * _char_w(style, role) * size + (2 * PLATE_PAD if role == "plate" else 0)
            fit = min(1.0, USABLE / est) if est else 1.0
            t0 = max(s_out, min(e_out, to_out(toks[0]["start"])))
            lines.append({"t": round(t0, 3), "role": role, "kind": kind, "colour": _line_colour(style, role, kind),
                          "caps": caps, "text": text, "keys": [list(t["key"]) for t in toks],
                          "size": round(size * fit, 1), "w": round(min(est, USABLE), 1),
                          "h": round(size * fit * LINE_H[role] + (2 * PLATE_PAD if role == "plate" else 0), 1)})
        # blocks of at most MAX_LINES lines; a new block starts when the next line appears
        chunks = [lines[i:i + MAX_LINES] for i in range(0, len(lines), MAX_LINES)]
        for ci, chunk in enumerate(chunks):
            start = chunk[0]["t"] if ci else s_out
            end = chunks[ci + 1][0]["t"] if ci + 1 < len(chunks) else e_out
            if end <= start:
                continue
            if style == "poster":
                for ln in chunk:
                    ln["t"] = max(start, ln["t"])
                chunk = _place_poster(chunk, scale)
            else:
                total = sum(ln["h"] for ln in chunk)
                y = BOTTOM - total
                for ln in chunk:
                    ln["x"], ln["y"] = SIDE, round(y, 1)
                    ln["t"] = max(start, ln["t"])
                    y += ln["h"]
            for li, ln in enumerate(chunk):
                ln["anim"] = _anim(style, ln, li, len(chunk))
            blocks.append({"start": round(start, 3), "end": round(end, 3), "lines": chunk})
    return blocks


def _place_poster(chunk: list[dict[str, Any]], scale: float) -> list[dict[str, Any]]:
    """«Афіша»: fixed positions in the upper third. Thin lines of 2+ words are split to the left and right edge,
    the big word is centred, a handwritten line right after it lies over its lower part, right aligned."""
    out: list[dict[str, Any]] = []
    y = float(POSTER_TOP)
    prev = None
    right = W - SIDE
    for ln in chunk:
        ln = dict(ln, abs=True, family=font("poster", ln["role"]), weight=STYLE_WEIGHT["poster"][ln["role"]])
        if ln["role"] == "thin":
            words = ln["text"].split(" ")
            if len(words) >= 2:
                cut = (len(words) + 1) // 2
                per = ln["w"] / max(1, len(ln["text"]))
                left_t, right_t = " ".join(words[:cut]), " ".join(words[cut:])
                keys = ln["keys"]
                k_cut = min(len(keys), cut)
                left = dict(ln, text=left_t, keys=keys[:k_cut], w=round(per * len(left_t), 1), x=SIDE, y=round(y, 1))
                rw = round(per * len(right_t), 1)
                rt = dict(ln, text=right_t, keys=keys[k_cut:], w=rw, x=round(right - rw, 1), y=round(y, 1))
                out += [left, rt]
            else:
                out.append(dict(ln, x=round((W - ln["w"]) / 2, 1), y=round(y, 1)))
            y += ln["h"]
        elif ln["role"] == "script" and prev is not None and prev["role"] == "bold":
            top = prev["y"] + prev["h"] * SCRIPT_OVERLAP
            out.append(dict(ln, x=round(max(SIDE, right - ln["w"]), 1), y=round(top, 1)))
            y = max(y, top + ln["h"] * 0.8)
        else:
            out.append(dict(ln, x=round((W - ln["w"]) / 2, 1), y=round(y, 1)))
            y += ln["h"]
        prev = out[-1]
    return out


def _anim(style: str, ln: dict[str, Any], index: int, count: int) -> dict[str, Any]:
    """The timed motion of one line (ms), as named in the library. Everything else appears in one frame."""
    role = ln["role"]
    if style == "case" and role == "plate":
        return {"type": "slide_left", "ms": 270}
    if style == "type_script":
        if role == "script":
            return {"type": "wipe", "ms": 380}
        return {"type": "type", "ms_per_char": 50}
    if style == "stack":
        if index == 0 and count > 1:
            return {"type": "slide_fade", "ms": 570, "fade": 370}
        if role == "thin":
            return {"type": "rise", "ms": 300}
        return {"type": "none"}
    if style == "poster":
        if role == "bold":
            return {"type": "rise", "ms": 220}
        if role == "script":
            return {"type": "wipe", "ms": 380}
        return {"type": "none"}
    if style == "label_explain":
        if role == "bold":
            return {"type": "rise", "ms": 200}
        if role == "plate":
            return {"type": "unfold_rtl", "ms": 367}
        return {"type": "shift_up", "ms": 185, "px": 22}
    return {"type": "none"}


def _ms(t: float) -> int:
    return int(round(t * 1000))


def to_ass(style: str, blocks: list[dict[str, Any]], ass_time: Callable[[float], str], esc: Callable[[str], str],
           accent_ass: str, bar_text_ass: str, word_tag: Callable[[list[int], str], str] | None = None) -> str:
    """ASS for the blocks. Sizes and positions are final (do not run look.scale_ass on it)."""
    white = "&H00FFFFFF"
    head = ["[Script Info]", "ScriptType: v4.00+", f"PlayResX: {W}", f"PlayResY: {H}", "WrapStyle: 2",
            "ScaledBorderAndShadow: yes", "", "[V4+ Styles]",
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
            "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
            f"Style: L,{FONT['thin']},46,{white},{white},&H8C000000,&H96000000,0,0,1,1.2,2,7,0,0,0,1",
            f"Style: P,{FONT['plate']},50,{bar_text_ass},{bar_text_ass},{accent_ass},{accent_ass},0,0,3,{PLATE_PAD},0,7,0,0,0,1",
            "", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]
    out = list(head)
    for block in blocks:
        end = block["end"]
        for ln in block["lines"]:
            if ln["t"] >= end:
                continue
            role, a = ln["role"], ln["anim"]
            colour = {"text": white, "accent": accent_ass, "bar_text": bar_text_ass}[ln["colour"]]
            x, y = ln["x"] + (PLATE_PAD if role == "plate" else 0), ln["y"] + (PLATE_PAD if role == "plate" else 0)
            base = f"\\fn{font(style, role)}\\fs{ln['size']:g}\\c{colour}"
            if ln.get("abs") and ln.get("weight", 400) >= 600:
                base += "\\b1"
            if role == "script":
                base += "\\bord0\\shad0"
            motion = f"\\pos({x:g},{y:g})"
            body = esc(ln["text"])
            t = a["type"]
            if t == "slide_left":
                motion = f"\\move({x - 160:g},{y:g},{x:g},{y:g},0,{a['ms']})\\clip({SIDE - PLATE_PAD - 2},0,{W},{H})"
            elif t == "slide_fade":
                motion = f"\\move({x - 90:g},{y:g},{x:g},{y:g},0,{a['ms']})\\fad({a['fade']},0)"
            elif t == "rise":
                y0, y1 = int(ln["y"] - 4), int(ln["y"] + ln["h"] + 6)
                motion = f"\\move({x:g},{y + ln['h']:g},{x:g},{y:g},0,{a['ms']})\\clip(0,{y0},{W},{y1})"
            elif t == "shift_up":
                motion = f"\\move({x:g},{y + a['px']:g},{x:g},{y:g},0,{a['ms']})\\fad({a['ms']},0)"
            elif t == "wipe":
                x1 = int(x + ln["w"] + 60)
                motion = f"\\pos({x:g},{y:g})\\clip({int(x) - 10},0,{int(x) - 10},{H})\\t(0,{a['ms']},\\clip({int(x) - 10},0,{x1},{H}))"
            elif t == "unfold_rtl":
                x0, x1 = int(x - PLATE_PAD - 2), int(x + ln["w"] + PLATE_PAD)
                motion = f"\\pos({x:g},{y:g})\\clip({x1},0,{x1},{H})\\t(0,{a['ms']},\\clip({x0},0,{x1},{H}))"
            elif t == "type":
                step = a["ms_per_char"]
                chars = []
                for i, ch in enumerate(ln["text"]):
                    chars.append(f"{{\\alpha&HFF&\\t({i * step},{i * step + 1},\\alpha&H00&)}}{esc(ch)}" if ch.strip() else esc(ch))
                body = "".join(chars)
            if word_tag:
                extra = word_tag(ln["keys"], role)
                if extra:
                    base += extra
            st = "P" if role == "plate" else "L"
            out.append(f"Dialogue: {1 if role == 'plate' else 0},{ass_time(ln['t'])},{ass_time(end)},{st},,0,0,0,,{{{base}{motion}}}{body}")
    return "\n".join(out) + "\n"


def preview(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The same blocks for the style picker page (no word keys)."""
    return [{"start": b["start"], "end": b["end"], "lines": [
        {k: ln[k] for k in ("t", "role", "colour", "text", "x", "y", "size", "w", "h", "anim", "abs", "family", "weight")
         if k in ln} for ln in b["lines"]]}
        for b in blocks]
