#!/usr/bin/env python3
"""Завантажує відео за посиланням і готує матеріали для розбору.

Що робить (одна команда, без запитань):
  1. Перевіряє yt-dlp і ffmpeg; yt-dlp за потреби встановлює через pip.
  2. Забирає опис, автора, тривалість і субтитри (якщо є).
  3. Пробує один раз завантажити саме відео (до 720p). Якщо це пост із
     фотографіями (карусель Instagram тощо) — забирає всі слайди-зображення
     й складає їх у пронумерований аркуш.
  4. Якщо відео є: нарізає кадри (густіше в перші 3 секунди — це хук),
     складає їх у підписані аркуші-мозаїки й, якщо немає субтитрів,
     розпізнає мовлення (faster-whisper, якщо встановлений).
  5. Пише report.json і короткий підсумок: що вдалося, а чого ні.

Не обходить блокування сайтів, не входить в акаунти й не бере cookies.

Використання:
  python3 analyze_link.py URL [--out ПАПКА]
  python3 analyze_link.py /шлях/до/відео.mp4   (готовий файл)
  python3 analyze_link.py --cleanup ПАПКА
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SUB_LANGS = "uk,en,ru,pl,de,es,fr,.*orig"


def run(cmd, timeout=600):
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    return p.returncode, p.stdout, p.stderr


def add_tool_dirs():
    """pip ставить yt-dlp поруч із поточним Python (venv) або в ~/.local/bin —
    додаємо ці папки в PATH, інакше щойно встановлену програму не видно."""
    dirs = [Path(sys.executable).parent, Path.home() / ".local" / "bin"]
    path = os.environ.get("PATH", "").split(os.pathsep)
    for d in dirs:
        if str(d) not in path:
            path.insert(0, str(d))
    os.environ["PATH"] = os.pathsep.join(path)


def ensure_tools(notes):
    add_tool_dirs()
    if not shutil.which("yt-dlp"):
        notes.append("yt-dlp не було — встановлюю через pip")
        run([sys.executable, "-m", "pip", "install", "-q", "-U", "yt-dlp[default]"], 600)
        add_tool_dirs()
    ok_ytdlp = bool(shutil.which("yt-dlp"))
    ok_ffmpeg = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
    return ok_ytdlp, ok_ffmpeg


def base_ytdlp():
    cmd = ["yt-dlp", "--no-playlist", "--no-warnings", "--restrict-filenames"]
    # YouTube потребує JavaScript-середовища; Node.js підходить, якщо він є.
    if shutil.which("node") and not shutil.which("deno"):
        rc, out, _ = run(["yt-dlp", "--help"], 60)
        if "--js-runtimes" in out:
            cmd += ["--js-runtimes", "node"]
    return cmd


def short_error(stderr: str) -> str:
    lines = [l for l in (stderr or "").strip().splitlines() if l.strip()]
    errs = [l for l in lines if "ERROR" in l]
    return (errs[-1] if errs else (lines[-1] if lines else ""))[:300]


def srt_to_text(path: Path) -> str:
    out, last = [], None
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        s = line.strip()
        if not s or s.isdigit() or "-->" in s:
            continue
        s = re.sub(r"<[^>]+>", "", s)
        if s != last:
            out.append(s)
            last = s
    return " ".join(out)


def frame_times(duration: float) -> list[float]:
    times = {0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0}  # хук — густо
    if duration <= 60:
        step = 1.5
    else:
        step = max(2.0, (duration - 3) / 45)  # до ~50 кадрів на довге відео
    t = 3.0 + step
    while t < duration - 0.2:
        times.add(round(t, 1))
        t += step
    times.add(round(max(duration - 0.3, 0), 1))
    return sorted(x for x in times if x < max(duration, 0.1))


def extract_frames(video: Path, frames_dir: Path, duration: float):
    frames_dir.mkdir(parents=True, exist_ok=True)
    result = []
    for t in frame_times(duration):
        f = frames_dir / f"t_{int(t // 60):02d}m{t % 60:04.1f}s.jpg"
        rc, _, _ = run(["ffmpeg", "-v", "error", "-y", "-ss", f"{t}", "-i", str(video),
                        "-frames:v", "1", "-vf", "scale=480:-2", "-q:v", "4", str(f)], 120)
        if rc == 0 and f.exists():
            result.append((t, f))
    return result


def make_sheets(frames, out_dir: Path, per_sheet=12, cols=4, prefix="sheet", label_fn=None):
    try:
        from PIL import Image, ImageDraw, ImageFont
    except Exception:
        return []
    sheets = []
    font = None
    for cand in ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
                 "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
                 "C:/Windows/Fonts/arialbd.ttf"]:
        if os.path.exists(cand):
            font = ImageFont.truetype(cand, 22)
            break
    font = font or ImageFont.load_default()
    for i in range(0, len(frames), per_sheet):
        chunk = frames[i:i + per_sheet]
        imgs = [Image.open(f).convert("RGB") for _, f in chunk]
        w = max(im.width for im in imgs)
        h = max(im.height for im in imgs)
        rows = math.ceil(len(imgs) / cols)
        sheet = Image.new("RGB", (cols * w, rows * h), "white")
        d = ImageDraw.Draw(sheet)
        for k, ((t, _), im) in enumerate(zip(chunk, imgs)):
            x, y = (k % cols) * w, (k // cols) * h
            sheet.paste(im, (x, y))
            label = label_fn(t) if label_fn else f"{int(t // 60)}:{t % 60:04.1f}"
            d.rectangle([x, y, x + 92, y + 30], fill="black")
            d.text((x + 6, y + 3), label, fill="yellow", font=font)
        p = out_dir / f"{prefix}_{i // per_sheet + 1:02d}.jpg"
        sheet.save(p, quality=80)
        sheets.append(str(p))
    return sheets


def transcribe(media: Path):
    try:
        from faster_whisper import WhisperModel  # type: ignore
    except Exception:
        return None, "faster-whisper не встановлений — мовлення без субтитрів не розпізнано"
    try:
        model = WhisperModel("small", device="cpu", compute_type="int8")
        segs, info = model.transcribe(str(media), vad_filter=True)
        lines = [f"[{s.start:5.1f}–{s.end:5.1f}] {s.text.strip()}" for s in segs]
        if not lines:
            return None, "у звуці не знайдено мовлення (можливо, лише музика чи шуми)"
        return "\n".join(lines), f"розпізнано мовлення ({info.language})"
    except Exception as e:  # noqa: BLE001
        return None, f"розпізнати мовлення не вдалося: {e}"[:300]


IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp"}


def fetch_images(y, url: str, out: Path, report) -> bool:
    """Пост із фотографіями: забрати всі слайди як зображення (одна спроба)."""
    img_dir = out / "images"
    img_dir.mkdir(parents=True, exist_ok=True)
    cmd = [c for c in y if c != "--no-playlist"] + [
        "--yes-playlist", "--ignore-no-formats-error", "--skip-download", "--write-thumbnail",
        "-o", str(img_dir / "slide_%(playlist_index|1)03d.%(ext)s"), url]
    rc, _, err = run(cmd, 300)
    imgs = sorted(p for p in img_dir.iterdir() if p.suffix.lower() in IMAGE_EXT)
    if not imgs:
        shutil.rmtree(img_dir, ignore_errors=True)
        report["missing"].append(f"зображення поста не завантажились: {short_error(err)}")
        return False
    small = []
    try:
        from PIL import Image
        for i, f in enumerate(imgs, 1):
            im = Image.open(f).convert("RGB")
            im.thumbnail((540, 675))
            s = img_dir / f"preview_{i:03d}.jpg"
            im.save(s, quality=85)
            small.append((float(i), s))
    except Exception:  # noqa: BLE001
        small = []
    sheets = make_sheets(small, out, per_sheet=10, cols=5, prefix="slides",
                         label_fn=lambda t: f"#{int(t)}") if small else []
    report["got"]["images"] = {"count": len(imgs), "files": [str(p) for p in imgs], "sheets": sheets}
    report["notes"].append(f"це пост із зображеннями: завантажено слайдів — {len(imgs)}")
    return True


def analyze(url: str, out: Path) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    report = {"url": url, "folder": str(out), "notes": [], "got": {}, "missing": []}
    local = Path(url).expanduser()
    if local.is_file():
        # Готовий файл (з Drive чи надісланий у чат): yt-dlp не потрібен.
        ok_ffmpeg = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
        video = out / f"video{local.suffix.lower() or '.mp4'}"
        shutil.copy2(local, video)
        report["got"]["info"] = {"title": local.stem, "platform": "local file"}
        return process_video(report, out, video, 0.0, ok_ffmpeg)
    ok_ytdlp, ok_ffmpeg = ensure_tools(report["notes"])
    if not ok_ytdlp:
        report["missing"].append("yt-dlp не встановлюється — посилання не відкрити")
        return report
    y = base_ytdlp()

    # 1) Опис і субтитри (без відео)
    rc, _, err = run(y + ["--skip-download", "--write-info-json", "--write-subs", "--write-auto-subs",
                          "--sub-langs", SUB_LANGS, "--convert-subs", "srt",
                          "-o", str(out / "media.%(ext)s"), url], 300)
    info_file = out / "media.info.json"
    duration = 0.0
    is_multi = False
    if info_file.exists():
        info = json.loads(info_file.read_text(encoding="utf-8"))
        duration = float(info.get("duration") or 0)
        is_multi = info.get("_type") == "playlist"
        report["got"]["info"] = {
            "title": info.get("title"), "author": info.get("uploader") or info.get("channel"),
            "duration_sec": duration, "upload_date": info.get("upload_date"),
            "views": info.get("view_count"), "likes": info.get("like_count"),
            "description": (info.get("description") or "")[:4000],
            "platform": info.get("extractor_key"),
        }
    else:
        report["missing"].append(f"опис не отримано: {short_error(err)}")
        if re.search(r"login|log in|sign in|cookies|private", err, re.I):
            report["login_required"] = True

    subs = sorted(out.glob("media*.srt"))
    if subs:
        # перевага: оригінальна мова, потім uk/en
        pick = next((s for s in subs if "orig" in s.name), None) or subs[0]
        text = srt_to_text(pick)
        (out / "speech.txt").write_text(text, encoding="utf-8")
        report["got"]["speech"] = {"source": f"субтитри ({pick.name})", "file": str(out / "speech.txt"),
                                   "preview": text[:1500]}

    # 2) Саме відео — одна звичайна спроба, без обходу блокувань
    rc, _, err = run(y + ["-f", "bv*[height<=720]+ba/b[height<=720]/b", "--merge-output-format", "mp4",
                          "-o", str(out / "video.%(ext)s"), url], 900)
    video = next((p for p in out.glob("video.*") if p.suffix in {".mp4", ".mkv", ".webm", ".mov"}), None)
    msg = short_error(err)
    no_video = bool(re.search(r"no video formats", err or "", re.I))
    # Карусель/пост із фото: зображення беремо й тоді, коли відео в ньому теж є.
    got_images = fetch_images(y, url, out, report) if (no_video or is_multi or not video) else False
    if video:
        return process_video(report, out, video, duration, ok_ffmpeg)
    if got_images:
        report["no_video"] = True  # це не помилка: у пості лише фото
        (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        return report
    report["missing"].append(f"відео не завантажилось: {msg}")
    if re.search(r"403|forbidden|sign in|bot|login|cookies", msg, re.I):
        report["video_blocked"] = True
    return finish(report, out)


def process_video(report, out, video, duration, ok_ffmpeg):
    if not ok_ffmpeg:
        report["missing"].append("ffmpeg не встановлений — кадри не нарізано")
    else:
        if not duration:
            rc, o, _ = run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                            "-of", "default=nw=1:nk=1", str(video)], 60)
            duration = float(o.strip() or 0)
        frames = extract_frames(video, out / "frames", duration)
        sheets = make_sheets(frames, out)
        report["got"]["frames"] = {"count": len(frames), "folder": str(out / "frames"),
                                   "sheets": sheets,
                                   "hook_frames": [str(f) for t, f in frames if t <= 3.0]}
        rc, streams, _ = run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type",
                              "-of", "csv=p=0", str(video)], 60)
        report["got"]["has_audio"] = "audio" in streams
        if not report["got"]["has_audio"]:
            report["notes"].append("у відео немає звукової доріжки")
        elif "speech" not in report["got"]:
            text, note = transcribe(video)
            report["notes"].append(note)
            if text:
                (out / "speech.txt").write_text(text, encoding="utf-8")
                report["got"]["speech"] = {"source": "розпізнавання мовлення", "file": str(out / "speech.txt"),
                                           "preview": text[:1500]}
    return finish(report, out)


def finish(report, out):
    if "speech" not in report["got"]:
        report["missing"].append("тексту мовлення немає (ні субтитрів, ні розпізнавання)")
    (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("url", nargs="?")
    ap.add_argument("--out")
    ap.add_argument("--cleanup")
    a = ap.parse_args()
    if a.cleanup:
        p = Path(a.cleanup)
        if p.exists() and ((p / "report.json").exists() or p.name.startswith("video-link-")):
            shutil.rmtree(p, ignore_errors=True)
            print(f"Видалено: {p}")
        else:
            print("Не видаляю: це не папка video-link-analysis")
        return
    if not a.url:
        ap.error("потрібне посилання")
    out = Path(a.out) if a.out else Path(tempfile.mkdtemp(prefix="video-link-"))
    r = analyze(a.url, out)
    print(json.dumps(r, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
