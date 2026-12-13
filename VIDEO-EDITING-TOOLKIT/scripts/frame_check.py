#!/usr/bin/env python3
"""Frame and sound checks of a rendered MP4 (M7). Advisory report next to Toolkit `validate`.

`validate` stays the hard delivery gate (streams, 1080x1920, codecs, black tail, silent audio). This script looks
at what the picture and the sound actually do over time and reports what a person would notice:

  static_composition  WARN  the picture barely changes for longer than --static-max (default 4 s); a static
                            shot is allowed as a deliberate choice, so this is never a FAIL
  frozen_picture      WARN  frames are identical for 1 s or more (FFmpeg freezedetect): often a render bug
  black_gap           FAIL  a black stretch inside the video >= 0.5 s (WARN from 0.2 s); the tail is `validate`'s job
  flash               WARN  the average brightness jumps by more than 40 % between two samples (photosensitivity)
  silence_gap         WARN  sound quieter than -45 dBFS for 1.5 s or more inside the video
  loudness            WARN  integrated loudness outside -14 LUFS +/- 2 (the studio's target)
  true_peak           FAIL  true peak above -0.5 dBTP (clipping after encoding); WARN above -1.0 dBTP
  av_duration         FAIL  audio and video streams differ by more than 0.10 s
  frame_rate          FAIL  variable or missing frame rate (avg differs from nominal by > 1 %)

Usage:
  python3 VIDEO-EDITING-TOOLKIT/scripts/frame_check.py --input final.mp4 [--output report.json] [--static-max 4]
Exit code 1 when any check is FAIL; WARN alone exits 0. Uses only FFmpeg/FFprobe and the Python standard library.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from fractions import Fraction
from pathlib import Path
from typing import Any

SAMPLE_FPS = 4                 # picture samples per second for composition and flash checks
GRID_W, GRID_H = 36, 64        # tiny grey picture: enough for composition change, cheap in pure Python
CHANGE_DIFF = 6.0              # mean |difference| (0-255) between frames 1 s apart that counts as a visible change
FLASH_JUMP = 0.40              # relative brightness jump between neighbouring samples
FREEZE_NOISE = 0.001           # freezedetect noise tolerance
FREEZE_MIN = 1.0
BLACK_WARN, BLACK_FAIL = 0.2, 0.5
TAIL_IGNORE = 0.5              # black/silence in the last 0.5 s belongs to `validate` (black tail) or the fade-out
SILENCE_DB, SILENCE_MIN = -45, 1.5
TARGET_LUFS, LUFS_TOLERANCE = -14.0, 2.0
TP_WARN, TP_FAIL = -1.0, -0.5
AV_TOLERANCE = 0.10


class FrameCheckError(Exception):
    pass


def _run(cmd: list[str], *, binary: bool = False) -> subprocess.CompletedProcess:
    if shutil.which(cmd[0]) is None:
        raise FrameCheckError(f"{cmd[0]} is not installed")
    res = subprocess.run(cmd, capture_output=True, text=not binary)
    if res.returncode != 0:
        err = res.stderr if not binary else res.stderr.decode("utf-8", "replace")
        raise FrameCheckError(f"{' '.join(cmd[:3])}… failed: {err.strip()[-600:]}")
    return res


def probe(path: Path) -> dict[str, Any]:
    res = _run(["ffprobe", "-v", "error", "-show_entries",
                "format=duration:stream=codec_type,duration,r_frame_rate,avg_frame_rate,nb_frames",
                "-of", "json", str(path)])
    data = json.loads(res.stdout)
    streams = data.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    if video is None:
        raise FrameCheckError("no video stream")
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    return {"duration": float(data.get("format", {}).get("duration") or 0), "video": video, "audio": audio}


def _rate(text: str | None) -> float:
    try:
        return float(Fraction(text)) if text and text != "0/0" else 0.0
    except (ValueError, ZeroDivisionError):
        return 0.0


# ---------------------------------------------------------------- picture

def grey_samples(path: Path) -> list[bytes]:
    res = _run(["ffmpeg", "-v", "error", "-i", str(path), "-vf",
                f"fps={SAMPLE_FPS},scale={GRID_W}:{GRID_H}:flags=area,format=gray", "-f", "rawvideo", "-"], binary=True)
    size = GRID_W * GRID_H
    raw = res.stdout
    return [raw[i:i + size] for i in range(0, len(raw) - size + 1, size)]


def _mean_diff(a: bytes, b: bytes) -> float:
    return sum(abs(x - y) for x, y in zip(a, b)) / len(a)


def static_runs(frames: list[bytes], fps: int = SAMPLE_FPS, threshold: float = CHANGE_DIFF) -> list[tuple[float, float]]:
    """Stretches (start, end) in seconds where no frame differs visibly from the frame 1 s before it."""
    if len(frames) <= fps:
        return [(0.0, len(frames) / fps)] if frames else []
    changed = [False] * len(frames)
    for i in range(fps, len(frames)):
        changed[i] = _mean_diff(frames[i], frames[i - fps]) > threshold
    runs, start = [], 0.0
    for i, c in enumerate(changed):
        if c:
            t = (i - fps / 2) / fps          # the change happened somewhere in the second before sample i
            if t > start:
                runs.append((start, t))
            start = i / fps
    end = len(frames) / fps
    if end > start:
        runs.append((start, end))
    return runs


def flashes(frames: list[bytes], fps: int = SAMPLE_FPS, jump: float = FLASH_JUMP) -> list[float]:
    means = [sum(f) / len(f) for f in frames]
    out = []
    for i in range(1, len(means)):
        a, b = means[i - 1], means[i]
        if max(a, b) >= 40 and abs(a - b) / max(a, b) > jump:
            out.append(round(i / fps, 2))
    return out


def _intervals(stderr: str, start_key: str, end_key: str) -> list[tuple[float, float]]:
    starts = [float(x) for x in re.findall(rf"{start_key}:\s*(-?[\d.]+)", stderr)]
    ends = [float(x) for x in re.findall(rf"{end_key}:\s*(-?[\d.]+)", stderr)]
    return list(zip(starts, ends + [None] * (len(starts) - len(ends))))


def frozen(path: Path, duration: float) -> list[tuple[float, float]]:
    res = _run(["ffmpeg", "-v", "info", "-i", str(path), "-an", "-vf",
                f"freezedetect=n={FREEZE_NOISE}:d={FREEZE_MIN}", "-f", "null", "-"])
    return [(s, e if e is not None else duration) for s, e in _intervals(res.stderr, "freeze_start", "freeze_end")]


def black(path: Path) -> list[tuple[float, float]]:
    res = _run(["ffmpeg", "-v", "info", "-i", str(path), "-an", "-vf",
                f"blackdetect=d={BLACK_WARN}:pic_th=0.98:pix_th=0.02", "-f", "null", "-"])
    return [(float(s), float(e)) for s, e in re.findall(r"black_start:([\d.]+) black_end:([\d.]+)", res.stderr)]


# ---------------------------------------------------------------- sound

def silences(path: Path, duration: float) -> list[tuple[float, float]]:
    res = _run(["ffmpeg", "-v", "info", "-i", str(path), "-vn", "-af",
                f"silencedetect=noise={SILENCE_DB}dB:d={SILENCE_MIN}", "-f", "null", "-"])
    return [(s, e if e is not None else duration) for s, e in _intervals(res.stderr, "silence_start", "silence_end")]


def loudness(path: Path) -> dict[str, float | None]:
    res = _run(["ffmpeg", "-v", "info", "-nostats", "-i", str(path), "-vn", "-af", "ebur128=peak=true",
                "-f", "null", "-"])
    summary = res.stderr[res.stderr.rfind("Summary:"):] if "Summary:" in res.stderr else ""
    i = re.search(r"I:\s*(-?[\d.]+|-inf)\s*LUFS", summary)
    tp = re.search(r"True peak:\s*Peak:\s*(-?[\d.]+|-inf)\s*dBFS", summary, re.S)

    def num(m):
        return None if not m or m.group(1) == "-inf" else float(m.group(1))
    return {"integrated_lufs": num(i), "true_peak_dbtp": num(tp)}


# ---------------------------------------------------------------- report

def _check(status: str, value: Any, limit: str, where: list[Any] | None = None) -> dict[str, Any]:
    return {"status": status, "value": value, "limit": limit, "where": where or []}


def _inside(runs: list[tuple[float, float]], duration: float) -> list[tuple[float, float]]:
    return [(s, e) for s, e in runs if s < duration - TAIL_IGNORE]


def analyse(path: Path, static_max: float = 4.0) -> dict[str, Any]:
    info = probe(path)
    duration = info["duration"]
    checks: dict[str, dict[str, Any]] = {}

    frames = grey_samples(path)
    long_static = [(round(s, 2), round(e, 2)) for s, e in static_runs(frames) if e - s > static_max]
    longest = max((e - s for s, e in static_runs(frames)), default=0.0)
    checks["static_composition"] = _check("WARN" if long_static else "PASS", round(longest, 2),
                                          f"<= {static_max} s without a visible change", long_static)
    fl = flashes(frames)
    checks["flash"] = _check("WARN" if fl else "PASS", len(fl), f"brightness jump <= {int(FLASH_JUMP * 100)} %", fl)
    fz = [(round(s, 2), round(e, 2)) for s, e in frozen(path, duration)]
    checks["frozen_picture"] = _check("WARN" if fz else "PASS", len(fz), f"no identical frames for >= {FREEZE_MIN} s", fz)
    bl = [(round(s, 2), round(e, 2)) for s, e in _inside(black(path), duration)]
    worst = max((e - s for s, e in bl), default=0.0)
    checks["black_gap"] = _check("FAIL" if worst >= BLACK_FAIL else "WARN" if bl else "PASS", round(worst, 2),
                                 f"no black stretch inside the video (FAIL from {BLACK_FAIL} s)", bl)

    v_rate, avg = _rate(info["video"].get("r_frame_rate")), _rate(info["video"].get("avg_frame_rate"))
    rate_ok = v_rate > 0 and avg > 0 and abs(avg - v_rate) / v_rate <= 0.01
    checks["frame_rate"] = _check("PASS" if rate_ok else "FAIL", {"nominal": round(v_rate, 3), "average": round(avg, 3)},
                                  "constant frame rate")

    audio = info["audio"]
    if audio is None:
        for name in ("silence_gap", "loudness", "true_peak", "av_duration"):
            checks[name] = _check("FAIL" if name == "av_duration" else "WARN", None, "audio stream present")
    else:
        sl = [(round(s, 2), round(e, 2)) for s, e in _inside(silences(path, duration), duration)]
        checks["silence_gap"] = _check("WARN" if sl else "PASS", len(sl),
                                       f"no sound below {SILENCE_DB} dBFS for >= {SILENCE_MIN} s", sl)
        ld = loudness(path)
        lufs, tp = ld["integrated_lufs"], ld["true_peak_dbtp"]
        checks["loudness"] = _check("PASS" if lufs is not None and abs(lufs - TARGET_LUFS) <= LUFS_TOLERANCE else "WARN",
                                    lufs, f"{TARGET_LUFS} LUFS +/- {LUFS_TOLERANCE}")
        checks["true_peak"] = _check("FAIL" if tp is not None and tp > TP_FAIL else
                                     "WARN" if tp is not None and tp > TP_WARN else "PASS", tp, f"<= {TP_WARN} dBTP")
        vd, ad = float(info["video"].get("duration") or duration), float(audio.get("duration") or duration)
        checks["av_duration"] = _check("FAIL" if abs(vd - ad) > AV_TOLERANCE else "PASS",
                                       {"video": round(vd, 3), "audio": round(ad, 3)}, f"differ by <= {AV_TOLERANCE} s")

    statuses = [c["status"] for c in checks.values()]
    overall = "FAIL" if "FAIL" in statuses else "WARN" if "WARN" in statuses else "PASS"
    return {"file": str(path), "duration_seconds": round(duration, 3), "status": overall, "checks": checks,
            "note": "Advisory report; the delivery gate stays Toolkit validate. Real FFmpeg measurements, no estimates."}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Frame and sound checks of a rendered MP4 (advisory).")
    ap.add_argument("--input", required=True)
    ap.add_argument("--output")
    ap.add_argument("--static-max", type=float, default=4.0)
    args = ap.parse_args(argv)
    path = Path(args.input).expanduser().resolve()
    if not path.is_file():
        print(f"ERROR: {path} does not exist", file=sys.stderr)
        return 2
    try:
        report = analyse(path, args.static_max)
    except FrameCheckError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        Path(args.output).expanduser().write_text(text + "\n", encoding="utf-8")
    for name, c in report["checks"].items():
        where = f"  at {c['where']}" if c["where"] else ""
        print(f"{c['status']:<4} {name:<19} {c['value']}  ({c['limit']}){where}")
    print(f"Overall: {report['status']}")
    return 1 if report["status"] == "FAIL" else 0


if __name__ == "__main__":
    raise SystemExit(main())
