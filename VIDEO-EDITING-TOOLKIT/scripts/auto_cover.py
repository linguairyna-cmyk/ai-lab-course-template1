#!/usr/bin/env python3
"""Automatic Reels cover («Обкладинка сама»): a good frame of the person + a hook title from the reel.

What it does, without questions to the person:
  1. samples the video on the 1080x1920 canvas, finds the face in every sample and scores the frame:
     face found and big enough, eyes open, face sharp, face neither too dark nor blown out;
  2. takes the hook title from the person's OWN words: the opening of the approved subtitles
     (first sentence, at most ~7 words), never invented text;
  3. lays the title out in the person's design system (subtitle_presets.brand_of: style keys → PERSONAL-PROFILES/video-subtitle-brand.json
     if the person made one → approved .user-profile/design-tokens.json → neutral look), in the free part of
     the frame next to the face, INSIDE the 4:5 profile-grid window (y 285–1635), so the tile in the grid shows
     the whole title;
  4. renders through Cover Studio (cover_studio.render + check_layout) and shrinks the title until no FAIL.

The result is a proposal: the person picks another frame (one of the candidates or any second of the reel)
or edits the text on the «Перегляд ролика» page or in chat, and the cover is used in the reel only after
`video_toolkit.py cover-approve` of exactly that PNG (unchanged Cover Studio rule).

Face finder: YuNet (if `motion_effects.py face-setup` downloaded it) else OpenCV's bundled Haar cascade.
"Eyes open" = OpenCV's bundled Haar eye cascade finds both eyes in the upper part of the face; it mostly
misses closed eyes. A heuristic, not a blink detector: the person checks the picture by eye.
Nothing is downloaded at render time.

Commands:
  suggest --input V [--subtitles S] [--text T] [--at SEC] [--layout plate|shade|clean] [--count 3]
          --output-dir D        → D/cover-01.png… (+ guides), D/frames/*.jpg candidates, D/auto-cover.json
  frames  --input V [--count 6] --output-dir D   → candidate frames only (for «choose another frame»)
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cover_studio as cs  # noqa: E402
import subtitle_presets as sp  # noqa: E402

WIDTH, HEIGHT = cs.WIDTH, cs.HEIGHT
GRID = "4:5"
GRID_TOP = (HEIGHT - cs.GRID_CROPS[GRID]) // 2          # 285
GRID_BOTTOM = GRID_TOP + cs.GRID_CROPS[GRID]            # 1635
INNER = 40                                              # keep the title this far inside the grid window
UI_BOTTOM = 1480                                        # Reels caption/name zone starts ~1500
SIDE = 70
MAX_LINES = 3
LAYOUTS = ("plate", "shade", "clean")
UA_LAYOUT = {"plate": "плашка", "shade": "затемнення", "clean": "чистий"}
MAX_HOOK_WORDS, MAX_HOOK_CHARS = 7, 48
SIZES = (124, 112, 100, 92, 84, 76, 68, 60)


class AutoCoverError(RuntimeError):
    pass


# ---------- hook title from the person's own words ----------

def hook_parts(subtitles: dict[str, Any] | None) -> tuple[str, str]:
    """(title, second line) from the opening sentence of the approved subtitles.

    The title is the sentence, or its first clause when the sentence is long (cut at a comma or dash, else at
    MAX_HOOK_WORDS words). The second line is the rest of that same sentence when it is short (≤ 5 words): a design
    system with a script font sets it as the handwritten line under the title. Never invented words."""
    segments = (subtitles or {}).get("segments") or []
    opening = " ".join(str(s.get("text", "")).strip() for s in segments[:4]).strip()
    opening = re.sub(r"\[([^\]]*)\]", r"\1", opening)          # uncertain-word brackets
    opening = re.sub(r"\s+", " ", opening)
    if not opening:
        return "", ""
    sentence = re.split(r"(?<=[.!?…])\s+", opening)[0]
    words, rest = sentence.split(), ""
    if len(words) > MAX_HOOK_WORDS or len(sentence) > MAX_HOOK_CHARS:
        parts = re.split(r"\s*[,;:]\s+|\s+[—–]\s+", sentence, maxsplit=1)
        if 2 <= len(parts[0].split()) <= MAX_HOOK_WORDS:
            words = parts[0].split()
            rest = parts[1] if len(parts) > 1 else ""
        else:
            words = words[:MAX_HOOK_WORDS]
    text = " ".join(words).rstrip(",;:—– ")
    if text.endswith(".") and not text.endswith("..."):
        text = text[:-1]
    rest = rest.strip().rstrip(".")
    return text, (rest if 1 <= len(rest.split()) <= 5 else "")


def hook_text(subtitles: dict[str, Any] | None) -> str:
    return hook_parts(subtitles)[0]


# ---------- frames ----------

def _video_duration(video: Path) -> float:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(video)],
                         capture_output=True, text=True, check=False).stdout.strip()
    try:
        return float(out)
    except ValueError as exc:
        raise AutoCoverError(f"cannot read the video length: {video}") from exc


def grab(video: Path, at: float):
    """One RGB frame at `at` seconds on the 1080x1920 canvas (numpy array)."""
    import numpy as np
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", f"{max(0.0, at):.3f}", "-i", str(video),
           "-frames:v", "1", "-vf", f"scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=increase,"
           f"crop={WIDTH}:{HEIGHT},setsar=1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    data = subprocess.run(cmd, capture_output=True, check=False).stdout
    if len(data) < WIDTH * HEIGHT * 3:
        raise AutoCoverError(f"no frame at {at:.2f} s")
    return np.frombuffer(data[:WIDTH * HEIGHT * 3], dtype=np.uint8).reshape((HEIGHT, WIDTH, 3))


class FaceFinder:
    def __init__(self) -> None:
        try:
            import cv2
        except ImportError as exc:
            raise AutoCoverError("needs opencv-python-headless (requirements-matte.txt)") from exc
        self.cv2 = cv2
        self.yunet = None
        try:
            import face_detect
            self.yunet = face_detect.make_detector()
            self._fd = face_detect
        except Exception:  # model not downloaded: the bundled Haar cascade works offline
            self.yunet = None
        self.haar_face = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
        self.haar_eye = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_eye.xml")
        self.method = "YuNet" if self.yunet is not None else "OpenCV Haar"

    def faces(self, rgb) -> list[dict[str, float]]:
        cv2 = self.cv2
        if self.yunet is not None:
            return self._fd.detect_frame(self.yunet, rgb)
        gray = cv2.cvtColor(cv2.resize(rgb, (540, 960), interpolation=cv2.INTER_AREA), cv2.COLOR_RGB2GRAY)
        found = self.haar_face.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=6, minSize=(50, 50))
        return [{"x": x * 2.0, "y": y * 2.0, "w": w * 2.0, "h": h * 2.0} for (x, y, w, h) in found]

    def eyes_open(self, rgb, face: dict[str, float]) -> int:
        cv2 = self.cv2
        x, y, w, h = (int(round(face[k])) for k in ("x", "y", "w", "h"))
        x, y = max(0, x), max(0, y)
        upper = rgb[y:y + int(h * 0.6), x:x + w]
        if upper.size == 0:
            return 0
        gray = cv2.cvtColor(upper, cv2.COLOR_RGB2GRAY)
        scale = 240 / max(1, gray.shape[1])
        gray = cv2.equalizeHist(cv2.resize(gray, None, fx=scale, fy=scale))
        eyes = self.haar_eye.detectMultiScale(gray, scaleFactor=1.08, minNeighbors=5, minSize=(22, 22))
        return min(2, len(eyes))

    def sharpness(self, rgb, face: dict[str, float]) -> float:
        cv2 = self.cv2
        x, y, w, h = (int(round(face[k])) for k in ("x", "y", "w", "h"))
        roi = rgb[max(0, y):y + h, max(0, x):x + w]
        if roi.size == 0:
            return 0.0
        gray = cv2.cvtColor(cv2.resize(roi, (200, 200)), cv2.COLOR_RGB2GRAY)
        return float(cv2.Laplacian(gray, cv2.CV_64F).var())


def score_frame(finder: FaceFinder, rgb, at: float) -> dict[str, Any]:
    faces = finder.faces(rgb)
    item: dict[str, Any] = {"at": round(at, 2), "face": None, "eyes": 0, "sharp": 0.0, "light": 0, "score": 0.0,
                            "why": []}
    if not faces:
        item["why"].append("обличчя не видно")
        whole = {"x": 0, "y": 0, "w": WIDTH, "h": HEIGHT}
        light = float(rgb.mean())
        item["sharp"] = round(finder.sharpness(rgb, whole), 1)
        item["score"] = round(min(1.0, item["sharp"] / 400.0) * (1.0 if 60 <= light <= 215 else 0.5), 3)  # < any face
        return item
    face = max(faces, key=lambda f: f["w"] * f["h"])
    item["face"] = {k: int(round(face[k])) for k in ("x", "y", "w", "h")}
    item["eyes"] = finder.eyes_open(rgb, face)
    item["sharp"] = round(finder.sharpness(rgb, face), 1)
    x, y, w, h = item["face"].values()
    light = float(rgb[max(0, y):y + h, max(0, x):x + w].mean())
    item["light"] = round(light)
    size = min(1.0, w / (WIDTH * 0.28))                       # chest-up framing: face ~ a quarter of the width
    sharp = min(1.0, item["sharp"] / 400.0)
    light_ok = 1.0 if 60 <= light <= 215 else 0.5
    eyes = {2: 1.0, 1: 0.55, 0: 0.25}[item["eyes"]]
    item["score"] = round(100 * eyes * (0.55 * sharp + 0.3 * size + 0.15) * light_ok, 1)
    if item["eyes"] < 2:
        item["why"].append("очі, схоже, закриті або не видно")
    if sharp < 0.35:
        item["why"].append("обличчя нечітке")
    if light_ok < 1:
        item["why"].append("обличчя затемне або засвічене")
    return item


def pick_frames(video: Path, count: int = 3, samples: int = 36, finder: FaceFinder | None = None) -> dict[str, Any]:
    finder = finder or FaceFinder()
    duration = _video_duration(video)
    start, end = min(0.3, duration * 0.05), max(0.1, duration - 0.4)
    times = [start + (end - start) * i / max(1, samples - 1) for i in range(samples)]
    scored = [score_frame(finder, grab(video, t), t) for t in times]
    gap = max(0.3, min(1.5, duration / (count * 2)))   # different moments, also in a short clip
    chosen: list[dict[str, Any]] = []
    with_face = any(s["face"] for s in scored)          # no face anywhere (screen recording, b-roll): sharpest frames
    for item in sorted(scored, key=lambda s: s["score"], reverse=True):
        if (item["face"] or not with_face) and all(abs(item["at"] - c["at"]) >= gap for c in chosen):
            chosen.append(item)
        if len(chosen) == count:
            break
    return {"method": finder.method, "duration": round(duration, 2), "samples": scored, "chosen": chosen,
            "face_found": with_face}


# ---------- layout in the person's design system ----------

def _font_file(family: str, weight: int = 800) -> str:
    out = subprocess.run(["fc-match", "-f", "%{file}", f"{family}:weight={weight}"], capture_output=True,
                         text=True, check=False).stdout.strip()
    return out or cs.BUILTIN_FONTS["title"]


def title_band(face: dict[str, int] | None) -> tuple[int, int]:
    """Free vertical band for the title inside the 4:5 grid window, away from the face."""
    top_limit, bottom_limit = GRID_TOP + INNER, min(GRID_BOTTOM - INNER, UI_BOTTOM)
    if not face:
        return (int(HEIGHT * 0.55), bottom_limit)
    pad = int(face["h"] * 0.25)
    above = (top_limit, face["y"] - int(face["h"] * 0.45) - 30)       # hair above the face box
    below = (face["y"] + face["h"] + pad + 40, bottom_limit)          # chin, neck
    return below if below[1] - below[0] >= max(260, above[1] - above[0]) else above


def build_spec(video: Path, at: float, face: dict[str, int] | None, text: str, layout: str,
               brand: dict[str, str], size: int) -> dict[str, Any]:
    band = title_band(face)
    font = _font_file(brand.get("font", "Montserrat"))
    # Below y 1000 the Reels like/comment buttons sit on the right: keep the title left of them.
    low = band[1] > cs.REELS_UI_ZONES[2]["box"][1]
    block: dict[str, Any] = {"id": "title", "text": text, "font": font, "size": size, "weight": 800,
                             "x": 500 if low else WIDTH // 2, "y": band[0], "align": "center",
                             "max_width": 760 if low else WIDTH - 2 * SIDE,
                             "line_spacing": 1.08, "uppercase": layout != "clean"}
    spec: dict[str, Any] = {"version": 1, "background": {"type": "video_frame", "video": str(video), "at": at},
                            "grid_crop": GRID, "texts": [block],
                            "note": f"auto-cover: {UA_LAYOUT[layout]}; текст — з погоджених субтитрів"}
    if layout == "plate":
        accent = brand.get("accent", "#FFD23F")
        ink = brand.get("tag_text") or sp._readable_on(accent)        # text on an accent tag, as in subtitles
        if cs.contrast_ratio(cs.parse_color(ink), cs.parse_color(accent)) < 3:
            ink = sp._readable_on(accent)
        block.update({"color": ink, "box": {"color": accent, "opacity": 1.0, "padding": 30, "radius": 22}})
    elif layout == "shade":
        block.update({"color": "#FFFFFF", "shadow": True})
        spec.update({"darken": 0.8, "gradient": "bottom" if (band[0] + band[1]) / 2 > HEIGHT * 0.4 else "top"})
    else:
        block.update({"color": brand.get("accent", "#FFD23F"), "outline": 4, "outline_color": "#000000",
                      "shadow": True, "uppercase": False})
    return spec


def _place(spec: dict[str, Any], band: tuple[int, int], layouts: list[dict[str, Any]]) -> bool:
    """Centre the measured block in the band; False if it does not fit."""
    lay = layouts[0]
    height = lay["box"][3] - lay["box"][1]
    if height > band[1] - band[0]:
        return False
    spec["texts"][0]["y"] = int(band[0] + (band[1] - band[0] - height) / 2 + (lay["text_box"][1] - lay["box"][1]))
    return True


def render_cover(spec: dict[str, Any], frame_png: Path, out_png: Path, face: dict[str, int] | None
                 ) -> dict[str, Any]:
    """Fit the title (shrink until it fits the band without FAIL), render, check, save PNG + guides."""
    band = title_band(face)
    last: tuple | None = None
    for size in SIZES:
        spec["texts"][0]["size"] = size
        _, _, layouts = cs.render(spec, Path.cwd(), frame_png)
        too_many = len(layouts[0]["lines"]) > MAX_LINES
        if (too_many or not _place(spec, band, layouts)) and size != SIZES[-1]:
            continue
        image, background, layouts = cs.render(spec, Path.cwd(), frame_png)
        results = cs.check_layout(spec, background, layouts)
        last = (image, layouts, results)
        if not any(r["status"] == "FAIL" for r in results):
            break
    assert last is not None
    image, layouts, results = last
    out_png.parent.mkdir(parents=True, exist_ok=True)
    image.save(out_png)
    guides = out_png.with_name(out_png.stem + "-guides.png")
    cs.guides_image(image, spec, layouts).save(guides)
    return {"cover": str(out_png), "guides": str(guides), "size": spec["texts"][0]["size"],
            "fail": sum(r["status"] == "FAIL" for r in results), "warn": sum(r["status"] == "WARN" for r in results),
            "checks": results}


def suggest(video: Path, out_dir: Path, *, subtitles: dict[str, Any] | None = None, text: str | None = None,
            at: float | None = None, layout: str | None = None, count: int = 3,
            style: dict[str, Any] | None = None) -> dict[str, Any]:
    from PIL import Image
    auto_title, second_line = hook_parts(subtitles)
    if (text or "").strip():
        second_line = ""                              # the person typed their own title
    text = (text or "").strip() or auto_title
    if not text:
        raise AutoCoverError("no title: no approved subtitles and no --text")
    finder = FaceFinder()
    if at is None:
        picked = pick_frames(video, count=count, finder=finder)
        frames = picked["chosen"]
    else:
        picked = {"method": finder.method, "duration": round(_video_duration(video), 2)}
        frames = [score_frame(finder, grab(video, at), at)]
    if not frames:
        raise AutoCoverError("no frame with a visible face: choose a second of the reel by hand (--at)")
    brand = sp.brand_of(style or {})
    layouts = [layout] if layout else list(LAYOUTS)
    out_dir.mkdir(parents=True, exist_ok=True)
    covers = []
    with tempfile.TemporaryDirectory(prefix="auto-cover-") as tmp:
        for n, frame in enumerate(frames, start=1):
            frame_png = Path(tmp) / f"f{n}.png"
            Image.fromarray(grab(video, frame["at"])).save(frame_png)
            thumb = out_dir / "frames" / f"frame-{n:02d}.jpg"
            thumb.parent.mkdir(parents=True, exist_ok=True)
            Image.open(frame_png).convert("RGB").resize((270, 480)).save(thumb, quality=85)
            full = out_dir / "frames" / f"frame-{n:02d}-full.jpg"           # the clean frame for the Design canvas
            Image.open(frame_png).convert("RGB").save(full, quality=92)
            kind = layouts[(n - 1) % len(layouts)] if at is None and not layout else layouts[0]
            spec = build_spec(video, frame["at"], frame["face"], text, kind, brand, SIZES[0])
            result = render_cover(spec, frame_png, out_dir / f"cover-{n:02d}.png", frame["face"])
            spec_path = out_dir / f"cover-{n:02d}.json"
            spec_path.write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")
            covers.append({"number": n, "at": frame["at"], "layout": kind, "layout_ua": UA_LAYOUT[kind],
                           "frame": frame, "thumb": str(thumb), "frame_full": str(full), "spec": str(spec_path),
                           **{k: v for k, v in result.items() if k != "checks"}})
    report = {"version": 1, "title": text, "second_line": second_line, "title_source": "text" if text and not subtitles else "subtitles",
              "brand_source": brand.get("brand_source", "neutral"), "face_method": picked["method"],
              "face_found": picked.get("face_found", bool(frames[0].get("face"))),
              "grid": GRID, "grid_window": [GRID_TOP, GRID_BOTTOM], "covers": covers,
              "note": "Пропозиція: людина обирає кадр і править текст; у ролик — лише після cover-approve."}
    (out_dir / "auto-cover.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("suggest")
    s.add_argument("--input", required=True)
    s.add_argument("--subtitles")
    s.add_argument("--text")
    s.add_argument("--at", type=float)
    s.add_argument("--layout", choices=LAYOUTS)
    s.add_argument("--count", type=int, default=3)
    s.add_argument("--style", help="style config JSON (font/colour keys, as for subtitles)")
    s.add_argument("--output-dir", required=True)
    f = sub.add_parser("frames")
    f.add_argument("--input", required=True)
    f.add_argument("--count", type=int, default=6)
    f.add_argument("--output-dir", required=True)
    args = parser.parse_args(argv)
    video = Path(args.input).expanduser().resolve()
    out = Path(args.output_dir).expanduser().resolve()
    try:
        if args.cmd == "frames":
            from PIL import Image
            picked = pick_frames(video, count=max(1, min(12, args.count)))
            out.mkdir(parents=True, exist_ok=True)
            for n, item in enumerate(picked["chosen"], start=1):
                thumb = out / f"frame-{n:02d}.jpg"
                Image.fromarray(grab(video, item["at"])).resize((270, 480)).save(thumb, quality=85)
                item["thumb"] = str(thumb)
            picked.pop("samples")
            print(json.dumps(picked, ensure_ascii=False, indent=2))
            return 0
        subs = json.loads(Path(args.subtitles).read_text(encoding="utf-8")) if args.subtitles else None
        style = json.loads(Path(args.style).read_text(encoding="utf-8")) if args.style else None
        report = suggest(video, out, subtitles=subs, text=args.text, at=args.at, layout=args.layout,
                         count=max(1, min(6, args.count)), style=style)
    except (AutoCoverError, cs.CoverError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 1 if any(c["fail"] for c in report["covers"]) else 0


if __name__ == "__main__":
    raise SystemExit(main())
