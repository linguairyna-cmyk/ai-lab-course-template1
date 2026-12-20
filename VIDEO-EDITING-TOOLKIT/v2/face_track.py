"""REEL AI STUDIO V2 — frame-by-frame face tracking.

`v2_toolkit.py face-track` runs the YuNet face detector (the same pinned model as the Motion Effects face check,
scripts/face_detect.py: MIT licence, ~0.2 MB, downloaded by `motion_effects.py face-setup`) on every frame of the
take (or every frame at --fps), follows one speaker from frame to frame, fills short gaps and smooths the path so the
camera does not shake. The result is `face-track.json`. Given to `render --face-track`, it is used for:

  * zooms that stay on the face: every punch-in, smooth zoom and transition zoom scales about the speaker's face
    (frame by frame), not about the middle of the picture, so a zoom never cuts off the head;
  * reframing: a horizontal (or square) take is cropped to 9:16 around the speaker, and the crop follows them;
  * face-aware placement: subtitles and text effects are kept off the face using the tracked face of every frame
    in their window instead of a few sampled frames.

Coordinates in the file are in the "scaled" picture: the take scaled to cover 1080x1920 (as the renderer does)
before the 9:16 crop. For a vertical take that is the 1080x1920 canvas itself.

What it does NOT do: recognise who the person is, follow more than one speaker, re-frame between two people, judge
whether the shot looks good, or work without the model (then `face-track` stops with a clear message and the reel
is rendered as before: zooms about the centre, centre crop). The renderer never downloads anything.
"""
from __future__ import annotations

import json
import math
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Iterable

TOOLKIT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOLKIT / "scripts"))

W, H = 1080, 1920
VERSION = 1
DETECT_SCALE = 0.5          # detection runs on the scaled picture at half size
SCORE = 0.7
MAX_GAP = 1.0               # seconds without a face that are interpolated; longer gaps hold the last position
SMOOTH_SIGMA = 0.18         # seconds: Gaussian smoothing of the path (zero lag: both directions)
DEADZONE = 0.035            # share of the canvas width: the camera ignores smaller moves of the face
KEY_STEP = 0.2              # seconds between keyframes in the FFmpeg expressions
ANCHOR_Y = 0.40             # reframe: where the face centre goes vertically when the picture is taller than 9:16


class TrackError(RuntimeError):
    pass


# ---------------------------------------------------------------------------- geometry (pure, unit-tested)

def even(v: float) -> int:
    return int(math.ceil(v / 2.0) * 2)


def scaled_size(src_w: int, src_h: int) -> tuple[int, int]:
    """Size after scale=1080:1920:force_original_aspect_ratio=increase (the renderer's first step)."""
    if src_w <= 0 or src_h <= 0:
        raise TrackError("source size must be positive")
    s = max(W / src_w, H / src_h)
    return max(W, int(round(src_w * s))), max(H, int(round(src_h * s)))


def iou(a: dict[str, float], b: dict[str, float]) -> float:
    x0, y0 = max(a["x"], b["x"]), max(a["y"], b["y"])
    x1, y1 = min(a["x"] + a["w"], b["x"] + b["w"]), min(a["y"] + a["h"], b["y"] + b["h"])
    inter = max(0.0, x1 - x0) * max(0.0, y1 - y0)
    union = a["w"] * a["h"] + b["w"] * b["h"] - inter
    return inter / union if union > 0 else 0.0


def centre(b: dict[str, float]) -> tuple[float, float]:
    return b["x"] + b["w"] / 2, b["y"] + b["h"] / 2


def pick(boxes: list[dict[str, float]], prev: dict[str, float] | None) -> dict[str, float] | None:
    """The speaker in this frame: the box that continues the previous one, else the largest."""
    if not boxes:
        return None
    if prev is None:
        return max(boxes, key=lambda b: b["w"] * b["h"])
    pcx, pcy = centre(prev)

    def cost(b: dict[str, float]) -> float:
        cx, cy = centre(b)
        dist = math.hypot(cx - pcx, cy - pcy) / max(prev["w"], 1.0)
        size = abs(math.log(max(b["w"], 1.0) / max(prev["w"], 1.0)))
        return dist + size - iou(b, prev)

    best = min(boxes, key=cost)
    # a far, much smaller face (a poster, a person behind) does not steal the track
    if cost(best) > 3.0 and best["w"] < prev["w"] * 0.6:
        return None
    return best


def fill_gaps(found: list[dict[str, float] | None], fps: float) -> list[dict[str, float] | None]:
    """Interpolate gaps up to MAX_GAP; hold the nearest face over longer gaps and at the ends."""
    n = len(found)
    out = list(found)
    known = [i for i, b in enumerate(found) if b is not None]
    if not known:
        return out
    for i in range(known[0]):
        out[i] = dict(found[known[0]])
    for i in range(known[-1] + 1, n):
        out[i] = dict(found[known[-1]])
    for a, b in zip(known, known[1:]):
        if b - a <= 1:
            continue
        fa, fb = found[a], found[b]
        interpolate = (b - a) / fps <= MAX_GAP
        for i in range(a + 1, b):
            if interpolate:
                u = (i - a) / (b - a)
                out[i] = {k: fa[k] + (fb[k] - fa[k]) * u for k in ("x", "y", "w", "h")}
            else:
                out[i] = dict(fa)
    return out


def gaussian(values: list[float], sigma_frames: float) -> list[float]:
    if sigma_frames < 0.5 or len(values) < 3:
        return list(values)
    radius = int(math.ceil(sigma_frames * 3))
    weights = [math.exp(-0.5 * (k / sigma_frames) ** 2) for k in range(-radius, radius + 1)]
    n = len(values)
    out = []
    for i in range(n):
        acc = norm = 0.0
        for k, w in zip(range(-radius, radius + 1), weights):
            j = min(n - 1, max(0, i + k))
            acc += values[j] * w
            norm += w
        out.append(acc / norm)
    return out


def deadzone(values: list[float], zone: float) -> list[float]:
    """The camera holds still until the face leaves a small zone around where the camera points."""
    if not values:
        return []
    cam = values[0]
    out = []
    for v in values:
        if v - cam > zone:
            cam = v - zone
        elif cam - v > zone:
            cam = v + zone
        out.append(cam)
    return out


def smooth_path(values: list[float], fps: float, zone: float) -> list[float]:
    sigma = SMOOTH_SIGMA * fps
    return gaussian(deadzone(gaussian(values, sigma), zone), sigma)


def crop_offset(face_c: float, scaled: int, size: int, anchor: float) -> float:
    """Left/top edge of the 9:16 window that puts the face at `anchor` of the window, kept inside the picture."""
    return min(max(face_c - size * anchor, 0.0), float(scaled - size))


def keyframes(times: list[float], values: list[float], step: float = KEY_STEP) -> list[tuple[float, float]]:
    """Thin a dense path to keyframes about `step` apart (first and last kept)."""
    if not times:
        return []
    keys = [(times[0], values[0])]
    for t, v in zip(times, values):
        if t - keys[-1][0] >= step - 1e-9:
            keys.append((t, v))
    if keys[-1][0] != times[-1]:
        keys.append((times[-1], values[-1]))
    return keys


def piecewise_expr(keys: list[tuple[float, float]], var: str) -> str:
    """Linear interpolation through keyframes as one flat FFmpeg expression in `var`:
    v0 + sum(slope_i * clip(var - t_i, 0, t_{i+1} - t_i)). Holds the first/last value outside the keys."""
    if not keys:
        raise TrackError("no keyframes")
    terms = [f"{keys[0][1]:.2f}"]
    for (t0, v0), (t1, v1) in zip(keys, keys[1:]):
        d = t1 - t0
        if d <= 1e-6 or abs(v1 - v0) < 0.01:
            continue
        terms.append(f"{(v1 - v0) / d:.4f}*clip({var}-{t0:.3f},0,{d:.3f})")
    return "+".join(terms).replace("+-", "-")


def eval_piecewise(keys: list[tuple[float, float]], t: float) -> float:
    """Python twin of piecewise_expr (tests and placement)."""
    if t <= keys[0][0]:
        return keys[0][1]
    for (t0, v0), (t1, v1) in zip(keys, keys[1:]):
        if t <= t1:
            return v0 if t1 - t0 <= 1e-6 else v0 + (v1 - v0) * (t - t0) / (t1 - t0)
    return keys[-1][1]


# ---------------------------------------------------------------------------- the track file

def load(path: Path, source: Path | None = None) -> dict[str, Any]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if data.get("version") != VERSION or not data.get("frames"):
        raise TrackError(f"{path} is not a face-track.json (version {VERSION}) made by `v2_toolkit.py face-track`")
    if source is not None and data.get("source_size") and data.get("source_name") and data["source_name"] != Path(source).name:
        raise TrackError(f"{path} was made for {data['source_name']}, not {Path(source).name}: run face-track for this take")
    if data.get("status") != "ok":
        raise TrackError(f"{path}: no face was found in this take ({data.get('status')}); render without --face-track")
    return data


class Track:
    """A loaded face track with the renderer's views of it."""

    def __init__(self, data: dict[str, Any]):
        self.data = data
        self.sw, self.sh = data["scaled_size"]
        frames = data["frames"]
        self.t = [f["t"] for f in frames]
        self.cx = [f["cx"] for f in frames]
        self.cy = [f["cy"] for f in frames]
        self.fw = [f["w"] for f in frames]
        self.fh = [f["h"] for f in frames]
        self.reframe = self.sw > W + 1 or self.sh > H + 1

    # the 9:16 window inside the scaled picture
    def crop_x(self, i: int) -> float:
        return crop_offset(self.cx[i], self.sw, W, 0.5)

    def crop_y(self, i: int) -> float:
        return crop_offset(self.cy[i], self.sh, H, ANCHOR_Y)

    def crop_exprs(self, var: str) -> tuple[str, str]:
        """crop x/y expressions (source time in `var`) for the per-take crop to 9:16."""
        n = range(len(self.t))
        kx = keyframes(self.t, [self.crop_x(i) for i in n])
        ky = keyframes(self.t, [self.crop_y(i) for i in n])
        return piecewise_expr(kx, var), piecewise_expr(ky, var)

    def segment_exprs(self, a: float, b: float, var: str) -> dict[str, str]:
        """Expressions for one kept piece of the take [a, b] (source seconds) in `var` (source time):
        crop_x/crop_y = the 9:16 window, face_x/face_y = the face centre on the canvas after that crop."""
        idx = [i for i in range(self.index_at(max(0.0, a - 0.3)), len(self.t)) if self.t[i] <= b + 0.3] \
            or [self.index_at(a)]
        times = [self.t[i] for i in idx]
        cols = {"crop_x": [self.crop_x(i) for i in idx], "crop_y": [self.crop_y(i) for i in idx],
                "face_x": [self.canvas_centre(i)[0] for i in idx], "face_y": [self.canvas_centre(i)[1] for i in idx]}
        return {k: piecewise_expr(keyframes(times, v), var) for k, v in cols.items()}

    def canvas_centre(self, i: int) -> tuple[float, float]:
        return self.cx[i] - self.crop_x(i), self.cy[i] - self.crop_y(i)

    def index_at(self, t: float) -> int:
        lo, hi = 0, len(self.t) - 1
        while lo < hi:
            mid = (lo + hi) // 2
            if self.t[mid] < t:
                lo = mid + 1
            else:
                hi = mid
        return lo

    def canvas_box(self, i: int) -> dict[str, float]:
        x, y = self.canvas_centre(i)
        return {"x": x - self.fw[i] / 2, "y": y - self.fh[i] / 2, "w": self.fw[i], "h": self.fh[i]}

    def anchor_keys(self, timeline: list[dict[str, float]]) -> tuple[list[tuple[float, float]], list[tuple[float, float]]]:
        """Face centre on the 1080x1920 canvas over OUTPUT time (after the cuts), as keyframes."""
        kx: list[tuple[float, float]] = []
        ky: list[tuple[float, float]] = []
        out0 = 0.0
        for seg in timeline:
            a, b = float(seg["start"]), float(seg["end"])
            idx = [i for i in range(self.index_at(a), len(self.t)) if self.t[i] <= b] or [self.index_at(a)]
            times = [out0 + max(0.0, self.t[i] - a) for i in idx]
            xs, ys = zip(*(self.canvas_centre(i) for i in idx))
            for keys, vals in ((kx, xs), (ky, ys)):
                part = keyframes(times, list(vals))
                if keys and part and part[0][0] <= keys[-1][0] + 1e-3:   # the hard cut: jump in one frame
                    part[0] = (keys[-1][0] + 0.001, part[0][1])
                keys.extend(part)
            out0 += b - a
        return kx, ky

    def zoom_anchor(self, timeline: list[dict[str, float]]) -> tuple[str, str]:
        kx, ky = self.anchor_keys(timeline)
        return piecewise_expr(kx, "t"), piecewise_expr(ky, "t")

    def sampler(self) -> Callable[..., dict[str, Any]]:
        """Drop-in for face_detect.sample_faces: tracked face boxes (canvas) in a source window, every frame."""
        def sample(_source: Any, start: float, end: float, _samples: int = 0) -> dict[str, Any]:
            idx = [i for i in range(self.index_at(start), len(self.t)) if self.t[i] <= end]
            idx = [i for i in idx if self.data["frames"][i].get("found")]
            if not idx:
                return {"status": "no_face_found", "faces": [], "samples": 0}
            return {"status": "ok", "faces": [self.canvas_box(i) for i in idx], "samples": len(idx),
                    "frames_with_face": len(idx), "model": "face-track.json (every frame)"}
        return sample


# ---------------------------------------------------------------------------- running the detector

def probe(source: Path) -> dict[str, Any]:
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=width,height,r_frame_rate:stream_side_data=rotation:format=duration",
                          "-of", "json", str(source)], capture_output=True, text=True)
    if out.returncode:
        raise TrackError(f"ffprobe could not read {source}: {out.stderr.strip()}")
    info = json.loads(out.stdout)
    st = info["streams"][0]
    w, h = int(st["width"]), int(st["height"])
    rot = 0
    for side in st.get("side_data_list", []) or []:
        rot = int(side.get("rotation", 0) or 0)
    if abs(rot) in (90, 270):
        w, h = h, w
    num, den = (st.get("r_frame_rate") or "30/1").split("/")
    fps = float(num) / float(den or 1) if float(den or 1) else 30.0
    return {"width": w, "height": h, "fps": fps, "duration": float(info["format"]["duration"])}


def frames_of(source: Path, size: tuple[int, int], fps: float) -> Iterable[Any]:
    import numpy as np
    w, h = size
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(source), "-an",
           "-vf", f"fps={fps:.4f},scale={w}:{h}", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE)
    frame_bytes = w * h * 3
    try:
        while True:
            buf = proc.stdout.read(frame_bytes)
            if len(buf) < frame_bytes:
                break
            yield np.frombuffer(buf, dtype=np.uint8).reshape(h, w, 3)
    finally:
        proc.stdout.close()
        proc.wait()


def detector(size: tuple[int, int]):
    try:
        import cv2
    except ImportError as exc:
        raise TrackError("Face tracking needs opencv-python-headless (VIDEO-EDITING-TOOLKIT/requirements-matte.txt; "
                         "setup_cloud_environment.sh installs it)") from exc
    import face_detect as fd
    try:
        path = fd.ensure_model(download=False)
    except fd.FaceDetectionUnavailable as exc:
        raise TrackError(str(exc)) from exc
    return cv2.FaceDetectorYN.create(str(path), "", size, SCORE, 0.3, 50)


def track(source: Path, fps: float | None = None, progress: Callable[[float], None] | None = None,
          detect: Callable[[Any], list[dict[str, float]]] | None = None) -> dict[str, Any]:
    """Run the detector on every frame and return the face-track document."""
    info = probe(source)
    sw, sh = scaled_size(info["width"], info["height"])
    dw, dh = even(sw * DETECT_SCALE), even(sh * DETECT_SCALE)
    rate = min(float(fps or info["fps"] or 30.0), 60.0)
    if detect is None:
        det = detector((dw, dh))

        def detect(frame):
            _, faces = det.detect(frame)
            boxes = []
            for row in (faces if faces is not None else []):
                x, y, w, h, score = (float(row[0]) / DETECT_SCALE, float(row[1]) / DETECT_SCALE,
                                     float(row[2]) / DETECT_SCALE, float(row[3]) / DETECT_SCALE, float(row[-1]))
                if w >= W * 0.04:
                    boxes.append({"x": x, "y": y, "w": w, "h": h, "score": score})
            return boxes
    raw: list[dict[str, float] | None] = []
    prev = None
    total = max(1, int(info["duration"] * rate))
    for n, frame in enumerate(frames_of(source, (dw, dh), rate)):
        box = pick(detect(frame), prev)
        if box is not None:
            prev = box
        raw.append(box)
        if progress and n % 30 == 0:
            progress(min(1.0, n / total))
    found = sum(1 for b in raw if b is not None)
    doc: dict[str, Any] = {"version": VERSION, "source_name": source.name,
                           "source_size": [info["width"], info["height"]], "scaled_size": [sw, sh],
                           "fps": round(rate, 4), "frame_count": len(raw), "frames_with_face": found,
                           "model": "YuNet face detection (ONNX, 2023mar), every frame",
                           "status": "ok" if found else "no_face_found", "frames": []}
    if not found:
        return doc
    filled = fill_gaps(raw, rate)
    zone = DEADZONE * W
    cx = smooth_path([b["x"] + b["w"] / 2 for b in filled], rate, zone)
    cy = smooth_path([b["y"] + b["h"] / 2 for b in filled], rate, zone)
    fw = gaussian([b["w"] for b in filled], SMOOTH_SIGMA * rate * 2)
    fh = gaussian([b["h"] for b in filled], SMOOTH_SIGMA * rate * 2)
    doc["frames"] = [{"t": round(i / rate, 4), "cx": round(cx[i], 1), "cy": round(cy[i], 1),
                      "w": round(fw[i], 1), "h": round(fh[i], 1), "found": raw[i] is not None}
                     for i in range(len(raw))]
    doc["reframe"] = sw > W + 1 or sh > H + 1
    doc["coverage"] = round(found / max(1, len(raw)), 3)
    return doc


def qa_sheet(source: Path, data: dict[str, Any], output: Path, tiles: int = 9) -> dict[str, Any]:
    """Contact sheet of the 9:16 result: tracked face (green) inside the reframed picture, at evenly spaced moments."""
    import cv2
    import numpy as np
    tr = Track(data)
    picks = [int(round(k * (len(tr.t) - 1) / max(1, tiles - 1))) for k in range(tiles)]
    images = []
    for i in picks:
        t = tr.t[i]
        cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", f"{t:.3f}", "-i", str(source), "-frames:v", "1",
               "-vf", f"scale={tr.sw}:{tr.sh},crop={W}:{H}:{tr.crop_x(i):.0f}:{tr.crop_y(i):.0f}",
               "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
        buf = subprocess.run(cmd, capture_output=True).stdout
        if len(buf) < W * H * 3:
            continue
        img = np.frombuffer(buf[:W * H * 3], dtype=np.uint8).reshape(H, W, 3).copy()
        b = tr.canvas_box(i)
        colour = (80, 220, 80) if data["frames"][i].get("found") else (40, 160, 255)
        cv2.rectangle(img, (int(b["x"]), int(b["y"])), (int(b["x"] + b["w"]), int(b["y"] + b["h"])), colour, 8)
        cv2.putText(img, f"{t:.1f}s", (30, 100), cv2.FONT_HERSHEY_SIMPLEX, 2.6, (255, 255, 255), 6)
        images.append(cv2.resize(img, (W // 4, H // 4), interpolation=cv2.INTER_AREA))
    if not images:
        raise TrackError("No frames could be read for the face-track sheet")
    while len(images) % 3:
        images.append(np.zeros_like(images[0]))
    rows = [np.hstack(images[k:k + 3]) for k in range(0, len(images), 3)]
    output.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(output), np.vstack(rows))
    return {"sheet": str(output), "tiles": len(images)}
