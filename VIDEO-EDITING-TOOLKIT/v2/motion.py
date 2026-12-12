"""REEL AI STUDIO V2 — subtitle motion: how the «Свій вигляд» (custom) subtitles appear, move and leave.

A motion is either a small set of preset parameters (below, filled by hand) or a measured keyframe curve
(`curve`, from `v2_toolkit.py ref-motion`, see curve_style):

    unit       group | word | letter      what appears at once: the whole subtitle, each word when it is
                                          spoken, or the letters of each word one by one (typewriter)
    enter      cut | fade | pop | slide_up | slide_down | slide_left | slide_right
               (word: cut, fade, pop; letter: cut, fade)
    enter_ms   0..1500                    how long the appearance takes
    ease       linear | out | overshoot   out = fast start, soft stop; overshoot = goes a little past and back
    pop_from   30..95                     start size of «pop», % of the final size
    distance   10..400                    px a slide travels (1080x1920 canvas)
    letter_ms  15..200 | null             gap between letters; null = spread over the spoken word
    after      none | karaoke | pulse     karaoke = the spoken word takes the accent colour;
                                          pulse = accent words grow a little once, when spoken
    exit       cut | fade | pop | slide_up | slide_down | slide_left | slide_right
    exit_ms    0..1000
    note       free text: where the motion came from (e.g. "ref-01, 2.4–3.4 s"); not drawn

Everything is drawn by libass (ASS override tags), the same way as the rest of the V2 subtitles. Slides are
drawn as one event per frame so the easing is exact. Words, order and timing of the approved subtitles never
change: the motion is display only and is never part of the subtitle approval.

What it does NOT do: 3D turns, paths other than straight lines, handwriting, motion that follows the speaker,
letters that move one by one along a path. Per-word «pop» and «pulse» change the word's width while they run,
so the words after it shift for a moment (least visible with left alignment).
"""
from __future__ import annotations

import math
from typing import Any, Callable

UNITS = ("group", "word", "letter")
MOVES = ("cut", "fade", "pop", "slide_up", "slide_down", "slide_left", "slide_right")
ENTER_BY_UNIT = {"group": MOVES, "word": ("cut", "fade", "pop"), "letter": ("cut", "fade")}
EASES = ("linear", "out", "overshoot")
AFTERS = ("none", "karaoke", "pulse")
DEFAULT = {"unit": "group", "enter": "fade", "enter_ms": 90, "ease": "out", "pop_from": 70, "distance": 60,
           "letter_ms": None, "after": "none", "exit": "fade", "exit_ms": 60, "note": ""}
NAMES = {"cut": "миттєво", "fade": "проявлення", "pop": "вистрибує зі збільшенням", "slide_up": "виїжджає вгору",
         "slide_down": "виїжджає вниз", "slide_left": "виїжджає вліво", "slide_right": "виїжджає вправо",
         "group": "уся фраза разом", "word": "по словах, коли їх сказано", "letter": "по літерах",
         "linear": "рівно", "out": "з уповільненням", "overshoot": "з легким перельотом",
         "none": "без руху", "karaoke": "сказане слово кольором наголосу", "pulse": "наголос коротко збільшується"}


def motion_style(raw: dict[str, Any] | None) -> dict[str, Any] | None:
    """Validated motion (unknown keys ignored); None when there is no motion (the old custom look)."""
    if not raw:
        return None
    if not isinstance(raw, dict):
        raise ValueError("custom.motion must be an object")
    m = {**DEFAULT, **raw}
    if m["unit"] not in UNITS:
        raise ValueError(f"motion.unit must be one of {', '.join(UNITS)}")
    if m["enter"] not in ENTER_BY_UNIT[m["unit"]]:
        raise ValueError(f"motion.enter for unit {m['unit']} must be one of {', '.join(ENTER_BY_UNIT[m['unit']])}")
    if m["exit"] not in MOVES:
        raise ValueError(f"motion.exit must be one of {', '.join(MOVES)}")
    if m["ease"] not in EASES:
        raise ValueError(f"motion.ease must be one of {', '.join(EASES)}")
    if m["after"] not in AFTERS:
        raise ValueError(f"motion.after must be one of {', '.join(AFTERS)}")
    ranges = {"enter_ms": (0, 1500), "exit_ms": (0, 1000), "pop_from": (30, 95), "distance": (10, 400)}
    for key, (lo, hi) in ranges.items():
        if not lo <= float(m[key]) <= hi:
            raise ValueError(f"motion.{key} must be between {lo} and {hi}")
    if m["letter_ms"] is not None and not 15 <= float(m["letter_ms"]) <= 200:
        raise ValueError("motion.letter_ms must be between 15 and 200 (or null)")
    out = {"unit": m["unit"], "enter": m["enter"], "enter_ms": int(m["enter_ms"]), "ease": m["ease"],
           "pop_from": int(m["pop_from"]), "distance": int(m["distance"]),
           "letter_ms": None if m["letter_ms"] is None else int(m["letter_ms"]), "after": m["after"],
           "exit": m["exit"], "exit_ms": int(m["exit_ms"]), "note": str(m["note"])[:200]}
    cv = curve_style(m.get("curve"))
    if cv:
        out["curve"] = cv
    return out


def describe(m: dict[str, Any]) -> str:
    """One Ukrainian line for the chat and the Graphic Plan."""
    if m.get("curve"):
        cv = m["curve"]
        unit = "по словах" if cv["unit"] == "word" else "уся фраза разом"
        when = "коли слово сказано" if cv["timing"] == "speech" else "з інтервалами референсу"
        return (f"Рух скопійовано з референсу: {unit}" + (f", {when}" if cv["unit"] == "word" else "")
                + f"; поява {round(length(cv['word_enter'] or cv['enter']))} мс, зникнення {round(length(cv['exit']))} мс")
    enter = f"{NAMES[m['enter']]} за {m['enter_ms']} мс" if m["enter"] != "cut" else NAMES["cut"]
    exit_ = f"{NAMES[m['exit']]} за {m['exit_ms']} мс" if m["exit"] != "cut" else "миттєво"
    return (f"Поява: {NAMES[m['unit']]}, {enter}, {NAMES[m['ease']]}; після появи: {NAMES[m['after']]}; "
            f"зникнення: {exit_}")


# ---------------------------------------------------------------- easing and small helpers

def ease(kind: str, p: float) -> float:
    p = min(1.0, max(0.0, p))
    if kind == "out":
        return 1 - (1 - p) ** 3
    if kind == "overshoot":
        c1 = 1.70158
        return 1 + (c1 + 1) * (p - 1) ** 3 + c1 * (p - 1) ** 2
    return p


def accel(kind: str) -> str:
    """libass \\t acceleration: below 1 starts fast and slows down."""
    return "0.5," if kind in ("out", "overshoot") else ""


def alpha_tag(opacity: float) -> str:
    return f"\\alpha&H{round((1 - min(1.0, max(0.0, opacity))) * 255):02X}&"


def _slide_vector(move: str, distance: int) -> tuple[int, int]:
    """Offset of the hidden side of a slide: where the text comes from (enter) or goes to (exit, negated)."""
    return {"slide_up": (0, distance), "slide_down": (0, -distance), "slide_left": (distance, 0),
            "slide_right": (-distance, 0)}.get(move, (0, 0))


def pop_in(m: dict[str, Any], t0: int, ms: int) -> str:
    """Scale tags of a pop that starts at t0 ms (relative to the event) and lasts ms."""
    f = m["pop_from"]
    if ms <= 0:
        return ""
    if m["ease"] == "overshoot":
        mid = t0 + round(ms * 0.65)
        return (f"\\fscx{f}\\fscy{f}\\t({t0},{mid},0.5,\\fscx108\\fscy108)"
                f"\\t({mid},{t0 + ms},\\fscx100\\fscy100)")
    return f"\\fscx{f}\\fscy{f}\\t({t0},{t0 + ms},{accel(m['ease'])}\\fscx100\\fscy100)"


# ---------------------------------------------------------------- ASS events

def anchor(position: str, align: str, margin_v: int, side: int, width: int, height: int) -> tuple[int, int]:
    """The point libass places the subtitle at for this position/alignment (for \\pos during slides)."""
    x = side if align == "left" else width // 2
    y = {"low": height - margin_v, "middle": height // 2, "high": margin_v}[position]
    return x, y


def segment_events(m: dict[str, Any], s_out: float, e_out: float, word_starts: list[float],
                   body: Callable[[int], str], pos: tuple[int, int], fps: int,
                   ass_time: Callable[[float], str], style: str = "C") -> list[str]:
    """All Dialogue lines of one subtitle.

    word_starts: output time of every word (seconds); body(w) returns the text with inline per-word tags whose
    times are relative to an event that starts w ms after the subtitle start."""
    dur_ms = max(1, round((e_out - s_out) * 1000))
    enter_ms = m["enter_ms"] if m["enter"] != "cut" and m["unit"] == "group" else 0
    exit_ms = m["exit_ms"] if m["exit"] != "cut" else 0
    if enter_ms + exit_ms > dur_ms * 0.8:          # very short subtitle: shorten both, keep the proportion
        k = dur_ms * 0.8 / max(1, enter_ms + exit_ms)
        enter_ms, exit_ms = round(enter_ms * k), round(exit_ms * k)
    frame = 1.0 / max(1, fps)
    lines: list[str] = []
    x, y = pos

    def dialogue(a: float, b: float, tags: str, w: int) -> None:
        if b - a < 0.0005:
            return
        lines.append(f"Dialogue: 0,{ass_time(a)},{ass_time(b)},{style},,0,0,0,,{{{tags}}}{body(w)}")

    slide_in = m["enter"].startswith("slide") and enter_ms > 0
    slide_out = m["exit"].startswith("slide") and exit_ms > 0
    main_a = s_out + (enter_ms / 1000 if slide_in else 0)
    main_b = e_out - (exit_ms / 1000 if slide_out else 0)

    if slide_in:
        dx, dy = _slide_vector(m["enter"], m["distance"])
        steps = frame_steps(s_out, main_a, fps)
        for a, b, ft in steps:
            q = (ft - s_out) / max(1e-6, main_a - s_out)
            p = ease(m["ease"], q)
            dialogue(a, b, f"\\pos({round(x + dx * (1 - p))},{round(y + dy * (1 - p))})" + alpha_tag(min(1.0, 0.15 + q)),
                     round((a - s_out) * 1000))
        if steps:
            main_a = steps[-1][1]
    # the steady part: fade / pop handled with libass transforms relative to its own start
    main_ms = max(1, round((main_b - main_a) * 1000))
    tags = []
    if slide_in or slide_out:
        tags.append(f"\\pos({x},{y})")
    fade_in = enter_ms if m["enter"] == "fade" and not slide_in else 0
    fade_out = exit_ms if m["exit"] == "fade" else 0
    if fade_in or fade_out:
        tags.append(f"\\fad({fade_in},{fade_out})")
    if m["enter"] == "pop" and m["unit"] == "group":
        tags.append(pop_in(m, 0, enter_ms))
    if m["exit"] == "pop" and exit_ms:
        f = m["pop_from"]
        tags.append(f"\\t({main_ms - exit_ms},{main_ms},\\fscx{f}\\fscy{f}\\alpha&HFF&)")
    dialogue(main_a, main_b, "".join(tags), round((main_a - s_out) * 1000))
    if slide_out:
        dx, dy = _slide_vector(m["exit"], m["distance"])
        for a, b, ft in frame_steps(main_b, e_out, fps):
            q = min(1.0, (ft - main_b + 1 / fps) / max(1e-6, e_out - main_b))
            p = ease(m["ease"] if m["ease"] != "overshoot" else "out", q)
            dialogue(a, b, f"\\pos({round(x - dx * p)},{round(y - dy * p)})" + alpha_tag(1 - q * 0.9),
                     round((a - s_out) * 1000))
    return lines


def token_tags(m: dict[str, Any], rel_start: int, rel_end: int, w: int, is_accent: bool,
               accent: str, own_colour: str) -> str:
    """Inline tags of one word: its appearance (word unit), karaoke colour and pulse.
    rel_start/rel_end: when the word is spoken / the next word starts, ms from the subtitle start;
    w: start of this event, ms from the subtitle start."""
    a, b = rel_start - w, rel_end - w
    tags = []
    if m["unit"] == "word":
        if a > 0:
            if m["enter"] == "cut":
                tags.append(f"\\alpha&HFF&\\t({a},{a + 1},\\alpha&H00&)")
            elif m["enter"] == "fade":
                tags.append(f"\\alpha&HFF&\\t({a},{a + max(1, m['enter_ms'])},{accel(m['ease'])}\\alpha&H00&)")
            else:   # pop
                tags.append(f"\\alpha&HFF&\\t({a},{a + 1},\\alpha&H00&)" + pop_in(m, a, max(1, m["enter_ms"])))
        else:
            tags.append("\\alpha&H00&")
    if m["after"] == "karaoke":
        if a > 0:
            tags.append(f"\\t({a},{a + 1},\\c{accent})")
        elif b > 0:
            tags.append(f"\\c{accent}")
        if b > 0:
            tags.append(f"\\t({max(b, 1)},{max(b, 1) + 1},\\c{own_colour})")
    elif m["after"] == "pulse" and is_accent and a >= 0:
        tags.append(f"\\t({a},{a + 120},\\fscx118\\fscy118)\\t({a + 120},{a + 280},\\fscx100\\fscy100)")
    return "".join(tags)


def letters(m: dict[str, Any], text: str, rel_start: int, rel_end: int, w: int,
            esc: Callable[[str], str]) -> str:
    """The word drawn letter by letter: each letter hidden until its moment (typewriter)."""
    chars = list(text)
    if not chars:
        return ""
    span = max(1, rel_end - rel_start)
    step = m["letter_ms"] if m["letter_ms"] else min(90, max(20, round(span * 0.8 / len(chars))))
    out = []
    for i, ch in enumerate(chars):
        t = rel_start + i * step - w
        if t <= 0:
            out.append("{\\alpha&H00&}" + esc(ch))
        elif m["enter"] == "fade":
            out.append(f"{{\\alpha&HFF&\\t({t},{t + max(1, m['enter_ms'])},\\alpha&H00&)}}" + esc(ch))
        else:
            out.append(f"{{\\alpha&HFF&\\t({t},{t + 1},\\alpha&H00&)}}" + esc(ch))
    return "".join(out)


# ---------------------------------------------------------------- measured curves (copy of a reference)
#
# motion.curve = {"enter": [keyframe…], "exit": [keyframe…], "word_enter": [keyframe…] | None,
#                 "unit": "group" | "word", "timing": "speech" | "fixed", "stagger_ms": [..] | None,
#                 "text_height": px of the text on the 1080x1920 canvas}
# keyframe = {"t": ms, "o": opacity, "dx"/"dy": offset in text heights, "s": scale, "r": rotation in degrees
#             (clockwise on screen, as measured), "soft": share of half-transparent text pixels}

KEYS = (("o", 1.0), ("dx", 0.0), ("dy", 0.0), ("s", 1.0), ("r", 0.0), ("soft", 0.0))


def curve_style(raw: dict[str, Any] | None) -> dict[str, Any] | None:
    if not raw:
        return None

    def frames_of(seq: Any, name: str) -> list[dict[str, float]]:
        if seq is None:
            return []
        if not isinstance(seq, list) or len(seq) > 400:
            raise ValueError(f"motion.curve.{name} must be a list of up to 400 keyframes")
        out, last = [], -1.0
        for k in seq:
            t = float(k["t"])
            if t < last or t > 5000:
                raise ValueError(f"motion.curve.{name}: times must grow and stay under 5000 ms")
            last = t
            item = {"t": t}
            for key, default in KEYS:
                item[key] = float(k.get(key, default))
            if not (0 <= item["o"] <= 1 and 0.05 <= item["s"] <= 6 and abs(item["dx"]) <= 20 and abs(item["dy"]) <= 20
                    and abs(item["r"]) <= 360):
                raise ValueError(f"motion.curve.{name}: keyframe out of range at {t} ms")
            out.append(item)
        return out
    unit = raw.get("unit", "group")
    if unit not in ("group", "word"):
        raise ValueError("motion.curve.unit must be group or word")
    timing = raw.get("timing", "speech")
    if timing not in ("speech", "fixed"):
        raise ValueError("motion.curve.timing must be speech or fixed")
    th = float(raw.get("text_height", 0) or 0)
    if th and not 8 <= th <= 600:
        raise ValueError("motion.curve.text_height must be between 8 and 600 px")
    stagger = raw.get("stagger_ms")
    if stagger is not None:
        stagger = [max(0.0, float(x)) for x in stagger][:200]
    return {"unit": unit, "timing": timing, "enter": frames_of(raw.get("enter"), "enter"),
            "exit": frames_of(raw.get("exit"), "exit"), "word_enter": frames_of(raw.get("word_enter"), "word_enter"),
            "stagger_ms": stagger, "text_height": th}


def at(curve: list[dict[str, float]], t: float) -> dict[str, float]:
    """Keyframe values at t ms (linear between keyframes, held after the last)."""
    if not curve:
        return {k: d for k, d in KEYS}
    if t <= curve[0]["t"]:
        return {k: curve[0][k] for k, _ in KEYS}
    for a, b in zip(curve, curve[1:]):
        if a["t"] <= t <= b["t"]:
            p = (t - a["t"]) / (b["t"] - a["t"]) if b["t"] > a["t"] else 1
            return {k: a[k] + (b[k] - a[k]) * p for k, _ in KEYS}
    return {k: curve[-1][k] for k, _ in KEYS}


def length(curve: list[dict[str, float]]) -> float:
    return curve[-1]["t"] if curve else 0.0


def frame_steps(a: float, b: float, fps: int) -> list[tuple[float, float, float]]:
    """One (start, end, frame_time) per video frame shown in [a, b): boundaries halfway between frames, so the
    centisecond times of ASS never move a step onto the neighbouring frame."""
    if b <= a:
        return []
    import math as _m
    n0, n1 = _m.ceil(a * fps - 1e-6), _m.ceil(b * fps - 1e-6)
    out = []
    for n in range(n0, n1):
        lo = a if n == n0 else (n - 0.5) / fps
        hi = b if n == n1 - 1 else (n + 0.5) / fps
        out.append((lo, hi, n / fps))
    return out


def frame_tags(k: dict[str, float], x: float, y: float, th: float, soft0: float = 0.0,
               centre: tuple[float, float] = (0.0, 0.0)) -> str:
    """Tags of one frame: the element is turned and scaled around its own centre (offset `centre` from \\pos)."""
    s, r = k["s"], k["r"]
    th_rad = math.radians(-r)          # ASS \\frz turns counter-clockwise; the measured r is clockwise
    cx, cy = centre
    rx = s * (cx * math.cos(th_rad) + cy * math.sin(th_rad))
    ry = s * (-cx * math.sin(th_rad) + cy * math.cos(th_rad))
    px, py = x + cx - rx + k["dx"] * th, y + cy - ry + k["dy"] * th
    blur = max(0.0, (k["soft"] - soft0) - 0.1) * 12 if k["o"] >= 0.5 else 0.0   # soft edges of faint frames are noise
    tags = f"\\pos({px:.1f},{py:.1f})\\fscx{s * 100:.1f}\\fscy{s * 100:.1f}" + alpha_tag(k["o"])
    if abs(r) > 0.05:
        tags += f"\\frz{-r:.2f}"
    if blur > 0.3:
        tags += f"\\blur{blur:.1f}"
    return tags


def curve_events(cv: dict[str, Any], s_out: float, e_out: float, word_times: list[float],
                 body: Callable[[dict[int, str], int], str], pos: tuple[float, float],
                 word_centres: list[tuple[float, float]], th: float, fps: int,
                 ass_time: Callable[[float], str], style: str = "C") -> list[str]:
    """All Dialogue lines of one subtitle drawn with a measured curve.

    body(extra, w): the subtitle text; extra maps a word index to tags added last to that word (e.g. hide it),
    w is the event start in ms from the subtitle start (for the inline karaoke times)."""
    frame = 1.0 / max(1, fps)
    x, y = pos
    lines: list[str] = []
    soft0 = (cv["enter"][-1]["soft"] if cv["enter"] else 0.0)

    def dialogue(a: float, b: float, tags: str, text: str) -> None:
        if b - a >= 0.0005:
            lines.append(f"Dialogue: 0,{ass_time(a)},{ass_time(b)},{style},,0,0,0,,{{\\q2{tags}}}{text}")

    exit_len = min(length(cv["exit"]) / 1000, max(0.0, (e_out - s_out) * 0.5))
    main_b = e_out - exit_len
    if exit_len > 0:   # the leave starts on a frame boundary
        main_b = (math.floor(main_b * fps + 0.5) - 0.5) / fps
        main_b = min(e_out, max(s_out, main_b))
    n_words = len(word_times)
    hidden = {i: "\\alpha&HFF&" for i in range(n_words)}
    if cv["unit"] == "group":
        enter_len = min(length(cv["enter"]) / 1000, max(0.0, main_b - s_out))
        steps = frame_steps(s_out, s_out + enter_len, fps)
        for a, b, ft in steps:
            dialogue(a, b, frame_tags(at(cv["enter"], (ft - s_out) * 1000), x, y, th, soft0), body({}, round((a - s_out) * 1000)))
        main_a = steps[-1][1] if steps else s_out
        dialogue(main_a, main_b, f"\\pos({x:.1f},{y:.1f})", body({}, round((main_a - s_out) * 1000)))
    else:
        wc = cv["word_enter"] or cv["enter"]
        wlen = length(wc) / 1000
        starts = []
        for i, t in enumerate(word_times):
            if cv["timing"] == "fixed" and cv["stagger_ms"]:
                st = cv["stagger_ms"][min(i, len(cv["stagger_ms"]) - 1)]
                if i >= len(cv["stagger_ms"]) and len(cv["stagger_ms"]) > 1:
                    st += (i - len(cv["stagger_ms"]) + 1) * (cv["stagger_ms"][-1] - cv["stagger_ms"][-2])
                t = s_out + st / 1000
            starts.append(min(max(s_out, t), main_b))
        # the steady text: each word shows once its own animation is over
        extra = {}
        for i, t in enumerate(starts):
            done = round((t + wlen - s_out) * 1000)
            extra[i] = f"\\alpha&HFF&\\t({done},{done + 1},\\alpha&H00&)" if done > 0 else ""
        dialogue(s_out, main_b, f"\\pos({x:.1f},{y:.1f})", body(extra, 0))
        for i, t in enumerate(starts):
            end = min(main_b, t + wlen)
            only = {j: tag for j, tag in hidden.items() if j != i}
            for a, b, ft in frame_steps(t, end, fps):
                dialogue(a, b, frame_tags(at(wc, (ft - t) * 1000), x, y, th, soft0, word_centres[i]),
                         body(only, round((a - s_out) * 1000)))
    for a, b, ft in frame_steps(main_b, e_out, fps):
        # keyframe 0 of the exit is the last still frame: the first frame after main_b shows keyframe time 1 frame
        t_exit = (ft - main_b) * 1000 + 500 / fps if exit_len > 0 else 0
        dialogue(a, b, frame_tags(at(cv["exit"], t_exit), x, y, th, soft0), body({}, round((a - s_out) * 1000)))
    return lines
