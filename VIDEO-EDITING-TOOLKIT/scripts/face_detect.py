#!/usr/bin/env python3
"""Face detection for Motion Effects: keep front-layer graphics off the speaker's face.

Model: YuNet face detector (MIT licence; ShiqiYu/libfacedetection.train, ONNX from the
Hugging Face repo opencv/face_detection_yunet, pinned by revision and SHA-256), run on CPU
through OpenCV's FaceDetectorYN. Weights (~0.2 MB) are downloaded by `motion_effects.py
face-setup` (or setup_cloud_environment.sh) into the same user cache as the matte model,
outside the repository, and are never committed. Rendering never downloads anything: without
the weights the face check reports `unavailable` and the preview still needs a check by eye.

Frames are sampled through the same scale/crop chain the renderer uses, so face boxes are in
1080x1920 canvas coordinates. The geometry helpers below are pure and unit-tested without
the model.

What this does NOT do: it does not track faces frame by frame, does not recognise people and
does not judge whether the result looks good. It samples the effect window, finds face boxes,
and lets the renderer pick a graphic position that does not overlap them.
"""
from __future__ import annotations

import os
import sys
import urllib.request
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import person_matte as pm  # noqa: E402  (model cache dir, frame reader, canvas chain)
from video_toolkit import ToolkitError  # noqa: E402

# OpenCV's DNN engine prints a harmless backend warning on every detector; keep participant output clean.
os.environ.setdefault("OPENCV_LOG_LEVEL", "ERROR")

WIDTH, HEIGHT = pm.WIDTH, pm.HEIGHT
DETECT_W, DETECT_H = 540, 960       # detection resolution (half canvas; boxes scaled back)
SCORE_THRESHOLD = 0.75
NMS_THRESHOLD = 0.3
MIN_FACE_SHARE = 0.04               # ignore faces narrower than 4% of the canvas (posters, photos far away)
DEFAULT_SAMPLES = 8
PAD_SIDE, PAD_TOP, PAD_BOTTOM = 0.25, 0.45, 0.25   # grow the box for hair and chin

MODEL: dict[str, Any] = {
    "name": "YuNet face detection (ONNX, 2023mar)",
    "url": "https://huggingface.co/opencv/face_detection_yunet/resolve/"
           "3cc26e7f1014a5ee5d74a42acee58bafc9d0a310/face_detection_yunet_2023mar.onnx",
    "sha256": "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
    "size_bytes": 232589,
    "licence": "MIT (ShiqiYu/libfacedetection.train; ONNX opencv/face_detection_yunet)",
}


class FaceDetectionUnavailable(ToolkitError):
    pass


# ---------------------------------------------------------------------------
# Model weights (pinned URL + SHA-256, user cache outside the repo)
# ---------------------------------------------------------------------------

def model_path() -> Path:
    return pm.model_dir() / f"yunet-{MODEL['sha256'][:12]}.onnx"


def ensure_model(*, download: bool = False) -> Path:
    path = model_path()
    if path.is_file():
        return path
    if not download:
        raise FaceDetectionUnavailable(
            f"Face model not found at {path}. Run 'motion_effects.py face-setup' (setup_cloud_environment.sh does it).")
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(".part")
    print(f"Downloading {MODEL['name']} ({MODEL['size_bytes'] / 1e3:.0f} KB, {MODEL['licence']})...", file=sys.stderr)
    try:
        with urllib.request.urlopen(MODEL["url"], timeout=60) as response, partial.open("wb") as handle:
            for chunk in iter(lambda: response.read(1024 * 256), b""):
                handle.write(chunk)
    except OSError as exc:
        partial.unlink(missing_ok=True)
        raise FaceDetectionUnavailable(f"Could not download the face model from {MODEL['url']}: {exc}") from exc
    actual = pm.file_sha256(partial)
    if actual != MODEL["sha256"]:
        partial.unlink(missing_ok=True)
        raise FaceDetectionUnavailable(f"Face model checksum mismatch (expected {MODEL['sha256']}, got {actual}); file removed.")
    partial.replace(path)
    return path


def status() -> dict[str, Any]:
    try:
        import cv2
        has_yunet = hasattr(cv2, "FaceDetectorYN")
    except ImportError:
        has_yunet = False
    path = model_path()
    return {"opencv_face_detector": has_yunet, "model_file": str(path) if path.is_file() else None,
            "ready": bool(has_yunet and path.is_file()), "licence": MODEL["licence"]}


def make_detector():
    try:
        import cv2
    except ImportError as exc:
        raise FaceDetectionUnavailable(
            "Face check needs opencv-python-headless from VIDEO-EDITING-TOOLKIT/requirements-matte.txt.") from exc
    if not hasattr(cv2, "FaceDetectorYN"):
        raise FaceDetectionUnavailable("This OpenCV build has no FaceDetectorYN (needs OpenCV 4.5.4 or newer).")
    path = ensure_model(download=False)
    return cv2.FaceDetectorYN.create(str(path), "", (DETECT_W, DETECT_H), SCORE_THRESHOLD, NMS_THRESHOLD, 50)


# ---------------------------------------------------------------------------
# Pure geometry (unit-tested without the model)
# ---------------------------------------------------------------------------

Box = dict[str, float]   # x, y, w, h in canvas pixels (+ optional score)


def area(box: Box) -> float:
    return max(0.0, box["w"]) * max(0.0, box["h"])


def intersection(a: Box, b: Box) -> float:
    x0, y0 = max(a["x"], b["x"]), max(a["y"], b["y"])
    x1, y1 = min(a["x"] + a["w"], b["x"] + b["w"]), min(a["y"] + a["h"], b["y"] + b["h"])
    return max(0.0, x1 - x0) * max(0.0, y1 - y0)


def covered_share(face: Box, graphic: Box) -> float:
    """Share of the face box that the graphic covers (0..1)."""
    total = area(face)
    return intersection(face, graphic) / total if total > 0 else 0.0


def pad_face(box: Box) -> Box:
    """Grow a detector box to include hair, forehead and chin, clipped to the canvas."""
    x = box["x"] - box["w"] * PAD_SIDE
    y = box["y"] - box["h"] * PAD_TOP
    x1 = box["x"] + box["w"] * (1 + PAD_SIDE)
    y1 = box["y"] + box["h"] * (1 + PAD_BOTTOM)
    x, y = max(0.0, x), max(0.0, y)
    x1, y1 = min(float(WIDTH), x1), min(float(HEIGHT), y1)
    return {"x": x, "y": y, "w": max(0.0, x1 - x), "h": max(0.0, y1 - y)}


def zoom_box(box: Box, zoom: float) -> Box:
    """Where a box lands after a centred punch-in (the digital-zoom zoompan scales about the centre)."""
    cx, cy = WIDTH / 2, HEIGHT / 2
    x = cx + (box["x"] - cx) * zoom
    y = cy + (box["y"] - cy) * zoom
    return {"x": x, "y": y, "w": box["w"] * zoom, "h": box["h"] * zoom}


def union(boxes: list[Box]) -> Box | None:
    if not boxes:
        return None
    x0 = min(b["x"] for b in boxes)
    y0 = min(b["y"] for b in boxes)
    x1 = max(b["x"] + b["w"] for b in boxes)
    y1 = max(b["y"] + b["h"] for b in boxes)
    return {"x": x0, "y": y0, "w": x1 - x0, "h": y1 - y0}


def choose_slot(faces: list[Box], slots: list[tuple[str, Box]], max_share: float = 0.0) -> tuple[str, Box] | None:
    """First candidate position whose graphic covers no (padded) face; None when every slot overlaps."""
    for name, rect in slots:
        if all(covered_share(face, rect) <= max_share for face in faces):
            return name, rect
    return None


def worst_overlap(faces: list[Box], rect: Box) -> float:
    return max((covered_share(face, rect) for face in faces), default=0.0)


def rounded(box: Box) -> dict[str, int]:
    return {k: int(round(box[k])) for k in ("x", "y", "w", "h")}


# ---------------------------------------------------------------------------
# Sampling a video window
# ---------------------------------------------------------------------------

def detect_frame(detector, frame_rgb) -> list[Box]:
    import cv2
    small = cv2.resize(frame_rgb, (DETECT_W, DETECT_H), interpolation=cv2.INTER_AREA)
    bgr = cv2.cvtColor(small, cv2.COLOR_RGB2BGR)
    detector.setInputSize((DETECT_W, DETECT_H))
    _, faces = detector.detect(bgr)
    boxes: list[Box] = []
    if faces is None:
        return boxes
    sx, sy = WIDTH / DETECT_W, HEIGHT / DETECT_H
    for row in faces:
        x, y, w, h, score = float(row[0]) * sx, float(row[1]) * sy, float(row[2]) * sx, float(row[3]) * sy, float(row[-1])
        if w < WIDTH * MIN_FACE_SHARE:
            continue
        boxes.append({"x": x, "y": y, "w": w, "h": h, "score": round(score, 3)})
    return boxes


def sample_frames(source: Path, start: float, end: float, samples: int):
    """Yield (time, rgb frame) at `samples` evenly spaced points of [start, end] on the canvas chain."""
    length = max(0.04, end - start)
    rate = max(0.1, samples / length)
    command = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", f"{start:.3f}", "-t", f"{length:.3f}",
               "-i", str(source), "-an", "-vf", f"{pm.canvas_chain()},fps={rate:.4f}",
               "-frames:v", str(samples), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    for i, frame in enumerate(pm.read_frames(command, WIDTH, HEIGHT, 3)):
        yield start + i / rate, frame


def sample_faces(source: Path, start: float, end: float, samples: int = DEFAULT_SAMPLES) -> dict[str, Any]:
    """Face boxes over an effect window. Never raises for a missing model: returns status 'unavailable'."""
    try:
        detector = make_detector()
    except FaceDetectionUnavailable as exc:
        return {"status": "unavailable", "reason": str(exc)}
    per_sample = []
    for t, frame in sample_frames(source, start, end, samples):
        per_sample.append({"time": round(t, 3), "faces": detect_frame(detector, frame)})
    faces = [f for s in per_sample for f in s["faces"]]
    return {
        "status": "ok" if faces else "no_face_found",
        "samples": len(per_sample),
        "frames_with_face": sum(1 for s in per_sample if s["faces"]),
        "faces": faces,
        "per_sample": [{"time": s["time"], "faces": [rounded(f) | {"score": f["score"]} for f in s["faces"]]}
                       for s in per_sample],
        "model": MODEL["name"], "model_sha256": MODEL["sha256"],
    }


def qa_sheet(source: Path, start: float, end: float, output: Path, graphic: Box | None = None,
             samples: int = 6) -> dict[str, Any]:
    """Contact sheet: sampled frames with face boxes (green) and the planned graphic (orange)."""
    import numpy as np
    import cv2
    detector = make_detector()
    tiles = []
    found = 0
    for t, frame in sample_frames(source, start, end, samples):
        img = cv2.cvtColor(frame, cv2.COLOR_RGB2BGR)
        faces = detect_frame(detector, frame)
        found += bool(faces)
        for f in faces:
            p = rounded(pad_face(f))
            cv2.rectangle(img, (p["x"], p["y"]), (p["x"] + p["w"], p["y"] + p["h"]), (80, 220, 80), 8)
        if graphic:
            g = rounded(graphic)
            cv2.rectangle(img, (g["x"], g["y"]), (g["x"] + g["w"], g["y"] + g["h"]), (40, 160, 255), 8)
        cv2.putText(img, f"{t:.2f}s", (30, 90), cv2.FONT_HERSHEY_SIMPLEX, 2.4, (255, 255, 255), 6)
        tiles.append(cv2.resize(img, (WIDTH // 4, HEIGHT // 4), interpolation=cv2.INTER_AREA))
    if not tiles:
        raise ToolkitError("No frames could be read for the face QA sheet")
    while len(tiles) % 3:
        tiles.append(np.zeros_like(tiles[0]))
    rows = [np.hstack(tiles[i:i + 3]) for i in range(0, len(tiles), 3)]
    output.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(output), np.vstack(rows))
    return {"sheet": str(output), "frames": len(tiles), "frames_with_face": found}
