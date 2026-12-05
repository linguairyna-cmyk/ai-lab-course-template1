#!/usr/bin/env python3
"""Person matte engine for Motion Effects (CPU only, permissive licences).

Model: MODNet portrait matting (Apache-2.0 code and weights; ONNX export from the Hugging Face
repo Xenova/modnet, pinned by revision and SHA-256) run with onnxruntime on CPU.
Pipeline per frame of the 1080x1920@30 canvas (the same scale/crop/fps chain the renderer uses):
  MODNet at 288x512 -> motion-adaptive temporal smoothing -> guided-filter edge refinement at
  540x960 (guide = the frame itself) -> lossless gray FFV1 in the git-ignored job workspace.

The cache key is the source SHA-256 + model + pipeline version, so a matte is computed once per
source and reused by every effect preview/apply. Weights are downloaded on demand (or by
setup_cloud_environment.sh) into a user cache outside the repository and are never committed.

Optional dependencies (requirements-matte.txt): numpy, opencv-python-headless, onnxruntime, Pillow.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any, Iterator

sys.path.insert(0, str(Path(__file__).resolve().parent))
import video_toolkit as vt  # noqa: E402
from video_toolkit import ToolkitError  # noqa: E402

WIDTH, HEIGHT, FPS = 1080, 1920, 30
MATTE_W, MATTE_H = 540, 960          # stored matte resolution (upsampled bilinearly at render time)
PIPELINE_VERSION = "matte-v1"

MODELS: dict[str, dict[str, Any]] = {
    "modnet": {
        "name": "MODNet portrait matting (ONNX fp32)",
        "url": "https://huggingface.co/Xenova/modnet/resolve/fa2fa546052fba4c08921230a26cc69a333fca12/onnx/model.onnx",
        "sha256": "07c308cf0fc7e6e8b2065a12ed7fc07e1de8febb7dc7839d7b7f15dd66584df9",
        "size_bytes": 25888640,
        "licence": "Apache-2.0 (ZHKKKe/MODNet; ONNX export Xenova/modnet, Apache-2.0)",
        "input_size": (288, 512),  # (w, h) — same 9:16 aspect ratio as the canvas
        "mean": 0.5, "std": 0.5,
    },
}
DEFAULT_MODEL = "modnet"


class MatteUnavailable(ToolkitError):
    pass


# ---------------------------------------------------------------------------
# Optional imports
# ---------------------------------------------------------------------------

def require_numpy_cv2():
    try:
        import numpy as np
        import cv2
    except ImportError as exc:
        raise MatteUnavailable(
            "Person matte needs the optional packages from VIDEO-EDITING-TOOLKIT/requirements-matte.txt "
            "(numpy, opencv-python-headless, onnxruntime, Pillow). Run setup_cloud_environment.sh."
        ) from exc
    return np, cv2


def deps_status() -> dict[str, Any]:
    status = {}
    for module in ("numpy", "cv2", "onnxruntime", "PIL"):
        try:
            mod = __import__(module)
            status[module] = getattr(mod, "__version__", "installed")
        except ImportError:
            status[module] = None
    return status


# ---------------------------------------------------------------------------
# Model weights (download on demand, pinned by URL + SHA-256, outside the repo)
# ---------------------------------------------------------------------------

def model_dir() -> Path:
    custom = os.environ.get("AI_LAB_MODEL_DIR")
    return Path(custom).expanduser() if custom else Path.home() / ".cache" / "ai-lab-video" / "models"


def model_path(model: str = DEFAULT_MODEL) -> Path:
    info = MODELS[model]
    return model_dir() / f"{model}-{info['sha256'][:12]}.onnx"


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def ensure_model(model: str = DEFAULT_MODEL, *, download: bool = True) -> Path:
    if model not in MODELS:
        raise ToolkitError(f"Unknown matte model '{model}'. Available: {', '.join(MODELS)}")
    info = MODELS[model]
    path = model_path(model)
    if path.is_file():
        return path
    if not download:
        raise MatteUnavailable(f"Matte model weights not found at {path}. Run 'motion_effects.py matte-setup'.")
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(".part")
    print(f"Downloading {info['name']} ({info['size_bytes'] / 1e6:.0f} MB, {info['licence']})...", file=sys.stderr)
    try:
        with urllib.request.urlopen(info["url"], timeout=120) as response, partial.open("wb") as handle:
            for chunk in iter(lambda: response.read(1024 * 1024), b""):
                handle.write(chunk)
    except OSError as exc:
        partial.unlink(missing_ok=True)
        raise MatteUnavailable(f"Could not download the matte model from {info['url']}: {exc}") from exc
    actual = file_sha256(partial)
    if actual != info["sha256"]:
        partial.unlink(missing_ok=True)
        raise MatteUnavailable(f"Matte model checksum mismatch (expected {info['sha256']}, got {actual}); file removed.")
    partial.replace(path)
    return path


# ---------------------------------------------------------------------------
# Pure matte post-processing (unit-tested without the model)
# ---------------------------------------------------------------------------

def temporal_smooth(current, previous, strength: float = 0.6, motion: float = 0.2):
    """Motion-adaptive EMA: blend towards the previous matte only where it barely changed.

    Static edges stop flickering; where the person moves (large difference) the current
    prediction wins, so there is no ghost trail.
    """
    np, _ = require_numpy_cv2()
    if previous is None:
        return current
    diff = np.abs(current - previous)
    k = strength * np.clip(1.0 - diff / motion, 0.0, 1.0)
    return current + k * (previous - current)


def guided_filter(guide, src, radius: int = 6, eps: float = 1e-3):
    """Grey-scale guided filter (He et al. 2010), box filters from OpenCV. guide/src float32 0..1."""
    np, cv2 = require_numpy_cv2()
    ksize = (2 * radius + 1, 2 * radius + 1)

    def box(x):
        return cv2.boxFilter(x, -1, ksize, normalize=True, borderType=cv2.BORDER_REFLECT)

    mean_i, mean_p = box(guide), box(src)
    cov_ip = box(guide * src) - mean_i * mean_p
    var_i = box(guide * guide) - mean_i * mean_i
    a = cov_ip / (var_i + eps)
    b = mean_p - a * mean_i
    return np.clip(box(a) * guide + box(b), 0.0, 1.0)


def refine_matte(raw, guide_rgb, previous=None):
    """raw: float32 model output (any size); guide_rgb: uint8 HxWx3 at the stored matte size."""
    np, cv2 = require_numpy_cv2()
    h, w = guide_rgb.shape[:2]
    m = cv2.resize(raw.astype(np.float32), (w, h), interpolation=cv2.INTER_LINEAR)
    m = temporal_smooth(m, previous)
    smoothed = m
    guide = cv2.cvtColor(guide_rgb, cv2.COLOR_RGB2GRAY).astype(np.float32) / 255.0
    refined = guided_filter(guide, m)
    # Suppress faint haze and firm up the core without hard-thresholding hair.
    refined = np.clip((refined - 0.04) / 0.92, 0.0, 1.0)
    return refined, smoothed


def subject_box(matte, threshold: float = 0.5) -> dict[str, int] | None:
    """Bounding box and head point of the person in a matte (float 0..1 or uint8)."""
    np, _ = require_numpy_cv2()
    m = matte.astype(np.float32)
    if m.max() > 1.0:
        m = m / 255.0
    mask = m >= threshold
    rows = np.where(mask.sum(axis=1) >= max(3, mask.shape[1] // 200))[0]
    cols = np.where(mask.any(axis=0))[0]
    if rows.size == 0 or cols.size == 0:
        return None
    top, bottom = int(rows[0]), int(rows[-1])
    band = mask[top:top + max(4, mask.shape[0] // 12)]
    xs = np.where(band.any(axis=0))[0]
    head_x = int(xs.mean()) if xs.size else int(cols.mean())
    return {"top": top, "bottom": bottom, "left": int(cols[0]), "right": int(cols[-1]), "head_x": head_x,
            "coverage": float(mask.mean())}


# ---------------------------------------------------------------------------
# Matte extraction
# ---------------------------------------------------------------------------

def canvas_chain(width: int = WIDTH, height: int = HEIGHT) -> str:
    chain = [f"scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=increase", f"crop={WIDTH}:{HEIGHT}",
             f"fps={FPS}", "setsar=1"]
    if (width, height) != (WIDTH, HEIGHT):
        chain.append(f"scale={width}:{height}:flags=area")
    return ",".join(chain)


def read_frames(command: list[str], width: int, height: int, channels: int) -> Iterator[Any]:
    np, _ = require_numpy_cv2()
    size = width * height * channels
    proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        while True:
            data = proc.stdout.read(size)
            if len(data) < size:
                break
            frame = np.frombuffer(data, dtype=np.uint8)
            yield frame.reshape((height, width, channels)) if channels > 1 else frame.reshape((height, width))
    finally:
        proc.stdout.close()
        stderr = proc.stderr.read().decode("utf-8", "replace")
        proc.stderr.close()
        code = proc.wait()
        if code not in (0, None) and code != -13:
            raise ToolkitError(f"FFmpeg decoder failed ({code}): {stderr[-2000:]}")


def cache_dir(source_sha: str, workspace: Path, model: str = DEFAULT_MODEL) -> Path:
    return workspace / "matte" / f"{source_sha[:16]}-{model}-{PIPELINE_VERSION}"


def find_matte(source: Path, workspace: Path, model: str = DEFAULT_MODEL, source_sha: str | None = None) -> dict[str, Any] | None:
    sha = source_sha or vt.sha256(source)
    folder = cache_dir(sha, workspace, model)
    meta_path = folder / "matte.json"
    if not meta_path.is_file() or not (folder / "matte.mkv").is_file():
        return None
    meta = vt.load_json(meta_path)
    if meta.get("source_sha256") != sha or meta.get("status") != "complete":
        return None
    meta["dir"] = str(folder)
    return meta


def require_matte(source: Path, workspace: Path, source_sha: str | None = None) -> dict[str, Any]:
    meta = find_matte(source, workspace, source_sha=source_sha)
    if meta is None:
        raise ToolkitError(
            "No person matte for this exact source yet. Run 'motion_effects.py matte --input <source>' first, "
            "show the QA sheet to the user and check the edges (hair, hands, fast motion) before any matte effect."
        )
    return meta


def new_session(path: Path):
    try:
        import onnxruntime as ort
    except ImportError as exc:
        raise MatteUnavailable("onnxruntime is not installed (see requirements-matte.txt)") from exc
    options = ort.SessionOptions()
    options.intra_op_num_threads = max(1, os.cpu_count() or 1)
    return ort.InferenceSession(str(path), options, providers=["CPUExecutionProvider"])


def compute_matte(source: Path, workspace: Path, *, model: str = DEFAULT_MODEL, force: bool = False,
                  progress: bool = True) -> dict[str, Any]:
    np, cv2 = require_numpy_cv2()
    vt.require_tool("ffmpeg")
    source_sha = vt.sha256(source)
    if not force:
        cached = find_matte(source, workspace, model, source_sha)
        if cached:
            cached["reused"] = True
            return cached
    info = MODELS[model]
    weights = ensure_model(model)
    session = new_session(weights)
    input_name = session.get_inputs()[0].name
    in_w, in_h = info["input_size"]
    folder = cache_dir(source_sha, workspace, model)
    folder.mkdir(parents=True, exist_ok=True)
    out_path = folder / "matte.mkv"
    probe = vt.probe_video(source)
    expected = int(round(float(probe["duration_seconds"]) * FPS))
    decoder = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-threads", "2", "-i", str(source), "-an",
               "-vf", canvas_chain(MATTE_W, MATTE_H), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    encoder = subprocess.Popen(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "rawvideo",
                                "-pix_fmt", "gray", "-s", f"{MATTE_W}x{MATTE_H}", "-r", str(FPS), "-i", "-",
                                "-c:v", "ffv1", "-level", "3", "-pix_fmt", "gray", str(out_path)],
                               stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    previous = None
    count = 0
    coverage = []
    started = time.time()
    try:
        for frame in read_frames(decoder, MATTE_W, MATTE_H, 3):
            x = cv2.resize(frame, (in_w, in_h), interpolation=cv2.INTER_AREA).astype(np.float32) / 255.0
            x = ((x - info["mean"]) / info["std"]).transpose(2, 0, 1)[None]
            raw = session.run(None, {input_name: x})[0][0, 0]
            refined, previous = refine_matte(raw, frame, previous)
            alpha = (refined * 255.0 + 0.5).astype(np.uint8)
            encoder.stdin.write(alpha.tobytes())
            coverage.append(float((alpha > 127).mean()))
            count += 1
            if progress and count % 60 == 0:
                rate = count / max(1e-6, time.time() - started)
                print(f"  matte: {count}/{expected} frames ({rate:.1f} fps)", file=sys.stderr)
    finally:
        encoder.stdin.close()
        err = encoder.stderr.read().decode("utf-8", "replace")
        encoder.stderr.close()
        if encoder.wait() != 0:
            raise ToolkitError(f"FFmpeg matte encoder failed: {err[-2000:]}")
    elapsed = time.time() - started
    if count == 0:
        raise ToolkitError("No frames decoded from the source")
    low = [i for i, c in enumerate(coverage) if c < 0.02]
    meta = {
        "version": 1, "status": "complete", "pipeline": PIPELINE_VERSION,
        "source_file": source.name, "source_sha256": source_sha,
        "model": model, "model_name": info["name"], "model_sha256": info["sha256"], "model_licence": info["licence"],
        "frames": count, "fps": FPS, "size": [MATTE_W, MATTE_H], "canvas": [WIDTH, HEIGHT],
        "seconds": round(elapsed, 2), "processing_fps": round(count / max(elapsed, 1e-6), 2),
        "frames_without_person": len(low),
        "first_frames_without_person": low[:10],
        "file": "matte.mkv",
    }
    vt.write_json(folder / "matte.json", meta)
    meta["dir"] = str(folder)
    meta["reused"] = False
    return meta


def matte_frames(meta: dict[str, Any], start_index: int, count: int) -> Iterator[Any]:
    """Yield `count` uint8 mattes (MATTE_H x MATTE_W) starting at frame `start_index` (exact, by frame number)."""
    path = Path(meta["dir"]) / meta.get("file", "matte.mkv")
    total = int(meta["frames"])
    start_index = max(0, min(start_index, total - 1))
    command = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(path),
               "-vf", f"select=gte(n\\,{start_index})", "-fps_mode", "passthrough",
               "-frames:v", str(max(1, count)), "-f", "rawvideo", "-pix_fmt", "gray", "-"]
    yield from read_frames(command, MATTE_W, MATTE_H, 1)


def qa_sheet(source: Path, meta: dict[str, Any], output: Path, samples: int = 6) -> Path:
    """Contact sheet: each tile = frame with the background tinted magenta | the alpha itself."""
    np, cv2 = require_numpy_cv2()
    total = int(meta["frames"])
    indices = sorted({min(total - 1, int(round((i + 0.5) * total / samples))) for i in range(samples)})
    tile_w, tile_h = 270, 480
    tiles = []
    for index in indices:
        t = index / FPS
        frame = next(read_frames(["ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", f"{t:.3f}", "-i", str(source),
                                  "-vf", canvas_chain(MATTE_W, MATTE_H), "-frames:v", "1",
                                  "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], MATTE_W, MATTE_H, 3))
        alpha = next(matte_frames(meta, index, 1)).astype(np.float32) / 255.0
        tint = np.array([255, 0, 200], np.float32)
        a = alpha[..., None]
        overlay = frame.astype(np.float32) * a + (frame.astype(np.float32) * 0.35 + tint * 0.45) * (1 - a)
        edge = cv2.Canny((alpha * 255).astype(np.uint8), 60, 160) > 0
        overlay[edge] = (255, 255, 0)
        left = cv2.resize(overlay.astype(np.uint8), (tile_w, tile_h), interpolation=cv2.INTER_AREA)
        right = cv2.resize(cv2.cvtColor((alpha * 255).astype(np.uint8), cv2.COLOR_GRAY2RGB), (tile_w, tile_h),
                           interpolation=cv2.INTER_AREA)
        tile = np.hstack([left, right])
        cv2.rectangle(tile, (0, 0), (150, 34), (0, 0, 0), -1)
        cv2.putText(tile, f"{t:6.2f}s", (8, 25), cv2.FONT_HERSHEY_SIMPLEX, 0.75, (255, 255, 255), 2, cv2.LINE_AA)
        tiles.append(tile)
    while len(tiles) % 3:
        tiles.append(np.full_like(tiles[0], 32))
    rows = [np.hstack(tiles[i:i + 3]) for i in range(0, len(tiles), 3)]
    sheet = np.vstack(rows)
    output.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(output), cv2.cvtColor(sheet, cv2.COLOR_RGB2BGR))
    return output


def describe(meta: dict[str, Any]) -> str:
    return (f"{meta['frames']} frames, {meta['size'][0]}x{meta['size'][1]} alpha (upsampled to 1080x1920 at render), "
            f"model {meta['model']} [{meta['model_licence']}], {meta['processing_fps']} fps on this machine")


def write_meta_json(meta: dict[str, Any]) -> str:
    return json.dumps({k: v for k, v in meta.items() if k != "dir"}, ensure_ascii=False, indent=2)
