"""REEL AI STUDIO V2 — cuts and rhythm of a reference reel, and the same rhythm on the person's video.

`ref-rhythm` finds every cut of a reference (one frame to the next changes at once), sorts it:

    shot     a new picture (another angle, a B-roll shot, a screen)
    zoom     the same picture, closer or farther (a punch-in), with the zoom ratio
    jump     the same picture and framing (a jump cut: a pause or a take removed)

and, with the reference's word-timed transcript, ties it to the speech:

    pause         in a gap of 0.25 s or more between words
    phrase_end    after the end of a phrase or sentence
    between_words between two words of one phrase, no pause
    inside_word   while a word is spoken
    no_speech     nobody speaks near the cut

Then it sums the rhythm up: shot lengths at the hook (first 3 s), in the body and at the end (last 3 s),
cuts per 10 s, the share of each kind and tie, how long before the next word a cut lands, and the zoom
steps. Smooth changes over several frames (a dissolve, a whip, a camera move) are listed apart as
`soft`, for the transitions step: they are not counted as cuts.

`rhythm-plan` repeats that rhythm on the person's own video, which is one shot: a visual change lands where
the reference would cut (by section and by tie to the speech) and is drawn as a zoom step (1.00–1.25, the
range of the renderer), in the source seconds of the edit plan. It is a draft: the person approves it.
A reference «shot» change cannot become a new picture here; the plan marks it as a place for an insert.

Only numpy and FFmpeg. Frames are read small (72x128 by default): enough for cuts and zoom ratios.
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any

import numpy as np

W, H = 72, 128
SECTION = 3.0          # s: the hook and the end
END_RE = re.compile(r"[.!?…]$")


class RefError(Exception):
    pass


def probe(video: Path) -> dict[str, Any]:
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=width,height,r_frame_rate:format=duration", "-of", "json", str(video)],
                         capture_output=True, text=True)
    if out.returncode:
        raise RefError(f"cannot read the video: {out.stderr.strip()[:200]}")
    d = json.loads(out.stdout)
    st = d["streams"][0]
    num, den = (int(x) for x in st["r_frame_rate"].split("/"))
    return {"width": int(st["width"]), "height": int(st["height"]), "fps": num / den if den else 30.0,
            "duration": float(d["format"]["duration"])}


def read_frames(video: Path, start: float = 0.0, duration: float | None = None) -> tuple[np.ndarray, np.ndarray, float]:
    """(rgb frames N x H x W x 3, their times in s, fps): every decoded frame, scaled to W x H."""
    info = probe(video)
    cmd = ["ffmpeg", "-v", "error", "-ss", f"{start:.3f}"]
    if duration:
        cmd += ["-t", f"{duration:.3f}"]
    cmd += ["-i", str(video), "-an", "-vf", f"scale={W}:{H}:flags=area,showinfo", "-fps_mode", "passthrough",
            "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    out = subprocess.run(cmd, capture_output=True)
    if out.returncode:
        raise RefError(f"cannot read frames: {out.stderr.decode(errors='replace')[-300:]}")
    data = np.frombuffer(out.stdout, np.uint8)
    n = len(data) // (W * H * 3)
    if n < 3:
        raise RefError("the video is too short: fewer than 3 frames")
    pts = [float(m) for m in re.findall(rb"pts_time:\s*([-\d.]+)", out.stderr)]
    times = np.array(pts[:n], float) + start if len(pts) >= n else start + np.arange(n) / info["fps"]
    return data[: n * W * H * 3].reshape(n, H, W, 3), times, info["fps"]


def _gray(f: np.ndarray) -> np.ndarray:
    return f.astype(np.float32) @ np.array([0.299, 0.587, 0.114], np.float32)


def _hist(f: np.ndarray) -> np.ndarray:
    q = (f // 64).astype(np.int32)
    idx = q[..., 0] * 16 + q[..., 1] * 4 + q[..., 2]
    h = np.bincount(idx.ravel(), minlength=64).astype(np.float32)
    return h / h.sum()


def zoom_between(a: np.ndarray, b: np.ndarray, max_zoom: float = 1.6) -> tuple[float, float]:
    """Zoom ratio from gray frame a to gray frame b (>1: b is closer), and the match error left (0..1).

    Tries b as a scaled crop of a (punch-in) and a as a scaled crop of b (pull-out), with small shifts."""
    def err(x: np.ndarray, y: np.ndarray) -> float:
        return float(np.abs(x - y).mean()) / 255

    def crop_scaled(src: np.ndarray, s: float, dx: int, dy: int) -> np.ndarray | None:
        h, w = src.shape
        ch, cw = h / s, w / s
        y0, x0 = (h - ch) / 2 + dy, (w - cw) / 2 + dx
        if x0 < 0 or y0 < 0 or x0 + cw > w + 1e-6 or y0 + ch > h + 1e-6:
            return None
        ys = np.clip((y0 + (np.arange(h) + 0.5) * ch / h - 0.5).round().astype(int), 0, h - 1)
        xs = np.clip((x0 + (np.arange(w) + 0.5) * cw / w - 0.5).round().astype(int), 0, w - 1)
        return src[np.ix_(ys, xs)]
    m = 6   # ignore the outer pixels (bars, captions at the edge)
    best = (1.0, err(a[m:-m, m:-m], b[m:-m, m:-m]))
    for s in np.arange(1.04, max_zoom + 1e-6, 0.02):
        lim = int((1 - 1 / s) * W / 2)
        for dx in range(-lim, lim + 1, 2):
            for dy in range(-lim, lim + 1, 3):
                for src, dst, ratio in ((a, b, s), (b, a, 1 / s)):
                    c = crop_scaled(src, s, dx, dy)
                    if c is None:
                        continue
                    e = err(c[m:-m, m:-m], dst[m:-m, m:-m])
                    if e < best[1] - 1e-4:
                        best = (ratio, e)
    return round(float(best[0]), 3), round(best[1], 4)


def detect_cuts(frames: np.ndarray, times: np.ndarray) -> dict[str, Any]:
    """Hard cuts (with kind and zoom ratio) and soft changes of a frame sequence."""
    g = np.stack([_gray(f) for f in frames])
    d = np.abs(np.diff(g, axis=0)).mean(axis=(1, 2)) / 255          # d[i]: frame i -> i+1
    hists = np.stack([_hist(f) for f in frames])
    hd = np.abs(np.diff(hists, axis=0)).sum(1) / 2
    n = len(d)
    cuts, soft = [], []
    is_cut = np.zeros(n, bool)
    for i in range(n):
        around = np.concatenate([d[max(0, i - 3):i], d[i + 1:i + 4]])
        local = float(np.max(around)) if len(around) else 0.0
        # a cut changes one frame pair far more than its neighbours; a jump cut of a still speaker is small
        # in absolute terms (only the head moves), so the test is mostly relative
        if d[i] > 0.008 and d[i] > 3 * local + 0.004:
            is_cut[i] = True
    for i in np.nonzero(is_cut)[0]:
        a, b = g[i], g[i + 1]
        ratio, left = zoom_between(a, b)
        base = float(d[i])
        if abs(ratio - 1) >= 0.04 and left < 0.45 * base:
            kind = "zoom"
        elif hd[i] < 0.12 and base < 0.06:
            kind = "jump"
        else:
            kind, ratio = "shot", 1.0
        t = float(times[i + 1])         # the first frame of the new shot
        cuts.append({"t": round(t, 3), "frame": int(i + 1), "kind": kind, "zoom": ratio if kind == "zoom" else 1.0,
                     "strength": round(base, 3)})
    # soft: several frames in a row change more than usual, and the picture ends up different
    base = float(np.median(d)) + 1e-3
    i = 0
    while i < n:
        if not is_cut[i] and d[i] > max(0.012, 3 * base):
            j = i
            while j + 1 < n and not is_cut[j + 1] and d[j + 1] > max(0.012, 3 * base):
                j += 1
            if j - i + 1 >= 3:
                change = float(np.abs(g[j + 1] - g[i]).mean()) / 255
                if change > 0.06:
                    soft.append({"start": round(float(times[i]), 3), "end": round(float(times[j + 1]), 3),
                                 "frames": int(j - i + 1), "change": round(change, 3)})
            i = j + 1
        else:
            i += 1
    return {"cuts": cuts, "soft": soft, "diff": d}


def words_of(transcript: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Flat word list {start, end, text, phrase_end}; phrase_end = last word of a segment or ends with . ! ? …"""
    out: list[dict[str, Any]] = []
    if not transcript:
        return out
    for seg in transcript.get("segments", []):
        ws = [w for w in seg.get("words", []) if w.get("end", 0) > w.get("start", 0)]
        for k, w in enumerate(ws):
            text = str(w.get("text", w.get("word", ""))).strip()
            out.append({"start": float(w["start"]), "end": float(w["end"]), "text": text,
                        "phrase_end": k == len(ws) - 1 or bool(END_RE.search(text))})
    out.sort(key=lambda w: w["start"])
    return out


def tie(t: float, words: list[dict[str, Any]], edge: float = 0.04) -> dict[str, Any]:
    """How a moment t sits in the speech: tie kind, ms after the last word ended, ms before the next starts."""
    if not words:
        return {"tie": "no_speech"}
    prev = [w for w in words if w["end"] <= t + edge]
    nxt = [w for w in words if w["start"] >= t - edge]
    inside = [w for w in words if w["start"] + edge < t < w["end"] - edge]
    if inside:
        return {"tie": "inside_word", "word": inside[0]["text"]}
    p, q = (prev[-1] if prev else None), (nxt[0] if nxt else None)
    after = (t - p["end"]) if p else None
    before = (q["start"] - t) if q else None
    if (after is None or after > 1.0) and (before is None or before > 1.0):
        return {"tie": "no_speech"}
    gap = (q["start"] - p["end"]) if p and q else 9.0
    kind = "phrase_end" if p and p["phrase_end"] else ("pause" if gap >= 0.25 else "between_words")
    res: dict[str, Any] = {"tie": kind}
    if after is not None:
        res["after_word_ms"] = round(after * 1000)
    if before is not None:
        res["before_word_ms"] = round(before * 1000)
    return res


def _section(t: float, start: float, end: float) -> str:
    if t - start < SECTION:
        return "hook"
    if end - t <= SECTION:
        return "end"
    return "body"


def summarize(cuts: list[dict[str, Any]], start: float, end: float) -> dict[str, Any]:
    """Rhythm of a cut list over [start, end]."""
    points = [start] + [c["t"] for c in cuts] + [end]
    shots = [{"start": round(a, 3), "end": round(b, 3), "length": round(b - a, 3)} for a, b in zip(points, points[1:])]

    def stats(xs: list[float]) -> dict[str, float] | None:
        if not xs:
            return None
        return {"median": round(float(np.median(xs)), 2), "min": round(min(xs), 2), "max": round(max(xs), 2),
                "count": len(xs)}
    by_sec: dict[str, list[float]] = {"hook": [], "body": [], "end": []}
    for s in shots:
        by_sec[_section((s["start"] + s["end"]) / 2, start, end)].append(s["length"])
    kinds = {k: sum(1 for c in cuts if c["kind"] == k) for k in ("shot", "zoom", "jump")}
    ties: dict[str, int] = {}
    for c in cuts:
        if "tie" in c:
            ties[c["tie"]] = ties.get(c["tie"], 0) + 1
    before = [c["before_word_ms"] for c in cuts if c.get("tie") in ("pause", "phrase_end", "between_words")
              and "before_word_ms" in c]
    level, levels = 1.0, [1.0]
    for c in cuts:
        if c["kind"] == "zoom":
            level *= c["zoom"]
        elif c["kind"] == "shot":
            level = 1.0
        levels.append(round(level, 3))
    dur = max(1e-6, end - start)
    return {"duration": round(dur, 2), "cuts": len(cuts), "cuts_per_10s": round(10 * len(cuts) / dur, 2),
            "shot_length": stats([s["length"] for s in shots]),
            "by_section": {k: stats(v) for k, v in by_sec.items()},
            "kinds": kinds, "ties": ties,
            "before_next_word_ms": round(float(np.median(before))) if before else None,
            "zoom_steps": [c["zoom"] for c in cuts if c["kind"] == "zoom"], "zoom_levels": levels,
            "shots": shots}


def analyze(video: Path, transcript: dict[str, Any] | None = None, start: float = 0.0,
            duration: float | None = None) -> dict[str, Any]:
    frames, times, fps = read_frames(video, start, duration)
    det = detect_cuts(frames, times)
    words = words_of(transcript)
    for c in det["cuts"]:
        c.update(tie(c["t"], words) if words else {})
    end = float(times[-1] + 1 / fps)
    res = summarize(det["cuts"], float(times[0]), end)
    res.update({"fps": round(fps, 3), "start": round(float(times[0]), 3), "has_transcript": bool(words),
                "cut_list": det["cuts"], "soft": det["soft"]})
    return res


# ---- the same rhythm on the person's video --------------------------------------------------------------

def _out_map(duration: float, cuts: list[dict[str, Any]]):
    kept, cur = [], 0.0
    for c in sorted(cuts, key=lambda c: float(c["start"])):
        if float(c["start"]) > cur:
            kept.append((cur, float(c["start"])))
        cur = max(cur, float(c["end"]))
    if cur < duration:
        kept.append((cur, duration))

    def to_out(t: float) -> float | None:
        acc = 0.0
        for a, b in kept:
            if a <= t <= b:
                return acc + t - a
            acc += b - a
        return None
    return kept, to_out, sum(b - a for a, b in kept)


PREFER = {"pause": ("pause", "phrase_end"), "phrase_end": ("phrase_end", "pause"),
          "between_words": ("between_words", "pause", "phrase_end"), "inside_word": ("between_words", "pause", "phrase_end"),
          "no_speech": ("pause", "phrase_end", "between_words")}


def plan_rhythm(rhythm: dict[str, Any], transcript: dict[str, Any], duration: float,
                plan_cuts: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Visual change points on the person's video that follow the reference rhythm, as zoom steps.

    Candidates are the gaps between the person's words (never inside a word); each section aims at the
    reference's median shot length there, and prefers the reference's most common tie."""
    words = words_of(transcript)
    if not words:
        raise RefError("the person's transcript has no word times: transcribe the source first")
    kept, to_out, out_len = _out_map(duration, plan_cuts or [])
    lead = (rhythm.get("before_next_word_ms") or 120) / 1000
    cands = []
    for p, q in zip(words, words[1:]):
        gap = q["start"] - p["end"]
        if gap < 0.02:
            continue
        kind = "phrase_end" if p["phrase_end"] else ("pause" if gap >= 0.25 else "between_words")
        t = max(p["end"] + 0.02, q["start"] - min(lead, gap / 2))
        o = to_out(t)
        if o is None:             # inside a removed piece: the cut itself is the change
            continue
        cands.append({"src": round(t, 3), "out": round(o, 3), "tie": kind})
    ties = rhythm.get("ties") or {}
    main_tie = max(ties, key=ties.get) if ties else "pause"
    order = PREFER.get(main_tie, PREFER["pause"])
    secs = rhythm.get("by_section") or {}
    whole = (rhythm.get("shot_length") or {}).get("median") or 3.0

    def target(t: float) -> float:
        s = secs.get(_section(t, 0.0, out_len)) or {}
        return max(0.6, float(s.get("median") or whole))
    steps = [z for z in rhythm.get("zoom_steps") or [] if z > 0]
    punch = min(1.25, max((max(z, 1 / z) for z in steps), default=1.12))   # the reference's zoom step, in range
    ref_kinds = [c["kind"] for c in rhythm.get("cut_list", [])]
    ref_zoom = [c.get("zoom", 1.0) for c in rhythm.get("cut_list", [])]
    fixed = sorted(o for o in (to_out(float(c["start"])) for c in (plan_cuts or [])) if o is not None and 0 < o < out_len)
    srcs = {round(to_out(float(c["start"])) or -1, 3): float(c["start"]) for c in (plan_cuts or [])}
    changes, last, level, k = [], 0.0, 1.0, 0
    rank = {t: i for i, t in enumerate(order)}
    while True:
        tg = target(last + 1e-3)
        window = [c for c in cands if last + 0.6 * tg <= c["out"] <= last + 1.5 * tg and out_len - c["out"] >= 0.6]
        if not window:
            window = [c for c in cands if c["out"] > last + 1.5 * tg and out_len - c["out"] >= 0.6][:1]
        nxt_fixed = next((f for f in fixed if f > last + 1e-3), None)
        pick = min(window, key=lambda c: (rank.get(c["tie"], 9), abs(c["out"] - (last + tg)))) if window else None
        if nxt_fixed is not None and (pick is None or nxt_fixed <= pick["out"]):
            # the person's own cut (a pause or a take removed) is a change already: no zoom step here
            changes.append({"src": srcs.get(round(nxt_fixed, 3), 0.0), "out": round(nxt_fixed, 3), "tie": "plan_cut",
                            "target_s": round(tg, 2), "ref_kind": "jump", "zoom": level, "from_plan": True})
            last = nxt_fixed
            continue
        if pick is None:
            break
        ref_kind = ref_kinds[k % len(ref_kinds)] if ref_kinds else "zoom"
        if ref_kind == "zoom" and ref_zoom:
            z = ref_zoom[k % len(ref_zoom)]
            new = level * z
            new = 1.0 if new < 1.01 else min(1.25, new)
        else:
            new = 1.0 if level > 1.0 else punch      # one shot here: every change is a zoom step in or out
        if abs(new - level) < 0.01:
            new = 1.0 if level > 1.0 else punch
        level = round(new, 3)
        changes.append({**pick, "target_s": round(tg, 2), "ref_kind": ref_kind, "zoom": level})
        last, k = pick["out"], k + 1
    zoom_events, cur, start = [], 1.0, 0.0
    for c in [c for c in changes if not c.get("from_plan")] + [{"src": duration, "zoom": 1.0}]:
        if cur > 1.0 and c["src"] - start > 0.05:
            zoom_events.append({"start": round(start, 3), "end": round(min(c["src"], duration), 3), "zoom": cur})
        start, cur = c["src"], c["zoom"]
    got = summarize([{"t": c["out"], "kind": "zoom", "zoom": 1.0} for c in changes], 0.0, out_len)
    achieved = {sec: [(secs.get(sec) or {}).get("median"), (got["by_section"].get(sec) or {}).get("median")]
                for sec in ("hook", "body", "end")}
    return {"achieved": achieved, "changes": changes, "zoom_events": zoom_events, "out_duration": round(out_len, 2),
            "main_tie": main_tie, "zoom_style": "cut" if steps else "either", "zoom_step": round(punch, 3),
            "inserts_hint": [c["out"] for c in changes if c["ref_kind"] == "shot"]}


def compare(ref: dict[str, Any], sample: dict[str, Any]) -> dict[str, Any]:
    """Rhythm numbers of two analyses side by side, with relative differences of the shot lengths."""
    def rel(a: float | None, b: float | None) -> float | None:
        return round(abs(a - b) / a, 2) if a and b is not None else None
    res: dict[str, Any] = {"cuts_per_10s": [ref["cuts_per_10s"], sample["cuts_per_10s"]]}
    for sec in ("hook", "body", "end"):
        a, b = (ref["by_section"].get(sec) or {}).get("median"), (sample["by_section"].get(sec) or {}).get("median")
        res[f"{sec}_median_s"] = [a, b]
        res[f"{sec}_diff"] = rel(a, b)
    res["ties"] = [ref.get("ties"), sample.get("ties")]
    diffs = [v for k, v in res.items() if k.endswith("_diff") and v is not None]
    pace = rel(ref["cuts_per_10s"], sample["cuts_per_10s"])
    res["verdict"] = "close" if diffs and max(diffs) <= 0.25 and (pace or 0) <= 0.25 else "differs"
    return res


TIE_UA = {"pause": "у паузі", "phrase_end": "після кінця фрази", "between_words": "між словами без паузи",
          "inside_word": "посеред слова", "no_speech": "без мовлення"}
KIND_UA = {"shot": "новий план", "zoom": "наближення/віддалення", "jump": "джамп-кат (той самий план)"}


def report_md(r: dict[str, Any], name: str) -> str:
    def sec(k: str) -> str:
        s = r["by_section"].get(k)
        return f"{s['median']} с (від {s['min']} до {s['max']}, планів: {s['count']})" if s else "—"
    lines = [f"# Ритм склейок: {name}", "",
             f"- Тривалість: {r['duration']} с, склейок: {r['cuts']} ({r['cuts_per_10s']} на 10 с)",
             f"- Довжина плану (медіана): {(r['shot_length'] or {}).get('median')} с",
             f"- Перші 3 с: {sec('hook')}", f"- Середина: {sec('body')}", f"- Останні 3 с: {sec('end')}",
             "- Види склейок: " + ", ".join(f"{KIND_UA[k]} — {v}" for k, v in r["kinds"].items() if v)]
    if r.get("ties"):
        lines.append("- Прив'язка до мовлення: " + ", ".join(f"{TIE_UA.get(k, k)} — {v}" for k, v in r["ties"].items()))
    if r.get("before_next_word_ms") is not None:
        lines.append(f"- Склейка зазвичай за {r['before_next_word_ms']} мс до наступного слова")
    if r["zoom_steps"]:
        lines.append("- Кроки наближення: " + ", ".join(f"×{z}" for z in r["zoom_steps"]))
    if r["soft"]:
        lines.append(f"- Плавних змін (переходи або рух камери, наступний крок): {len(r['soft'])}")
    lines += ["", "| # | Час | План до, с | Вид | Прив'язка |", "|---|---|---|---|---|"]
    for k, c in enumerate(r["cut_list"], 1):
        prev = r["shots"][k - 1]["length"]
        kind = KIND_UA[c["kind"]] + (f" ×{c['zoom']}" if c["kind"] == "zoom" else "")
        t = TIE_UA.get(c.get("tie", ""), "—")
        if c.get("before_word_ms") is not None and c.get("tie") != "inside_word":
            t += f", {c['before_word_ms']} мс до слова"
        lines.append(f"| {k} | {c['t']:.2f} | {prev} | {kind} | {t} |")
    if r["soft"]:
        lines += ["", "Плавні зміни (не рахуються як склейки):", ""]
        lines += [f"- {s['start']:.2f}–{s['end']:.2f} с ({s['frames']} кадрів)" for s in r["soft"]]
    lines += ["", "Точність: ± 1 кадр. Склейку між дуже схожими кадрами (той самий план, людина не рухалась) "
              "може бути не видно — звір аркуш кадрів."]
    return "\n".join(lines) + "\n"
