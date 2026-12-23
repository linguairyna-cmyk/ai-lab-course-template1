"""REEL AI STUDIO V2 — transitions at cuts, on the final timeline, without changing its length.

  dip       «Спокійна зміна»    a short dip to dark across the cut
  dissolve  «Перетікання»       the old shot melts into the new one
  whip      «Ривок убік»        a fast sideways swipe with motion blur
  iris      «Діафрагма з точки» the new shot opens in a growing circle from the centre
  zoom      «Зум-перехід»       a punch-in with blur through the cut
  strip     «Проїзд стрічкою»   the shot shrinks into a film frame, the strip rolls up to the new shot, it grows back
  slide     «Зсув угору»        the new shot pushes the old one up and out, one eased move, no blur
  wipe      «Шторка»            a soft slanted edge sweeps across and uncovers the new shot
  pixel     «Розсипання»        the old shot breaks into growing squares and falls away to the new one
  flash     «Спалах»            a short flash to white across the cut
  j-cut     «Голос раніше»      the next phrase is heard while the old shot is still on screen
  l-cut     «Голос довше»       the next shot is on screen while the old phrase is still heard

j-cut and l-cut move only the PICTURE change (by "duration", 0.3 s by default) and never the voice: the audio, the
subtitles and the length stay exactly as with a plain cut, and outside that short window picture and voice are in
sync. Inside it the picture is another piece of the source, so `lip_problems` refuses a window where the shown
person is saying other words, unless the plan says "lips_ok": true (no speaking face in that shot).

Optional "duration" (seconds, the whole transition) overrides the default length, e.g. the length measured in a
reference by `ref-edit`: {"type": "dissolve", "at": 4.2, "duration": 0.5}.

Edit plan: "transitions": [{"type": "dissolve", "at": 4.2}] — `at` is a cut on the final timeline (a point
where two kept pieces of the source meet); it snaps to the nearest cut within SNAP seconds. Subtitles keep their
timing: nothing is added or removed. The overlays read the source again around the cut (the frames just after
the old piece and just before/after the new one), so the main stream is never buffered.
"""
from __future__ import annotations

from typing import Any

W, H = 1080, 1920
TRANSITIONS = ("dip", "dissolve", "whip", "iris", "zoom", "strip", "slide", "wipe", "pixel", "flash",
               "j-cut", "l-cut")
NAMES = {"dip": "Спокійна зміна", "dissolve": "Перетікання", "whip": "Ривок убік", "iris": "Діафрагма з точки",
         "zoom": "Зум-перехід", "strip": "Проїзд стрічкою", "slide": "Зсув угору", "wipe": "Шторка",
         "pixel": "Розсипання", "flash": "Спалах", "j-cut": "Голос раніше (J-cut)", "l-cut": "Голос довше (L-cut)"}
SNAP = 0.35
AFTER_CUT = ("dissolve", "iris", "wipe", "pixel")     # overlay the old shot continued past the cut
BOTH_SIDES = ("whip", "strip", "slide")               # rebuild the cut from the old and the new shot side by side
SPLIT = ("j-cut", "l-cut")                            # the picture changes later / earlier than the voice
SPLIT_RANGE = (0.12, 0.8)      # allowed "duration" of j-cut / l-cut: how far the picture change moves, seconds
HALF = {"dip": 0.18, "dissolve": 0.35, "whip": 0.14, "iris": 0.4, "zoom": 0.22, "strip": 0.32,
        "slide": 0.2, "wipe": 0.35, "pixel": 0.4, "flash": 0.1,
        "j-cut": 0.3, "l-cut": 0.3}  # window around the cut (j-cut / l-cut: the whole shift, on one side)
DURATION_RANGE = (0.12, 1.2)   # allowed "duration" (whole transition, seconds)


def cut_points(timeline: list[dict[str, float]]) -> list[dict[str, float]]:
    """Cuts on the final timeline: {at, a_end (source end of the old piece), b_start (source start of the new one)}."""
    points, offset = [], 0.0
    prev_end = None
    for seg in timeline:
        if prev_end is not None and abs(prev_end - seg["start"]) > 1e-6:
            points.append({"at": round(offset, 3), "a_end": prev_end, "b_start": seg["start"]})
        offset += seg["end"] - seg["start"]
        prev_end = seg["end"]
    return points


def validate(transitions: list[dict[str, Any]], timeline: list[dict[str, float]], source_duration: float,
             output_duration: float, error: type) -> list[dict[str, Any]]:
    cuts = cut_points(timeline)
    checked: list[dict[str, Any]] = []
    for index, item in enumerate(transitions, start=1):
        kind = item.get("type")
        if kind not in TRANSITIONS:
            raise error(f"Transition {index}: '{kind}' is not available (use {', '.join(TRANSITIONS)})")
        at = float(item.get("at", -1))
        near = min(cuts, key=lambda c: abs(c["at"] - at), default=None)
        if near is None or abs(near["at"] - at) > SNAP:
            raise error(f"Transition {index} at {at:.2f}s: there is no cut within {SNAP} s; transitions go on cuts only")
        half = HALF[kind]
        if item.get("duration") is not None:
            try:
                dur = float(item["duration"])
            except (TypeError, ValueError):
                raise error(f"Transition {index}: duration must be a number of seconds") from None
            low, high = SPLIT_RANGE if kind in SPLIT else DURATION_RANGE
            if not low <= dur <= high:
                raise error(f"Transition {index}: duration must be {low}-{high} s")
            half = dur if kind in SPLIT else round(dur / 2, 3)
        if near["at"] - half < 0 or near["at"] + half > output_duration:
            raise error(f"Transition {index}: too close to the start or end of the video")
        if kind in AFTER_CUT and near["a_end"] + half > source_duration:
            raise error(f"Transition {index}: {NAMES[kind]} needs a little footage after the old shot; use another transition")
        if kind in BOTH_SIDES and (near["b_start"] - half < 0 or near["a_end"] + half > source_duration):
            raise error(f"Transition {index}: {NAMES[kind]} needs a little footage on both sides of the cut")
        if kind in SPLIT:
            old, new = _neighbours(timeline, near)
            if kind == "j-cut" and near["a_end"] + half > source_duration:
                raise error(f"Transition {index}: {NAMES[kind]} needs a little footage after the old shot")
            if kind == "l-cut" and near["b_start"] - half < 0:
                raise error(f"Transition {index}: {NAMES[kind]} needs a little footage before the new shot")
            side = new if kind == "j-cut" else old
            if side["end"] - side["start"] < half + 0.2:
                raise error(f"Transition {index}: the piece next to this cut is too short for {NAMES[kind]}; use a shorter duration")
        if near["a_end"] - half < 0:
            raise error(f"Transition {index}: not enough footage around the cut")
        if any(abs(c["at"] - near["at"]) < 1.0 for c in checked):
            raise error(f"Transition {index}: two transitions closer than 1 s")
        checked.append({"type": kind, "at": near["at"], "a_end": near["a_end"], "b_start": near["b_start"], "half": half,
                        **({"lips_ok": item.get("lips_ok") is True} if kind in SPLIT else {})})
    return checked


def _neighbours(timeline: list[dict[str, float]], cut: dict[str, float]) -> tuple[dict[str, float], dict[str, float]]:
    """The timeline pieces just before and just after a cut."""
    i = split_index(timeline, cut)
    return timeline[i - 1], timeline[i]


def split_index(timeline: list[dict[str, float]], cut: dict[str, float]) -> int:
    """Index of the first timeline piece after this cut."""
    offset = 0.0
    for i, seg in enumerate(timeline):
        if i and abs(offset - cut["at"]) < 0.002 and abs(seg["start"] - cut["b_start"]) < 1e-6:
            return i
        offset += seg["end"] - seg["start"]
    raise ValueError(f"no cut at {cut['at']}")


def split_shown(tr: dict[str, Any]) -> tuple[float, float]:
    """Source range whose picture is shown over the other phrase."""
    return (tr["a_end"], tr["a_end"] + tr["half"]) if tr["type"] == "j-cut" else (tr["b_start"] - tr["half"], tr["b_start"])


def lip_problems(checked: list[dict[str, Any]], words: list[dict[str, Any]], sound: Any = None) -> list[str]:
    """j-cut / l-cut windows where the shown picture is a person saying other words: lips would not match the voice.

    `sound(a, b)` = audible seconds of a source range: recognised word edges often stretch over silence."""
    sound = sound or (lambda a, b: max(0.0, b - a))
    problems = []
    for tr in checked:
        if tr["type"] not in SPLIT or tr["lips_ok"]:
            continue
        a, b = split_shown(tr)
        said = [str(w.get("text", w.get("word", ""))).strip() for w in words
                if sound(max(a, float(w["start"])), min(b, float(w["end"]))) > 0.05]
        if said:
            problems.append(f"{NAMES[tr['type']]} на {tr['at']:.2f} с: у кадрі видно, як вимовляють інші слова («{' '.join(said)}»), "
                            "губи не збігатимуться з голосом")
    return problems


def conflicts(checked: list[dict[str, Any]], scenes: list[dict[str, Any]], inserts: list[dict[str, Any]],
              interrupts: tuple[str, ...], error: type) -> None:
    for tr in checked:
        a, b = window(tr) if tr["type"] in SPLIT else (tr["at"] - tr["half"], tr["at"] + tr["half"])
        for scene in scenes:
            if scene["effect"] in interrupts and a < scene["end"] and scene["start"] < b:
                raise error(f"Transition at {tr['at']:.2f}s overlaps «{scene['effect']}»; move one of them")
        for ins in inserts:
            if ins["mode"] == "full" and a < ins["end"] and ins["start"] < b:
                raise error(f"Transition at {tr['at']:.2f}s overlaps a full-screen insert; move one of them")


def zoom_terms(checked: list[dict[str, Any]]) -> list[str]:
    """Extra terms for the smooth-zoom expression: a punch-in that peaks on the cut."""
    out = []
    for tr in checked:
        if tr["type"] == "zoom":
            u = f"(1-clip(abs(t-{tr['at']:.3f})/{tr['half']:.3f},0,1))"
            out.append(f"0.28*{u}*{u}")
    return out


def main_filters(checked: list[dict[str, Any]]) -> list[str]:
    """Filters on the main stream: dips and flashes (brightness) and blur for the zoom punch."""
    filters = []
    dips = [f"(1-clip(abs(t-{tr['at']:.3f})/{tr['half']:.3f},0,1))" for tr in checked if tr["type"] == "dip"]
    if dips:
        filters.append(f"eq=brightness='-0.85*min(1,{'+'.join(dips)})':eval=frame")
    flashes = [f"(1-clip(abs(t-{tr['at']:.3f})/{tr['half']:.3f},0,1))" for tr in checked if tr["type"] == "flash"]
    if flashes:
        filters.append(f"eq=brightness='0.9*min(1,{'+'.join(flashes)})':eval=frame")
    for tr in checked:
        if tr["type"] == "zoom":
            b = round(min(0.09, tr["half"] * 0.4), 3)
            filters.append(f"gblur=sigma=9:steps=2:enable='between(t,{tr['at'] - b:.3f},{tr['at'] + b:.3f})'")
    return filters


def needs_inputs(tr: dict[str, Any]) -> list[tuple[float, float]]:
    """(source start, length) of each extra read of the source this transition needs."""
    h = tr["half"]
    if tr["type"] in AFTER_CUT:
        return [(tr["a_end"], h + 0.1)]                     # the old shot continued past the cut
    if tr["type"] in BOTH_SIDES:
        return [(tr["a_end"] - h, 2 * h), (tr["b_start"] - h, 2 * h)]  # old and new shot around the cut, side by side
    return []


def overlay_chain(tr: dict[str, Any], inputs: list[int], label: str, fps: int, color_filter: str | None) -> list[str]:
    """Chains that build one RGBA layer [label] placed at the right time on the final timeline."""
    h, at = tr["half"], tr["at"]
    canvas = lambda i: (f"[{i}:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},fps={fps},setsar=1"
                        + (f",{color_filter}" if color_filter else ""))
    parts = []
    if tr["type"] == "dissolve":
        parts.append(f"{canvas(inputs[0])},trim=duration={h:.3f},format=rgba,"
                     f"fade=t=out:st=0:d={h:.3f}:alpha=1,setpts=PTS-STARTPTS+{at:.3f}/TB[{label}]")
        return parts
    if tr["type"] == "iris":
        r = f"(hypot({W / 2},{H / 2})*T/{h:.3f})"
        parts.append(f"{canvas(inputs[0])},trim=duration={h:.3f},format=rgba,"
                     f"geq=r='r(X,Y)':g='g(X,Y)':b='b(X,Y)':a='if(lte(hypot(X-W/2,Y-H/2),{r}),0,255)',"
                     f"setpts=PTS-STARTPTS+{at:.3f}/TB[{label}]")
        return parts
    if tr["type"] == "strip":
        return strip_chain(tr, inputs, label, canvas)
    if tr["type"] == "wipe":   # the old shot stays left of an edge that runs from right to left, slanted, 60 px soft
        edge = f"({W + 400}*(1-T/{h:.3f})-200+(Y-{H / 2})*0.2)"
        parts.append(f"{canvas(inputs[0])},trim=duration={h:.3f},format=rgba,"
                     f"geq=r='r(X,Y)':g='g(X,Y)':b='b(X,Y)':a='255*clip(({edge}-X)/60,0,1)',"
                     f"setpts=PTS-STARTPTS+{at:.3f}/TB[{label}]")
        return parts
    if tr["type"] == "pixel":  # squares grow from 1 to 90 px while the old shot fades out
        size = f"(1+89*pow(T/{h:.3f},1.5))"
        cell = f"floor(X/{size})*{size},floor(Y/{size})*{size}"
        parts.append(f"{canvas(inputs[0])},trim=duration={h:.3f},format=rgba,"
                     f"geq=r='r({cell})':g='g({cell})':b='b({cell})':a='255*clip(1.15-1.15*T/{h:.3f},0,1)',"
                     f"setpts=PTS-STARTPTS+{at:.3f}/TB[{label}]")
        return parts
    if tr["type"] == "slide":  # old over new, the column moves up by one screen
        d = 2 * h
        ease = f"(0.5-0.5*cos(PI*clip(t/{d:.3f},0,1)))"
        parts.append(f"{canvas(inputs[0])},trim=duration={d:.3f},setpts=PTS-STARTPTS[{label}a]")
        parts.append(f"{canvas(inputs[1])},trim=duration={d:.3f},setpts=PTS-STARTPTS[{label}b]")
        parts.append(f"[{label}a][{label}b]vstack=inputs=2,crop={W}:{H}:x=0:y='{H}*{ease}',"
                     f"format=rgba,setpts=PTS-STARTPTS+{at - h:.3f}/TB[{label}]")
        return parts
    # whip: the old and the new shot side by side, panned left in one fast eased move with motion blur
    d = 2 * h
    ease = f"(0.5-0.5*cos(PI*clip(t/{d:.3f},0,1)))"
    parts.append(f"{canvas(inputs[0])},trim=duration={d:.3f},setpts=PTS-STARTPTS[{label}a]")
    parts.append(f"{canvas(inputs[1])},trim=duration={d:.3f},setpts=PTS-STARTPTS[{label}b]")
    parts.append(f"[{label}a][{label}b]hstack=inputs=2,crop={W}:{H}:x='{W}*{ease}':y=0,"
                 f"gblur=sigma=26:sigmaV=0.01:steps=2,format=rgba,setpts=PTS-STARTPTS+{at - h:.3f}/TB[{label}]")
    return parts


FILM = 0.815           # a frame inside the film strip, relative to the full picture
FILM_BG = "0x161616"


def strip_chain(tr: dict[str, Any], inputs: list[int], label: str, canvas: Any) -> list[str]:
    """«Проїзд стрічкою»: both shots as film frames (dark band, sprocket holes) stacked; the strip rolls up while the
    picture zooms out to the strip and back in, so the first and the last frame match the full shots exactly."""
    h, at = tr["half"], tr["at"]
    d = 2 * h
    fw, fh = int(W * FILM) // 2 * 2, int(H * FILM) // 2 * 2
    holes = (f"if(lt(mod(Y,96),46)*(between(X,30,74)+between(X,{W - 74},{W - 30}))*not(between(Y,{(H - fh) // 2},{(H + fh) // 2 - 1})*between(X,{(W - fw) // 2},{(W + fw) // 2 - 1})),"
             "215,{c}(X,Y))")
    film = (f"scale={fw}:{fh},pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:color={FILM_BG},"
            f"geq=lum='{holes.format(c='lum')}':cb='cb(X,Y)':cr='cr(X,Y)'")
    ease = f"(0.5-0.5*cos(PI*clip(t/{d:.3f},0,1)))"
    z = f"(1+{1 / FILM - 1:.4f}*(1-sin(PI*clip(t/{d:.3f},0,1))))"
    return [
        f"{canvas(inputs[0])},trim=duration={d:.3f},setpts=PTS-STARTPTS,format=yuv444p,{film}[{label}a]",
        f"{canvas(inputs[1])},trim=duration={d:.3f},setpts=PTS-STARTPTS,format=yuv444p,{film}[{label}b]",
        f"[{label}a][{label}b]vstack=inputs=2,crop={W}:{H}:x=0:y='{H}*{ease}',"
        f"gblur=sigma=0.01:sigmaV=18:steps=1:enable='between(t,{0.3 * d:.3f},{0.7 * d:.3f})',"
        f"scale=w='trunc({W}*{z}/2)*2':h='trunc({H}*{z}/2)*2':eval=frame,crop={W}:{H},"
        f"format=rgba,setpts=PTS-STARTPTS+{at - h:.3f}/TB[{label}]",
    ]


def split_overlay(tr: dict[str, Any], patch: str, segment: str, label: str, seg_length: float, fps: int) -> list[str]:
    """Lay the other shot over the picture of ONE timeline piece, before the pieces are joined: over the first frames
    of the new piece (j-cut) or the last frames of the old one (l-cut). Counted in frames from that piece's own edge,
    so the picture change is exact and nothing can shift the voice."""
    count = max(1, round(tr["half"] * fps))
    first = 0 if tr["type"] == "j-cut" else max(0, round(seg_length * fps) - count)
    until = f"*lt(t,{(count - 0.5) / fps:.4f})" if tr["type"] == "j-cut" else ""
    return [f"[{patch}]trim=end_frame={count},setpts=PTS-STARTPTS+{first / fps:.6f}/TB[{label}p]",
            f"[{segment}][{label}p]overlay=0:0:eof_action=repeat:enable='gte(t,{max(0.0, (first - 0.5) / fps):.4f}){until}',"
            f"format=yuv420p,setsar=1[{label}]"]


def window(tr: dict[str, Any]) -> tuple[float, float]:
    if tr["type"] in BOTH_SIDES:
        return tr["at"] - tr["half"], tr["at"] + tr["half"]
    if tr["type"] == "l-cut":
        return tr["at"] - tr["half"], tr["at"]
    return tr["at"], tr["at"] + tr["half"]


def preview_cut(timeline: list[dict[str, float]], at: float, side: float = 1.5) -> dict[str, float] | None:
    """The cut nearest to `at` with at least `side` seconds of continuous footage on both sides, or None."""
    runs, offset = [], 0.0
    for seg in timeline:
        length = seg["end"] - seg["start"]
        if runs and abs(runs[-1]["src_end"] - seg["start"]) < 1e-6:
            runs[-1]["out_end"] += length
            runs[-1]["src_end"] = seg["end"]
        else:
            runs.append({"out_start": offset, "out_end": offset + length, "src_start": seg["start"], "src_end": seg["end"]})
        offset += length
    good = [{"at": b["out_start"], "a_end": a["src_end"], "b_start": b["src_start"]}
            for a, b in zip(runs, runs[1:]) if a["out_end"] - a["out_start"] >= side and b["out_end"] - b["out_start"] >= side]
    return min(good, key=lambda c: abs(c["at"] - at)) if good else None


def preview_plan(plan: dict[str, Any], kind: str, cut: dict[str, float], source_duration: float, side: float = 1.5) -> dict[str, Any]:
    """Keep `side` seconds before and after one real cut and put the sample transition on it."""
    keep = [(cut["a_end"] - side, cut["a_end"]), (cut["b_start"], cut["b_start"] + side)]
    cuts, cursor = [], 0.0
    for a, b in keep:
        if a - cursor > 0.02:
            cuts.append({"start": round(cursor, 3), "end": round(a, 3)})
        cursor = b
    if source_duration - cursor > 0.02:
        cuts.append({"start": round(cursor, 3), "end": round(source_duration, 3)})
    look = {k: v for k, v in (plan.get("look") or {}).items() if k != "sfx"}
    return {"version": 1, "fps": int(plan.get("fps", 30)), "cuts": cuts, "zoom_events": [], "titles": [],
            "inserts": [], "look": look, "transitions": [{"type": kind, "at": side}]}
