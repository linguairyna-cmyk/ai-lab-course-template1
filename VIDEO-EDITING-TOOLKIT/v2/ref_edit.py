"""REEL AI STUDIO V2 — measure the editing of a reference video and turn it into a plan for the person's video.

Same approach as the subtitle copy (ref_text.py): measure → structured description → reproduce.
numpy + Pillow + FFmpeg only. Every frame of the reference is read small (WORK_W px wide) once.

1. cuts and rhythm (`find_boundaries`): hard cuts from two signals — a jump of the colour histogram and a spike of the
   picture difference against its neighbours (so a punch-in on the same background is found too); soft transitions by
   twin comparison (a run of moderate changes that adds up to a new shot). Single odd frames are flashes, not cuts.
2. transitions (`classify_transition`): every boundary is read as cut, dissolve, dip to black, flash (white), whip
   (fast sideways move with blur), zoom (scale + blur), iris (new shot opens from the centre) or wipe.
3. zooms (`shot_zoom`, `cut_zoom`): inside a shot the scale against an anchor frame is tracked → smooth push-ins /
   pull-outs (from, to, length, eased or linear) and slow drifts; across a cut the two frames are matched over scale and
   centre → jump zoom ("punch-in by a cut") or plain jump cut.
4. cutaways (`cutaways`): shots whose colours do not belong to the main scene are inserts (B-roll); a picture on a flat
   colour background is a circle, rounded square or picture-in-picture interruption, with the background colour.
5. effects (`measure_effects`): brightness, contrast, saturation, warmth, black & white, vignette, grain, shake,
   flashes, freeze frames, letterbox bars, blurred shots.

`recipe()` turns the measurements into a style description; `plan_from_recipe()` places it on the person's own
timeline (their cuts, their phrases) using only what the studio renders. Everything is an estimate: soft
transitions over a moving picture, busy backgrounds and strong compression make it less exact. Check the event sheet
by eye.
"""
from __future__ import annotations

import json
import math
import subprocess
from pathlib import Path
from typing import Any, Callable

import numpy as np
from PIL import Image, ImageDraw

WORK_W = 108                 # analysis width (px); height follows the aspect ratio
MAX_SECONDS = 180.0
SAMPLE_HZ = 10.0             # zoom tracking rate inside a shot

# studio names of what can be reproduced (transitions.py / effects.py / look.py)
TRANSITION_MAP = {"dissolve": "dissolve", "dip": "dip", "flash": "flash", "whip": "whip", "zoom": "zoom",
                  "iris": "iris", "wipe": "whip", "blur": "dissolve"}
TRANSITION_NOTE = {"wipe": "a wipe is played as «Ривок убік» (whip): the studio has no wipe in V2",
                   "blur": "a blur transition is played as «Перетікання» (dissolve): the studio has no blur transition"}


class RefEditError(Exception):
    pass


# ---------------------------------------------------------------- reading

def probe(video: Path) -> dict[str, Any]:
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=width,height,r_frame_rate:format=duration", "-of", "json", str(video)],
                         capture_output=True, text=True)
    if out.returncode != 0:
        raise RefEditError(f"cannot read {video.name}: {out.stderr.strip()[:200]}")
    data = json.loads(out.stdout)
    st = data["streams"][0]
    num, den = (st.get("r_frame_rate") or "30/1").split("/")
    fps = float(num) / float(den or 1)
    return {"width": int(st["width"]), "height": int(st["height"]), "fps": fps if 5 <= fps <= 120 else 30.0,
            "duration": float(data["format"]["duration"])}


def read_frames(video: Path, start: float = 0.0, duration: float | None = None,
                width: int = WORK_W) -> tuple[np.ndarray, float]:
    """All frames of [start, start+duration] as uint8 RGB (N, h, w, 3) at the source frame rate."""
    info = probe(video)
    dur = info["duration"] - start if duration is None else duration
    if dur <= 0:
        raise RefEditError("nothing to analyse in this stretch")
    if dur > MAX_SECONDS:
        raise RefEditError(f"the stretch is {dur:.0f} s; analyse at most {MAX_SECONDS:.0f} s at a time (--start/--duration)")
    h = int(round(width * info["height"] / info["width"] / 2)) * 2
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", f"{start:.3f}", "-t", f"{dur:.3f}", "-i", str(video),
           "-vf", f"scale={width}:{h}:flags=area", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    raw = subprocess.run(cmd, capture_output=True)
    if raw.returncode != 0 or not raw.stdout:
        raise RefEditError(f"ffmpeg could not decode {video.name}")
    n = len(raw.stdout) // (width * h * 3)
    if n < 3:
        raise RefEditError("the stretch is too short (fewer than 3 frames)")
    return np.frombuffer(raw.stdout[: n * width * h * 3], np.uint8).reshape(n, h, width, 3), info["fps"]


def sample_stats(video: Path, rate: float = 2.0) -> dict[str, float]:
    """Colour statistics of a whole video from `rate` frames per second (the person's own footage)."""
    info = probe(video)
    h = int(round(WORK_W * info["height"] / info["width"] / 2)) * 2
    raw = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(video), "-vf",
                          f"fps={rate},scale={WORK_W}:{h}:flags=area", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                         capture_output=True)
    n = len(raw.stdout) // (WORK_W * h * 3)
    if raw.returncode != 0 or n < 1:
        raise RefEditError(f"ffmpeg could not decode {video.name}")
    return colour_stats(np.frombuffer(raw.stdout[: n * WORK_W * h * 3], np.uint8).reshape(n, h, WORK_W, 3))


def still(video: Path, at: float, width: int = 540) -> np.ndarray:
    """One frame at `at` seconds, RGB uint8, `width` px wide (for grain and sharpness)."""
    raw = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", f"{max(0.0, at):.3f}", "-i", str(video),
                          "-frames:v", "1", "-vf", f"scale={width}:-2", "-f", "image2pipe", "-vcodec", "png", "-"],
                         capture_output=True)
    if raw.returncode != 0 or not raw.stdout:
        raise RefEditError(f"no frame at {at:.2f} s")
    import io
    return np.asarray(Image.open(io.BytesIO(raw.stdout)).convert("RGB"))


# ---------------------------------------------------------------- per-frame signals

def gray(frames: np.ndarray) -> np.ndarray:
    f = frames.astype(np.float32) / 255.0
    return f[..., 0] * 0.299 + f[..., 1] * 0.587 + f[..., 2] * 0.114


def histograms(frames: np.ndarray, bins: int = 4) -> np.ndarray:
    q = (frames // (256 // bins)).astype(np.int32)
    idx = q[..., 0] * bins * bins + q[..., 1] * bins + q[..., 2]
    n = frames.shape[0]
    flat = idx.reshape(n, -1)
    out = np.zeros((n, bins ** 3), np.float32)
    for i in range(n):
        out[i] = np.bincount(flat[i], minlength=bins ** 3)
    return out / flat.shape[1]


def hist_dist(a: np.ndarray, b: np.ndarray) -> float:
    return float(0.5 * np.abs(a - b).sum())


def robust_diff(a: np.ndarray, b: np.ndarray, keep: float = 0.75) -> float:
    """Mean of the smaller `keep` share of |a-b| (subtitles, hands and other local changes do not dominate)."""
    d = np.abs(a - b).ravel()
    k = max(1, int(d.size * keep))
    return float(np.partition(d, k - 1)[:k].mean())


def signals(frames: np.ndarray) -> dict[str, np.ndarray]:
    g = gray(frames)
    hs = histograms(frames)
    n = len(frames)
    hd = np.zeros(n, np.float32)
    d = np.zeros(n, np.float32)
    for i in range(1, n):
        hd[i] = hist_dist(hs[i - 1], hs[i])
        d[i] = float(np.abs(g[i] - g[i - 1]).mean())
    return {"gray": g, "hist": hs, "hd": hd, "d": d, "luma": g.reshape(n, -1).mean(1)}


# ---------------------------------------------------------------- 1. cuts and rhythm

def _local_median(x: np.ndarray, i: int, r: int = 6) -> float:
    lo, hi = max(1, i - r), min(len(x), i + r + 1)
    vals = np.concatenate([x[lo:i], x[i + 1:hi]])
    return float(np.median(vals)) if vals.size else 0.0


def find_boundaries(sig: dict[str, np.ndarray], fps: float) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Shot boundaries [{a, b, kind: cut|gradual}] (a = last frame of the old shot, b = first frame of the new one)
    and single-frame flashes [{frame, t, luma_jump}]."""
    hd, d, g, hs = sig["hd"], sig["d"], sig["gray"], sig["hist"]
    n = len(hd)
    med_hd = float(np.median(hd[1:])) if n > 1 else 0.0
    th = max(0.28, 6 * med_hd)
    tl = max(0.07, 2.5 * med_hd)
    is_jump = np.zeros(n, bool)
    for i in range(1, n):
        spike = d[i] > max(0.035, 4.0 * _local_median(d, i))
        is_jump[i] = hd[i] > th or (spike and d[i] > 0.05)
    boundaries: list[dict[str, Any]] = []
    flashes: list[dict[str, Any]] = []
    i = 1
    while i < n:
        if is_jump[i]:
            # a single odd frame (flash, glitch): the frame after it matches the frame before it
            if i + 1 < n and is_jump[i + 1] and robust_diff(g[i - 1], g[i + 1]) < 0.35 * max(d[i], 1e-6) \
                    and hist_dist(hs[i - 1], hs[i + 1]) < tl:
                flashes.append({"frame": i, "t": round(i / fps, 3),
                                "luma_jump": round(float(sig["luma"][i] - sig["luma"][i - 1]), 3)})
                i += 2
                continue
            boundaries.append({"a": i - 1, "b": i, "kind": "cut"})
            i += 1
            continue
        base = float(np.median(d[max(1, i - 15):i])) if i > 1 else float(d[i])
        if hd[i] > tl or d[i] > max(0.006, 3.0 * base):
            # twin comparison: follow the run of moderate changes, compare its ends
            start = i - 1
            j = i
            quiet = 0
            while j + 1 < n and quiet < 2:
                j += 1
                if is_jump[j]:
                    quiet = 0
                    continue
                if hd[j] > tl or d[j] > max(0.006, 3.0 * base):
                    quiet = 0
                else:
                    quiet += 1
            end = j - quiet + 1 if quiet else j
            end = min(end, n - 1)
            total = hist_dist(hs[start], hs[end])
            spatial = robust_diff(g[start], g[end])
            frames_long = end - start
            if frames_long >= 3 and (total > th or spatial > 0.09) and frames_long <= 2.0 * fps:
                boundaries.append({"a": start, "b": end, "kind": "gradual"})
                i = end + 1
                continue
            i = max(i + 1, end)
            continue
        i += 1
    # merge overlaps (a jump inside a gradual run belongs to it)
    merged: list[dict[str, Any]] = []
    for bd in sorted(boundaries, key=lambda x: x["a"]):
        if merged and bd["a"] <= merged[-1]["b"]:
            merged[-1]["b"] = max(merged[-1]["b"], bd["b"])
            merged[-1]["kind"] = "gradual"
        else:
            merged.append(dict(bd))
    floor = 2.5 * float(np.median(d[1:])) if n > 1 else 0.0     # ordinary frame-to-frame change (noise, motion)
    for bd in merged:
        if bd["kind"] == "gradual":
            inner = float(np.mean(d[bd["a"] + 1:bd["b"] + 1]))
            lim = max(0.004, 0.35 * inner, floor)
            grow = bd["b"] - bd["a"]                             # never more than doubles on each side
            k = 0
            while bd["a"] > 0 and k < grow and d[bd["a"]] > lim and not is_jump[bd["a"]]:
                bd["a"] -= 1
                k += 1
            k = 0
            while bd["b"] + 1 < n and k < grow and d[bd["b"] + 1] > lim and not is_jump[bd["b"] + 1]:
                bd["b"] += 1
                k += 1
    return merged, flashes


def shots_from(boundaries: list[dict[str, Any]], n: int, fps: float) -> list[dict[str, Any]]:
    shots, cursor = [], 0
    for bd in boundaries:
        if bd["a"] >= cursor:
            shots.append({"f0": cursor, "f1": bd["a"]})
        cursor = bd["b"]
    if cursor <= n - 1:
        shots.append({"f0": cursor, "f1": n - 1})
    for k, s in enumerate(shots):
        s.update(id=k + 1, start=round(s["f0"] / fps, 3), end=round((s["f1"] + 1) / fps, 3),
                 length=round((s["f1"] + 1 - s["f0"]) / fps, 3))
    return shots


def rhythm(shots: list[dict[str, Any]], duration: float) -> dict[str, Any]:
    lens = np.array([s["length"] for s in shots], float)
    first3 = sum(1 for s in shots if s["start"] < 3.0)
    thirds = []
    for k in range(3):
        a, b = duration * k / 3, duration * (k + 1) / 3
        inside = [s for s in shots if a <= s["start"] < b]
        thirds.append(round((b - a) / max(1, len(inside)), 2))
    return {"shots": len(shots), "cuts_per_10s": round(10 * max(0, len(shots) - 1) / max(duration, 1e-6), 2),
            "avg_shot_s": round(float(lens.mean()), 2), "median_shot_s": round(float(np.median(lens)), 2),
            "shortest_s": round(float(lens.min()), 2), "longest_s": round(float(lens.max()), 2),
            "shots_in_first_3s": first3, "avg_shot_by_thirds_s": thirds,
            "pace": ("fast" if lens.mean() < 1.5 else "medium" if lens.mean() < 3.5 else "calm")}


# ---------------------------------------------------------------- zoom maths

def zoom_crop(img: np.ndarray, s: float, cx: float = 0.5, cy: float = 0.5) -> np.ndarray:
    """The picture zoomed in by s (≥1) around (cx, cy) (fractions), same size, bilinear."""
    h, w = img.shape
    s = max(1.0, s)
    cw, ch = w / s, h / s
    x0 = max(0.0, min(max(cx * w - cw / 2, 0.0), w - cw))
    y0 = max(0.0, min(max(cy * h - ch / 2, 0.0), h - ch))
    im = Image.fromarray(img.astype(np.float32), mode="F")
    return np.asarray(im.resize((w, h), Image.BILINEAR, box=(x0, y0, x0 + cw, y0 + ch)), np.float32)


def _core(img: np.ndarray, margin: float = 0.08) -> np.ndarray:
    h, w = img.shape
    my, mx = int(h * margin), int(w * margin)
    c = img[my:h - my, mx:w - mx]
    return c - c.mean()


def scale_err(a: np.ndarray, b: np.ndarray, s: float, cx: float = 0.5, cy: float = 0.5) -> float:
    """How well b equals a zoomed by s (s<1: b is wider than a)."""
    if s >= 1:
        return robust_diff(_core(zoom_crop(a, s, cx, cy)), _core(b))
    return robust_diff(_core(a), _core(zoom_crop(b, 1 / s, cx, cy)))


def best_scale(a: np.ndarray, b: np.ndarray, lo: float, hi: float, steps: int,
               centres: bool = False) -> tuple[float, float, float, float]:
    """(scale, cx, cy, error) of b relative to a: log-spaced scales; with centres, the zoom centre too
    (coarse 3×3 grid with every scale, then a finer grid around the best)."""
    grid = np.exp(np.linspace(math.log(lo), math.log(hi), steps))
    coarse = (0.35, 0.5, 0.65) if centres else (0.5,)
    best = (1.0, 0.5, 0.5, float("inf"))
    for cx in coarse:
        for cy in coarse:
            for s in grid:
                e = scale_err(a, b, float(s), cx, cy)
                if e < best[3] - 1e-9 or (abs(e - best[3]) < 1e-9 and (cx, cy) == (0.5, 0.5)):
                    best = (float(s), cx, cy, e)
    if centres and abs(math.log(best[0])) > 0.03:
        k = int(np.argmin(np.abs(grid - best[0])))
        for cx in np.linspace(best[1] - 0.1, best[1] + 0.1, 5):
            for cy in np.linspace(best[2] - 0.1, best[2] + 0.1, 5):
                for s in np.exp(np.linspace(math.log(grid[max(0, k - 1)]), math.log(grid[min(len(grid) - 1, k + 1)]), 7)):
                    e = scale_err(a, b, float(s), float(cx), float(cy))
                    if e < best[3] - 1e-9:
                        best = (float(s), round(float(cx), 3), round(float(cy), 3), e)
    return best


def shot_zoom(g: np.ndarray, shot: dict[str, Any], fps: float, skip: set[int] | None = None) -> dict[str, Any]:
    """Scale curve of one shot (10 per second) and the zoom moves in it; `skip` = flash frames."""
    step = max(1, int(round(fps / SAMPLE_HZ)))
    bad = skip or set()
    idx = [i for i in range(shot["f0"], shot["f1"] + 1, step) if i not in bad and i - 1 not in bad]
    if len(idx) < 4:
        return {"curve": [], "moves": []}
    anchor, z_anchor, base = idx[0], 1.0, None
    zs = [1.0]
    prev_rel = 1.0
    for i in idx[1:]:
        cands = prev_rel * np.exp(np.linspace(-0.035, 0.035, 15))
        errs = [scale_err(g[anchor], g[i], float(s)) for s in cands]
        k = int(np.argmin(errs))
        rel, err = float(cands[k]), float(errs[k])
        if base is None:
            base = max(err, 0.004)
        zs.append(z_anchor * rel)
        prev_rel = rel
        if err > 2.5 * base:          # the picture changed too much: continue from this frame
            anchor, z_anchor, prev_rel, base = i, z_anchor * rel, 1.0, None
    z = np.array(zs)
    if len(z) >= 3:                    # 3-point median against single bad matches
        z = np.array([z[0]] + [float(np.median(z[k - 1:k + 2])) for k in range(1, len(z) - 1)] + [z[-1]])
    t = np.array([i / fps for i in idx])
    moves = _zoom_moves(t, z, shot)
    return {"curve": [[round(float(a), 2), round(float(b), 4)] for a, b in zip(t, z)], "moves": moves}


def _zoom_moves(t: np.ndarray, z: np.ndarray, shot: dict[str, Any]) -> list[dict[str, Any]]:
    if len(z) < 4:
        return []
    lz = np.log(z)
    rate = np.gradient(lz, t)
    moving = np.abs(rate) > 0.025                      # 2.5 % per second
    moves, k = [], 0
    while k < len(z):
        if not moving[k]:
            k += 1
            continue
        j = k
        while j + 1 < len(z) and (moving[j + 1] or (j + 2 < len(z) and moving[j + 2] and np.sign(rate[j + 2]) == np.sign(rate[k]))):
            j += 1
        a, b = max(0, k - 1), min(len(z) - 1, j + 1)
        dz = z[b] / z[a]
        if abs(math.log(dz)) >= 0.04:
            seg = np.abs(np.diff(lz[a:b + 1]))
            third = max(1, len(seg) // 3)
            mid, edge = seg[third:-third].mean() if len(seg) > 2 else seg.mean(), np.r_[seg[:third], seg[-third:]].mean()
            length = float(t[b] - t[a])
            moves.append({"kind": "push_in" if dz > 1 else "pull_out", "start": round(float(t[a]), 2),
                          "end": round(float(t[b]), 2), "length_s": round(length, 2), "from": round(float(z[a]), 3),
                          "to": round(float(z[b]), 3), "factor": round(float(dz), 3),
                          "easing": "eased" if mid > 1.3 * max(edge, 1e-6) else "linear",
                          "drift": length >= 0.8 * shot["length"] and abs(math.log(dz)) / max(length, 1e-6) < 0.06})
        k = j + 1
    return moves


def cut_zoom(g: np.ndarray, sig: dict[str, np.ndarray], bd: dict[str, Any]) -> dict[str, Any] | None:
    """Same scene on both sides of a hard cut? Then it is a jump zoom (scale ≠ 1) or a plain jump cut."""
    a, b = g[bd["a"]], g[bd["b"]]
    if hist_dist(sig["hist"][bd["a"]], sig["hist"][bd["b"]]) > 0.3:
        return None
    s, cx, cy, err = best_scale(a, b, 0.66, 1.5, 33, centres=True)
    if err > 0.05:
        return None
    if abs(math.log(s)) < 0.04:
        return {"kind": "jump_cut", "factor": 1.0, "match_err": round(err, 4)}
    return {"kind": "jump_zoom_in" if s > 1 else "jump_zoom_out", "factor": round(s, 3),
            "centre": [cx, cy], "match_err": round(err, 4)}


# ---------------------------------------------------------------- 2. transitions

def _shift(a: np.ndarray, b: np.ndarray) -> tuple[float, float, float]:
    """Phase correlation: (dx, dy, peak) of b against a, in px."""
    fa, fb = np.fft.fft2(a - a.mean()), np.fft.fft2(b - b.mean())
    r = fa.conj() * fb
    r /= np.abs(r) + 1e-9
    c = np.real(np.fft.ifft2(r))
    k = np.unravel_index(int(np.argmax(c)), c.shape)
    h, w = a.shape
    dy = k[0] if k[0] <= h // 2 else k[0] - h
    dx = k[1] if k[1] <= w // 2 else k[1] - w
    return float(dx), float(dy), float(c.max())


def sharpness(img: np.ndarray) -> float:
    lap = 4 * img[1:-1, 1:-1] - img[:-2, 1:-1] - img[2:, 1:-1] - img[1:-1, :-2] - img[1:-1, 2:]
    return float(lap.var())


def classify_transition(frames: np.ndarray, sig: dict[str, np.ndarray], bd: dict[str, Any],
                        fps: float) -> dict[str, Any]:
    g, luma = sig["gray"], sig["luma"]
    n = len(g)
    a, b = bd["a"], bd["b"]
    pre, post = max(0, a - 1), min(n - 1, b + 1)
    res: dict[str, Any] = {"at": round((a + b + 1) / 2 / fps, 3), "frames": [a, b],
                           "length_s": round((b - a) / fps, 3) if bd["kind"] == "gradual" else 0.0}
    # flash / dip: the darkest or brightest frame around the boundary
    lo_, hi_ = max(0, a - 2), min(n, b + 3)
    win = luma[lo_:hi_]
    ends = (luma[pre], luma[post])
    kmin, kmax = int(np.argmin(win)), int(np.argmax(win))
    if win[kmin] < 0.12 and win[kmin] < 0.45 * min(ends):
        span = [i for i in range(lo_, hi_) if luma[i] < 0.5 * min(ends)]
        res.update(type="dip", length_s=round(max(len(span), 1, b - a if bd["kind"] == "gradual" else 0) / fps, 3), detail={"darkest": round(float(win[kmin]), 3)})
        return res
    if win[kmax] > 0.85 and win[kmax] > 1.35 * max(ends):
        span = [i for i in range(lo_, hi_) if luma[i] > 0.5 * (win[kmax] + max(ends))]
        res.update(type="flash", length_s=round(max(len(span), 1, b - a if bd["kind"] == "gradual" else 0) / fps, 3), detail={"brightest": round(float(win[kmax]), 3)})
        return res
    if bd["kind"] == "cut":
        res.update(_blur_around_cut(g, a, b, fps) or {"type": "cut"})
        return res
    A, B = g[a], g[b]
    mids = list(range(a + 1, b))
    if not mids:
        res.update(type="cut")
        return res
    # dissolve: every middle frame is a blend α·A + (1-α)·B with α falling
    alphas, resid = [], []
    dAB = (A - B).ravel()
    denom = float(dAB @ dAB) + 1e-9
    for m in mids:
        al = float(((g[m] - B).ravel() @ dAB) / denom)
        alphas.append(al)
        resid.append(float(np.abs(g[m] - (al * A + (1 - al) * B)).mean()))
    blend_ok = (np.mean(resid) < 0.035 and all(x >= y - 0.12 for x, y in zip(alphas, alphas[1:]))
                and alphas[0] > 0.4 and alphas[-1] < 0.6)
    # whip: large one-direction shifts with motion blur
    shifts = [_shift(g[m - 1], g[m]) for m in range(a + 1, b + 1)]
    w = g.shape[2]
    big = [s for s in shifts if abs(s[0]) > 0.08 * w or abs(s[1]) > 0.08 * g.shape[1]]
    sharp_mid = np.mean([sharpness(g[m]) for m in mids])
    sharp_ends = 0.5 * (sharpness(A) + sharpness(B)) + 1e-9
    blurred = sharp_mid < 0.55 * sharp_ends
    # zoom: the middle frames are a scaled A then a scaled B, with blur
    s_in = best_scale(A, g[mids[len(mids) // 2]], 0.8, 1.6, 13)[0] if len(mids) else 1.0
    # iris / wipe: which pixels already show B in the middle frame
    def closer(m: int) -> np.ndarray:
        return np.abs(g[m] - B) < np.abs(g[m] - A) - 0.02
    closer_b = closer(mids[len(mids) // 2])
    for m in mids:                                   # the middle frame closest to half-way
        if abs(closer(m).mean() - 0.5) < abs(closer_b.mean() - 0.5):
            closer_b = closer(m)
    detail: dict[str, Any] = {}
    if blend_ok:
        kind = "dissolve"
    elif len(big) >= max(1, len(shifts) // 3) and blurred:
        dx = sum(s[0] for s in big)
        dy = sum(s[1] for s in big)
        kind = "whip"
        detail["direction"] = ("left" if dx < 0 else "right") if abs(dx) >= abs(dy) else ("up" if dy < 0 else "down")
    elif s_in > 1.08 and blurred:
        kind = "zoom"
        detail["peak_scale"] = round(s_in, 2)
    else:
        h_, w_ = closer_b.shape
        yy, xx = np.mgrid[0:h_, 0:w_]
        share = float(closer_b.mean())
        kind = "dissolve"
        if 0.1 < share < 0.9:
            r = np.hypot(xx - w_ / 2, yy - h_ / 2)
            inner = closer_b[r < np.quantile(r, share)].mean()
            cols = closer_b.mean(0)
            rows = closer_b.mean(1)
            if inner > 0.85:
                kind = "iris"
            elif max(abs(cols[: w_ // 4].mean() - cols[-w_ // 4:].mean()), abs(rows[: h_ // 4].mean() - rows[-h_ // 4:].mean())) > 0.7:
                kind = "wipe"
                detail["direction"] = ("left" if cols[-w_ // 4:].mean() > cols[: w_ // 4].mean() else "right") \
                    if abs(cols[: w_ // 4].mean() - cols[-w_ // 4:].mean()) >= abs(rows[: h_ // 4].mean() - rows[-h_ // 4:].mean()) \
                    else ("up" if rows[-h_ // 4:].mean() > rows[: h_ // 4].mean() else "down")
        detail["confidence"] = "low" if kind == "dissolve" else "medium"
    res.update(type=kind, detail=detail)
    return res


def _blur_around_cut(g: np.ndarray, a: int, b: int, fps: float) -> dict[str, Any] | None:
    """A hard cut hidden inside a few blurred frames: zoom transition (scale grows into the cut), whip (big
    sideways shifts) or plain blur. None when the frames around the cut are as sharp as the shots."""
    n = len(g)
    far = [i for i in (a - 9, a - 8, a - 7, b + 7, b + 8, b + 9) if 0 <= i < n]
    if len(far) < 3:
        return None
    ref = float(np.median([sharpness(g[i]) for i in far])) + 1e-9
    left = right = 0
    while a - left >= 0 and left < 9 and sharpness(g[a - left]) < 0.55 * ref:
        left += 1
    while b + right < n and right < 9 and sharpness(g[b + right]) < 0.55 * ref:
        right += 1
    if left + right < 3 or min(left, right) < 1:
        return None
    a0, b1 = max(0, a - left), min(n - 1, b + right)
    s_in = best_scale(g[a0], g[a], 0.85, 1.9, 15)[0]
    s_out = best_scale(g[b1], g[b], 0.85, 1.9, 15)[0]
    length = round((b1 - a0) / fps, 3)
    if max(s_in, s_out) > 1.08:
        return {"type": "zoom", "length_s": length, "detail": {"peak_scale": round(max(s_in, s_out), 2)},
                "frames": [int(a0), int(b1)]}
    shifts = [_shift(g[i - 1], g[i]) for i in range(a0 + 1, a + 1)] + [_shift(g[i - 1], g[i]) for i in range(b + 1, b1 + 1)]
    w = g.shape[2]
    big = [x for x in shifts if abs(x[0]) > 0.06 * w or abs(x[1]) > 0.06 * g.shape[1]]
    if big and len(big) >= len(shifts) // 2:
        dx, dy = sum(x[0] for x in big), sum(x[1] for x in big)
        return {"type": "whip", "length_s": length, "frames": [int(a0), int(b1)],
                "detail": {"direction": ("left" if dx < 0 else "right") if abs(dx) >= abs(dy) else ("up" if dy < 0 else "down")}}
    return {"type": "blur", "length_s": length, "frames": [int(a0), int(b1)], "detail": {}}


# ---------------------------------------------------------------- 4. cutaways

def frame_on_background(frame: np.ndarray) -> dict[str, Any] | None:
    """A picture on a flat colour background: circle, rounded square or picture-in-picture, else None."""
    f = frame.astype(np.float32) / 255.0
    h, w, _ = f.shape
    ring = np.concatenate([f[: h // 12].reshape(-1, 3), f[-h // 12:].reshape(-1, 3),
                           f[:, : w // 12].reshape(-1, 3), f[:, -w // 12:].reshape(-1, 3)])
    colour = np.median(ring, 0)
    if float(np.abs(ring - colour).mean()) > 0.04:
        return None
    content = np.abs(f - colour).max(2) > 0.12
    if content.mean() < 0.04:
        return None                                      # a plain colour card, not a picture
    ys, xs = np.where(content)
    y0, y1, x0, x1 = (float(np.quantile(ys, 0.003)), float(np.quantile(ys, 0.997)), float(np.quantile(xs, 0.003)),
                      float(np.quantile(xs, 0.997)))
    bw, bh = max(1.0, x1 - x0), max(1.0, y1 - y0)
    if bw * bh > 0.85 * w * h:
        return None
    box = content[int(y0):int(y1) + 1, int(x0):int(x1) + 1]
    fill = float(box.mean())
    size = float(bw * bh / (w * h))
    corner = float(np.mean([box[:max(1, box.shape[0] // 8), :max(1, box.shape[1] // 8)].mean(),
                            box[-max(1, box.shape[0] // 8):, -max(1, box.shape[1] // 8):].mean()]))
    aspect = bw / bh * w / h if h else 1
    if size < 0.18 and (x0 > w * 0.45 or x1 < w * 0.55):
        kind = "pip"
    elif corner < 0.25 and 0.6 < fill < 0.85 and 0.75 < bw / max(bh, 1) * (1.0) < 1.35:
        kind = "circle"
    else:
        kind = "square" if corner < 0.75 else "card"
    hexc = "#" + "".join(f"{int(round(c * 255)):02X}" for c in colour)
    return {"kind": kind, "background": hexc, "box": [round(x0 / w, 3), round(y0 / h, 3), round(bw / w, 3), round(bh / h, 3)],
            "fill": round(fill, 3), "aspect": round(float(aspect), 2)}


def cutaways(frames: np.ndarray, sig: dict[str, np.ndarray], shots: list[dict[str, Any]],
             fps: float) -> list[dict[str, Any]]:
    """Every shot labelled speaker / insert / framed, with the main scene found by colour."""
    hs = sig["hist"]
    mean_h = [hs[s["f0"]:s["f1"] + 1].mean(0) for s in shots]
    groups: list[dict[str, Any]] = []
    for k, (s, mh) in enumerate(zip(shots, mean_h)):
        for gr in groups:
            if hist_dist(gr["h"], mh) < 0.3:
                gr["shots"].append(k)
                gr["time"] += s["length"]
                gr["h"] = (gr["h"] * (len(gr["shots"]) - 1) + mh) / len(gr["shots"])
                break
        else:
            groups.append({"h": mh, "shots": [k], "time": s["length"]})
    main = max(groups, key=lambda gr: gr["time"])
    out = []
    for k, s in enumerate(shots):
        mid = (s["f0"] + s["f1"]) // 2
        framed = frame_on_background(frames[mid])
        if framed and framed["kind"] in ("circle", "square", "pip", "card"):
            role = "framed"
        elif k in main["shots"]:
            role = "speaker"
        else:
            role = "insert"
        item = {"shot": s["id"], "start": s["start"], "end": s["end"], "length": s["length"], "role": role}
        if role == "framed":
            item["frame"] = framed
        out.append(item)
    return out


# ---------------------------------------------------------------- 5. effects

def colour_stats(frames: np.ndarray) -> dict[str, float]:
    f = frames.astype(np.float32) / 255.0
    luma = f[..., 0] * 0.299 + f[..., 1] * 0.587 + f[..., 2] * 0.114
    mx, mn = f.max(-1), f.min(-1)
    sat = np.where(mx > 1e-3, (mx - mn) / np.maximum(mx, 1e-3), 0)
    return {"brightness": round(float(luma.mean()), 4), "contrast": round(float(luma.std()), 4),
            "saturation": round(float(sat.mean()), 4), "warmth": round(float((f[..., 0] - f[..., 2]).mean()), 4)}


def vignette_ratio(g: np.ndarray) -> float:
    h, w = g.shape
    cy, cx = h // 3, w // 3
    centre = g[cy:h - cy, cx:w - cx].mean()
    ch, cw = max(1, h // 7), max(1, w // 7)
    corners = np.mean([g[:ch, :cw].mean(), g[:ch, -cw:].mean(), g[-ch:, :cw].mean(), g[-ch:, -cw:].mean()])
    return float(corners / max(centre, 1e-3))


def grain_level(rgb: np.ndarray) -> float:
    """Noise in flat areas (0-255 units) of a sharp still."""
    g = rgb.astype(np.float32).mean(-1)
    pad = np.pad(g, 1, mode="edge")
    blur = sum(pad[dy:dy + g.shape[0], dx:dx + g.shape[1]] for dy in range(3) for dx in range(3)) / 9
    resid = g - blur
    gy, gx = np.gradient(blur)
    flat = np.hypot(gx, gy) < np.quantile(np.hypot(gx, gy), 0.4)
    return float(resid[flat].std()) if flat.any() else 0.0


def measure_effects(video: Path | None, frames: np.ndarray, sig: dict[str, np.ndarray], shots: list[dict[str, Any]],
                    flashes: list[dict[str, Any]], fps: float, start: float = 0.0) -> dict[str, Any]:
    g = sig["gray"]
    n = len(g)
    per_shot = []
    for s in shots:
        sl = frames[s["f0"]:s["f1"] + 1:max(1, (s["f1"] - s["f0"]) // 6 or 1)]
        st = colour_stats(sl)
        st["shot"] = s["id"]
        st["vignette"] = round(float(np.mean([vignette_ratio(x) for x in gray(sl)])), 3)
        st["sharpness"] = round(float(np.mean([sharpness(x) for x in gray(sl)])), 6)
        # shake: frame-to-frame shifts that jitter around their smooth path
        dx, dy = [], []
        for i in range(s["f0"] + 1, s["f1"] + 1):
            x, y, _ = _shift(g[i - 1], g[i])
            dx.append(x)
            dy.append(y)
        if len(dx) >= 8:
            arr = np.hypot(np.array(dx), np.array(dy))
            flips = np.mean(np.diff(np.sign(np.array(dx))) != 0) if np.any(dx) else 0.0
            st["shake_px"] = round(float(arr.mean()), 3)
            st["shake_flips"] = round(float(flips), 3)
        # freeze: frames that do not change at all for 0.4 s or more
        # (a whole still shot, like a photo or a text card, is not a freeze)
        still_run, best = 0, 0
        dd = sig["d"][s["f0"] + 1:s["f1"] + 1]
        for v in dd:
            still_run = still_run + 1 if v < 0.0015 else 0
            best = max(best, still_run)
        moving = int((dd > 0.004).sum())
        st["freeze_s"] = round(best / fps, 2) if moving >= max(3, 0.2 * len(dd)) else 0.0
        per_shot.append(st)
    total = colour_stats(frames[:: max(1, n // 60)])
    found: list[dict[str, Any]] = []
    sats = [p["saturation"] for p in per_shot]
    if max(sats) < 0.07:
        found.append({"effect": "black_white", "where": "all"})
    else:
        for p in per_shot:
            if p["saturation"] < 0.05:
                found.append({"effect": "black_white", "where": f"shot {p['shot']}"})
    vig = [p["vignette"] for p in per_shot]
    long_shots = [p for p, s in zip(per_shot, shots) if s["length"] >= 0.5]
    if long_shots and np.mean([p["vignette"] < 0.72 for p in long_shots]) >= 0.7:
        found.append({"effect": "vignette", "strength": round(float(1 - np.median(vig)), 2), "confidence": "medium",
                      "note": "dark corners in most shots; a dark room or clothing can look the same — check by eye"})
    shaky = [p for p in per_shot if p.get("shake_px", 0) > 0.9 and p.get("shake_flips", 0) > 0.45]
    if shaky:
        found.append({"effect": "shake", "where": [f"shot {p['shot']}" for p in shaky],
                      "strength_px_at_1080": round(float(np.mean([p["shake_px"] for p in shaky]) * 1080 / WORK_W), 1)})
    for fl in flashes:
        found.append({"effect": "flash_frame", "at": round(fl["t"] + start, 3),
                      "kind": "white" if fl["luma_jump"] > 0 else "dark"})
    for p in per_shot:
        if p["freeze_s"] >= 0.4:
            found.append({"effect": "freeze_or_still", "where": f"shot {p['shot']}", "length_s": p["freeze_s"]})
    sharp = [p["sharpness"] for p in per_shot]
    med = float(np.median(sharp)) if sharp else 0.0
    for p in per_shot:
        if med > 0 and p["sharpness"] < 0.25 * med:
            found.append({"effect": "blurred_shot", "where": f"shot {p['shot']}"})
    rows = g.mean(2)
    top_bar = int(np.argmax(rows.mean(0) > 0.06)) if (rows.mean(0) > 0.06).any() else 0
    if top_bar >= g.shape[1] * 0.06 and rows[:, :top_bar].max() < 0.06:
        found.append({"effect": "letterbox", "bar": round(top_bar / g.shape[1], 3)})
    grain = None
    if video is not None and shots:
        lv = []
        for s in sorted(shots, key=lambda x: -x["length"])[:3]:
            try:
                lv.append(grain_level(still(video, start + (s["start"] + s["end"]) / 2)))
            except RefEditError:
                pass
        if lv:
            grain = round(float(np.median(lv)), 2)
            if grain > 3.2:
                found.append({"effect": "grain", "level": grain, "confidence": "low",
                              "note": "noise in flat areas; a dark, noisy camera picture looks the same"})
    return {"overall": total, "per_shot": per_shot, "grain_level": grain, "found": found}


# ---------------------------------------------------------------- the whole analysis

def analyse(video: Path, start: float = 0.0, duration: float | None = None, with_stills: bool = True) -> dict[str, Any]:
    frames, fps = read_frames(video, start, duration)
    return analyse_frames(frames, fps, video if with_stills else None, start)


def analyse_frames(frames: np.ndarray, fps: float, video: Path | None = None, start: float = 0.0) -> dict[str, Any]:
    sig = signals(frames)
    n = len(frames)
    duration = n / fps
    boundaries, flashes = find_boundaries(sig, fps)
    trans = [classify_transition(frames, sig, bd, fps) for bd in boundaries]
    cut_frames = [(bd["a"], bd["b"]) for bd in boundaries]
    for bd, tr in zip(boundaries, trans):        # a cut hidden in blurred frames: those frames belong to the transition
        bd["a"], bd["b"] = tr["frames"]
    shots = shots_from(boundaries, n, fps)
    zooms_cut = []
    for (ca, cb), tr in zip(cut_frames, trans):
        if tr["type"] == "cut":
            cz = cut_zoom(sig["gray"], sig, {"a": ca, "b": cb})
            if cz:
                cz["at"] = tr["at"]
                zooms_cut.append(cz)
                tr["same_scene"] = cz["kind"]
    zooms_in = []
    for s in shots:
        if s["length"] >= 0.6:
            sz = shot_zoom(sig["gray"], s, fps, {f["frame"] for f in flashes})
            for m in sz["moves"]:
                zooms_in.append({**m, "shot": s["id"]})
    cuts_roles = cutaways(frames, sig, shots, fps)
    fx = measure_effects(video, frames, sig, shots, flashes, fps, start)
    shift = (lambda t: round(t + start, 3)) if start else (lambda t: t)
    for s in shots:
        s["start"], s["end"] = shift(s["start"]), shift(s["end"])
    for tr in trans:
        tr["at"] = shift(tr["at"])
    for z in zooms_cut:
        z["at"] = shift(z["at"])
    for z in zooms_in:
        z["start"], z["end"] = shift(z["start"]), shift(z["end"])
    for c in cuts_roles:
        c["start"], c["end"] = shift(c["start"]), shift(c["end"])
    return {"version": 1, "source": {"name": video.name if video else None, "start": start, "duration": round(duration, 3),
                                     "fps": round(fps, 3), "frames": n},
            "shots": [{k: s[k] for k in ("id", "start", "end", "length")} for s in shots],
            "rhythm": rhythm(shots, duration), "transitions": trans,
            "zooms": {"at_cuts": zooms_cut, "inside_shots": zooms_in},
            "cutaways": cuts_roles, "effects": fx}


# ---------------------------------------------------------------- structured description

def _share(items: list[str]) -> dict[str, float]:
    if not items:
        return {}
    out: dict[str, float] = {}
    for x in items:
        out[x] = out.get(x, 0) + 1
    return {k: round(v / len(items), 3) for k, v in sorted(out.items(), key=lambda kv: -kv[1])}


def recipe(an: dict[str, Any]) -> dict[str, Any]:
    """What a person's video needs to look edited «like this»: numbers the planner uses, plus honest notes."""
    dur = an["source"]["duration"]
    r = an["rhythm"]
    trans = [t for t in an["transitions"] if t["type"] != "cut"]
    hard = [t for t in an["transitions"] if t["type"] == "cut"]
    types = [t["type"] for t in an["transitions"]]
    lens = {}
    for t in trans:
        lens.setdefault(t["type"], []).append(t["length_s"])
    notes: list[str] = []
    jz = [z for z in an["zooms"]["at_cuts"] if z["kind"].startswith("jump_zoom")]
    jc = [z for z in an["zooms"]["at_cuts"] if z["kind"] == "jump_cut"]
    moves = an["zooms"]["inside_shots"]
    push = [m for m in moves if not m["drift"]]
    drift = [m for m in moves if m["drift"]]
    levels = sorted({round(z["factor"], 2) for z in jz if z["factor"] > 1}
                    | {round(1 / z["factor"], 2) for z in jz if z["factor"] < 1})
    roles = an["cutaways"]
    inserts = [c for c in roles if c["role"] == "insert"]
    framed = [c for c in roles if c["role"] == "framed"]
    fx = an["effects"]
    for t in trans:
        if t["type"] in TRANSITION_NOTE:
            notes.append(TRANSITION_NOTE[t["type"]])
    for f in fx["found"]:
        if f["effect"] in ("shake", "freeze_or_still", "letterbox", "blurred_shot"):
            notes.append(f"{f['effect']}: seen in the reference, the studio does not render it")
    zoom_step = len(jz) >= max(1, len(push))
    return {
        "version": 1, "from": an["source"],
        "rhythm": {"avg_shot_s": r["avg_shot_s"], "median_shot_s": r["median_shot_s"], "cuts_per_10s": r["cuts_per_10s"],
                   "pace": r["pace"], "shots_in_first_3s": r["shots_in_first_3s"],
                   "changes_per_10s": round(10 * (len(an["transitions"]) + len(push) + len(drift)) / max(dur, 1e-6), 2)},
        "transitions": {"share": _share(types), "hard_cut_share": round(len(hard) / max(1, len(types)), 3),
                        "length_s": {k: round(float(np.median(v)), 3) for k, v in lens.items()},
                        "studio": {k: TRANSITION_MAP[k] for k in lens if k in TRANSITION_MAP}},
        "zooms": {"style": "none" if not jz and not push else "step" if zoom_step else "smooth",
                  "jump_zooms_per_10s": round(10 * len(jz) / max(dur, 1e-6), 2),
                  "jump_cuts_per_10s": round(10 * len(jc) / max(dur, 1e-6), 2),
                  "levels": levels[:3],
                  "smooth_moves_per_10s": round(10 * len(push) / max(dur, 1e-6), 2),
                  "smooth_factor": round(float(np.median([m["factor"] if m["factor"] > 1 else 1 / m["factor"] for m in push])), 3) if push else None,
                  "smooth_length_s": round(float(np.median([m["length_s"] for m in push])), 2) if push else None,
                  "smooth_easing": _share([m["easing"] for m in push]),
                  "drift": bool(drift) and len(drift) >= 0.5 * max(1, len([s for s in an["shots"] if s["length"] >= 2])),
                  "drift_factor": round(float(np.median([m["factor"] for m in drift])), 3) if drift else None},
        "cutaways": {"insert_share_of_time": round(sum(c["length"] for c in inserts) / max(dur, 1e-6), 3),
                     "inserts_per_10s": round(10 * len(inserts) / max(dur, 1e-6), 2),
                     "insert_length_s": round(float(np.median([c["length"] for c in inserts])), 2) if inserts else None,
                     "framed": [{"kind": c["frame"]["kind"], "background": c["frame"]["background"], "length": c["length"]}
                                for c in framed]},
        "look": {**{k: fx["overall"][k] for k in ("brightness", "contrast", "saturation", "warmth")},
                 "black_white": any(f["effect"] == "black_white" and f["where"] == "all" for f in fx["found"]),
                 "vignette": next((f["strength"] for f in fx["found"] if f["effect"] == "vignette"), 0.0),
                 "grain": next((f["level"] for f in fx["found"] if f["effect"] == "grain"), 0.0),
                 "flash_frames": len([f for f in fx["found"] if f["effect"] == "flash_frame"])},
        "not_reproduced": sorted(set(notes)),
    }


def describe(rc: dict[str, Any]) -> list[str]:
    """Short lines for the chat (Claude retells them in plain Ukrainian)."""
    r, t, z, c, lk = rc["rhythm"], rc["transitions"], rc["zooms"], rc["cutaways"], rc["look"]
    lines = [f"Rhythm: {r['pace']}, average shot {r['avg_shot_s']} s (median {r['median_shot_s']} s), "
             f"{r['cuts_per_10s']} cuts per 10 s, {r['shots_in_first_3s']} shots in the first 3 s"]
    soft = {k: v for k, v in t["share"].items() if k != "cut"}
    lines.append("Transitions: " + (", ".join(f"{k} {round(v * 100)}% ({t['length_s'].get(k, 0)} s)" for k, v in soft.items())
                                    if soft else "hard cuts only") + f"; hard cuts {round(t['hard_cut_share'] * 100)}%")
    zl = [f"style {z['style']}"]
    if z["jump_zooms_per_10s"]:
        zl.append(f"{z['jump_zooms_per_10s']} punch-ins by a cut per 10 s, levels {z['levels']}")
    if z["smooth_moves_per_10s"]:
        zl.append(f"{z['smooth_moves_per_10s']} smooth zooms per 10 s ×{z['smooth_factor']} over {z['smooth_length_s']} s")
    if z["drift"]:
        zl.append(f"slow drift ×{z['drift_factor']} through shots")
    lines.append("Zooms: " + ", ".join(zl))
    cl = [f"inserts {round(c['insert_share_of_time'] * 100)}% of the time"]
    if c["inserts_per_10s"]:
        cl.append(f"{c['inserts_per_10s']} per 10 s, {c['insert_length_s']} s each")
    if c["framed"]:
        cl.append("framed: " + ", ".join(f"{f['kind']} on {f['background']}" for f in c["framed"]))
    lines.append("Cutaways: " + ", ".join(cl))
    fx = [f"brightness {lk['brightness']}, contrast {lk['contrast']}, saturation {lk['saturation']}, warmth {lk['warmth']}"]
    for key in ("black_white",):
        if lk[key]:
            fx.append("black & white")
    if lk["vignette"]:
        fx.append(f"vignette {lk['vignette']}")
    if lk["grain"]:
        fx.append(f"grain {lk['grain']}")
    if lk["flash_frames"]:
        fx.append(f"{lk['flash_frames']} flash frames")
    lines.append("Effects: " + ", ".join(fx))
    if rc["not_reproduced"]:
        lines.append("Not reproduced: " + "; ".join(rc["not_reproduced"]))
    return lines


# ---------------------------------------------------------------- event sheet (check by eye)

def event_sheet(frames: np.ndarray, an: dict[str, Any], out: Path, scale: int = 2, limit: int = 24) -> Path | None:
    """One row per event: frames before, during and after, with a label. Frames are the analysis frames."""
    fps = an["source"]["fps"]
    st = an["source"]["start"]
    n = len(frames)
    rows: list[tuple[str, list[int]]] = []
    for tr in an["transitions"]:
        a, b = tr["frames"]
        label = f"{tr['at']:.2f}s {tr['type']}" + (f" ({tr['same_scene']})" if tr.get("same_scene") else "")
        rows.append((label, [max(0, a - 2), a, (a + b) // 2 if b - a > 1 else b, b, min(n - 1, b + 2)]))
    for m in an["zooms"]["inside_shots"]:
        fa, fb = int(round((m["start"] - st) * fps)), int(round((m["end"] - st) * fps))
        rows.append((f"{m['start']:.2f}s {m['kind']} x{m['factor']}", [fa, (2 * fa + fb) // 3, (fa + 2 * fb) // 3, fb]))
    for c in an["cutaways"]:
        if c["role"] != "speaker":
            f0 = int(round((c["start"] - st) * fps))
            f1 = int(round((c["end"] - st) * fps)) - 1
            rows.append((f"{c['start']:.2f}s {c['role']}" + (f" {c['frame']['kind']}" if c.get("frame") else ""),
                         [max(0, f0 - 1), f0, (f0 + f1) // 2, min(n - 1, f1)]))
    if not rows:
        return None
    rows.sort(key=lambda r: float(r[0].split("s")[0]))
    rows = rows[:limit]
    h, w = frames.shape[1] * scale, frames.shape[2] * scale
    cols = max(len(r[1]) for r in rows)
    label_w = 230
    sheet = Image.new("RGB", (label_w + cols * (w + 4), len(rows) * (h + 4)), (255, 255, 255))
    draw = ImageDraw.Draw(sheet)
    for ri, (label, idx) in enumerate(rows):
        y = ri * (h + 4)
        draw.text((6, y + h // 2 - 6), label, fill=(0, 0, 0))
        for ci, k in enumerate(idx):
            k = min(max(0, k), n - 1)
            sheet.paste(Image.fromarray(frames[k]).resize((w, h), Image.NEAREST), (label_w + ci * (w + 4), y))
    out.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out)
    return out


# ---------------------------------------------------------------- reproduce on the person's timeline

GRADE_STRENGTH = 0.5          # the reference colour also depends on its content: move only half-way toward it
GRADE_LIMIT = 0.2             # brightness/contrast/saturation stay within 1 ± this


def match_look(target: dict[str, Any], own: dict[str, float]) -> dict[str, Any]:
    """look.* values that move the person's picture part of the way toward the reference picture (gentle, clamped):
    a reference is brighter or more colourful partly because of what is in it, not only because of its grade."""
    k, lim = GRADE_STRENGTH, GRADE_LIMIT

    def soft(ratio: float) -> float:
        return min(1 + lim, max(1 - lim, 1 + (ratio - 1) * k))

    c = soft(target["contrast"] / max(own["contrast"], 1e-3))
    # contrast pivots at mid-grey: mean' = (mean*b - 0.5)*c + 0.5  →  b for the target mean
    b = soft(((target["brightness"] - 0.5) / c + 0.5) / max(own["brightness"], 1e-3))
    sat = 0.0 if target.get("black_white") else soft(target["saturation"] / max(own["saturation"], 1e-3))
    warm = min(0.5, max(-0.5, (target["warmth"] - own["warmth"]) * 6 * k))
    out = {"brightness": round(b, 2), "contrast": round(c, 2), "saturation": round(sat, 2), "warmth": round(warm, 2)}
    if target.get("vignette"):
        out["vignette"] = round(min(1.0, max(0.0, target["vignette"] * 2)), 2)
    if target.get("grain"):
        out["grain"] = round(min(1.0, max(0.0, (target["grain"] - 2.0) / 6)), 2)
    return {k_: v for k_, v in out.items() if not (k_ in ("brightness", "contrast", "saturation") and abs(v - 1) < 0.03)
            and not (k_ == "warmth" and abs(v) < 0.05)}


def _pick_times(candidates: list[float], every: float, lo: float, hi: float,
                fallback: list[float] | None = None) -> list[float]:
    """Moments spaced about `every` seconds apart, each one a real candidate (a cut or a phrase end); when no
    candidate fits the window, a `fallback` moment (a gap between two words) is used."""
    cand = sorted(c for c in candidates if lo <= c <= hi)
    back = sorted(c for c in (fallback or []) if lo <= c <= hi)
    chosen, last = [], lo - 0.6 * every
    while True:
        lo_w, hi_w = last + 0.6 * every, last + 1.6 * every
        window = [c for c in cand if lo_w <= c <= hi_w] or [c for c in back if lo_w <= c <= hi_w]
        if not window:
            later = [c for c in cand + back if c > hi_w]
            if not later:
                break
            nxt = min(later)
        else:
            nxt = min(window, key=lambda c: abs(c - (last + every)))
        chosen.append(round(nxt, 3))
        last = nxt
    return chosen


def _allocate(kinds: dict[str, float], count: int) -> list[str]:
    """Spread `count` slots over kinds by their shares, interleaved (largest remainder, deterministic)."""
    if count <= 0 or not kinds:
        return []
    total = sum(kinds.values())
    acc = {k: 0.0 for k in kinds}
    out = []
    for _ in range(count):
        for k in kinds:
            acc[k] += kinds[k] / total
        k = max(acc, key=lambda x: acc[x])
        acc[k] -= 1
        out.append(k)
    return out


def plan_from_recipe(rc: dict[str, Any], *, output_duration: float, cut_points: list[float], phrase_ends: list[float],
                     to_source: Callable[[float], float], own_look: dict[str, float] | None,
                     interrupts_allowed: Callable[[float, float], bool], word_gaps: list[float] | None = None,
                     fps: int = 30) -> dict[str, Any]:
    """Plan additions (transitions, zoom_events, effects, look) + insert slots the person fills with their own files.

    Times: transitions/effects/slots on the final timeline, zoom_events on the source timeline (like the editor)."""
    r, tz, cw = rc["rhythm"], rc["zooms"], rc["cutaways"]
    every = max(0.8, min(8.0, float(r["avg_shot_s"])))
    edge = 1.0
    candidates = sorted(set([round(c, 3) for c in cut_points] + [round(p, 3) for p in phrase_ends]))
    moments = _pick_times(candidates, every, edge, output_duration - edge, word_gaps)
    # what happens at each moment, in the reference's proportions
    shares: dict[str, float] = {}
    soft = {k: v for k, v in rc["transitions"]["share"].items() if k not in ("cut",) and k in TRANSITION_MAP}
    soft_total = sum(soft.values())
    if soft_total:
        shares["transition"] = soft_total
    if tz["jump_zooms_per_10s"] or tz["jump_cuts_per_10s"]:
        shares["zoom"] = (tz["jump_zooms_per_10s"] + tz["jump_cuts_per_10s"]) / 10 * every
    if tz["smooth_moves_per_10s"]:
        shares["zoom"] = shares.get("zoom", 0) + tz["smooth_moves_per_10s"] / 10 * every
    if cw["inserts_per_10s"]:
        shares["insert"] = cw["inserts_per_10s"] / 10 * every
    if cw["framed"]:
        shares["framed"] = len(cw["framed"]) / max(1.0, rc["from"]["duration"]) * every
    if not shares:
        shares["zoom"] = 1.0
    kinds = _allocate(shares, len(moments))
    trans_kinds = _allocate(soft, max(1, kinds.count("transition"))) if soft else []
    levels = tz["levels"] or ([round(tz["smooth_factor"], 2)] if tz["smooth_factor"] else [1.12])
    levels = [min(1.25, max(1.03, x)) for x in levels]
    transitions_out, zooms, effects_out, slots, skipped = [], [], [], [], []
    last_tr = -10.0
    level_i = 0
    zoom_runs: list[list[float]] = []   # [start_out, end_out, zoom] for step zooms
    framed = list(cw["framed"])
    for t, kind in zip(moments, kinds):
        on_cut = min(cut_points, key=lambda c: abs(c - t)) if cut_points else None
        on_cut = on_cut if on_cut is not None and abs(on_cut - t) <= 0.3 else None
        if kind == "transition" and on_cut is not None and on_cut - last_tr >= 1.0 and trans_kinds:
            tk = trans_kinds.pop(0)
            item = {"type": TRANSITION_MAP[tk], "at": round(on_cut, 3)}
            length = rc["transitions"]["length_s"].get(tk)
            if length:
                item["duration"] = round(min(1.2, max(0.16, length)), 3)
            transitions_out.append(item)
            last_tr = on_cut
            continue
        if kind == "transition":
            kind = "zoom"        # no cut here: the change is made by a zoom step instead
        if kind == "insert":
            length = min(4.0, max(0.8, cw["insert_length_s"] or every))
            end = min(output_duration - 0.2, t + length)
            if end - t >= 0.5:
                slots.append({"start": round(t, 3), "end": round(end, 3), "mode": "full",
                              "why": "insert (B-roll) in the reference rhythm: the person's own photo or video goes here"})
                continue
            kind = "zoom"
        if kind == "framed" and framed:
            fr = framed.pop(0)
            if fr["kind"] in ("circle", "square"):
                length = min(6.0, max(1.0, fr["length"]))
                end = min(output_duration - 0.2, t + length)
                if end - t >= 1.0 and interrupts_allowed(t, end):
                    effects_out.append({"type": fr["kind"], "start": round(t, 3), "end": round(end, 3),
                                        "color": fr["background"]})
                    continue
                skipped.append(f"{fr['kind']} at {t:.2f}s: no cut-free stretch long enough, made a zoom instead")
            else:
                length = min(4.0, max(0.8, fr["length"]))
                end = min(output_duration - 0.2, t + length)
                slots.append({"start": round(t, 3), "end": round(end, 3), "mode": "pip" if fr["kind"] == "pip" else "card",
                              "why": f"{fr['kind']} picture over the speaker in the reference: the person's own picture goes here"})
                continue
            kind = "zoom"
        # zoom: from this moment to the next one the picture is punched in (the measured levels in turn), or a
        # smooth push of the measured size
        nxt = next((m for m in moments if m > t + 1e-6), output_duration)
        if tz["style"] != "smooth" or not tz["smooth_factor"]:
            zoom_runs.append([t, nxt, levels[level_i % len(levels)]])
            level_i += 1
        else:
            end = min(output_duration - 0.2, nxt)
            zoom_runs.append([t, end, min(1.25, tz["smooth_factor"])])
    ramp = 0.0 if tz["style"] != "smooth" else max(0.15, min(1.2, (tz["smooth_length_s"] or 0.35)))
    for a, b, z in zoom_runs:
        if b - a < 0.3:
            continue
        sa, sb = to_source(a), to_source(b)
        if sb - sa < 0.3:
            continue
        ev = {"start": round(sa, 3), "end": round(sb, 3), "zoom": round(z, 3)}
        if tz["style"] == "smooth":
            ev["ramp"] = round(ramp, 2)
        zooms.append(ev)
    if tz.get("drift") and tz.get("drift_factor"):
        skipped.append("slow drift through every shot: not added automatically (it fights the zoom steps); "
                       "ask the person if they want it")
    look_out: dict[str, Any] = {"smooth_zoom": tz["style"] == "smooth"}
    if own_look:
        look_out.update(match_look(rc["look"], own_look))
    if rc["look"].get("flash_frames"):
        skipped.append(f"{rc['look']['flash_frames']} single flash frames: use the «flash» transition on a cut if wanted")
    return {"transitions": transitions_out, "zoom_events": zooms, "effects": effects_out, "insert_slots": slots,
            "look": look_out, "moments": moments, "every_s": round(every, 2), "skipped": skipped}
