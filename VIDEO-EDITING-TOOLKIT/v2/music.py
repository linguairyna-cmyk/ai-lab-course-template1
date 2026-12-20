"""REEL AI STUDIO V2 — automatic music choice, only when the person asked for music.

Background music is never added on its own (the rule of the studio). When the person asks for music, this module
picks it automatically and safely:

  1. Reads the reel: length after the cuts, how fast the speech is (words per second), how often the picture cuts,
     and the mood of the words (a small Ukrainian/English word list: energetic, calm, warm, fun, expert).
  2. Offers two ways, best first for Instagram:
     a) the Instagram music library — nothing is burned into the MP4; the result gives search words for that mood,
        Claude can look them up with Buffer's `search_instagram_audio` (read-only) and the person adds the track in
        Instagram when publishing. Instagram licenses this music; a track burned into the file can be muted or
        blocked, and business accounts may only use the royalty-free part of the library.
     b) a track burned into the MP4 — only from the person's own music folder, where every track has a licence the
        person entered (own recording, bought licence, CC0, CC BY with the author's credit). Tracks without a
        licence are never chosen. The folder is described by music.json (made by `music-scan`); tempo and loudness
        are measured, mood tags come from the person.
  3. For b), `render` mixes the track under the voice: fade in and out, looped if the reel is longer, and ducked
     (the music goes quieter while the person speaks) so every word stays clear.

What it does NOT do: compose or download music by itself, judge taste, cut music to the beat, or check any licence
on the internet. The licence is what the person wrote in music.json, and the person is responsible for it.
"""
from __future__ import annotations

import json
import math
import re
import subprocess
from pathlib import Path
from typing import Any

AUDIO_EXT = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus"}
CATALOG = "music.json"
SAFE_LICENCE = re.compile(r"^(own|licensed|cc0|public domain|pd|cc by(?! ?-?nc)(?! ?-?nd)[\w .-]*)", re.I)
CREDIT_NEEDED = re.compile(r"^cc by", re.I)

MOODS: dict[str, dict[str, Any]] = {
    "energetic": {"name": "енергійна", "bpm": (112, 132), "energy": "high",
                  "words": ["швидко", "секрет", "лайфхак", "топ", "вау", "круто", "бомба", "фішка", "запуск", "старт",
                            "знижка", "встигни", "терміново", "results", "hack", "secret", "fast"],
                  "instagram": ["upbeat pop", "energetic", "motivational upbeat", "trending upbeat"]},
    "calm": {"name": "спокійна", "bpm": (68, 92), "energy": "low",
             "words": ["спокійно", "повільно", "дихай", "тиша", "історія", "розповім", "відчуття", "вечір", "ранок",
                       "кава", "затишно", "calm", "slow", "story"],
             "instagram": ["lofi", "calm piano", "chill acoustic", "soft ambient"]},
    "warm": {"name": "тепла, натхненна", "bpm": (85, 108), "energy": "mid",
             "words": ["мрія", "вийде", "можеш", "підтримка", "віра", "натхнення", "люблю", "дякую", "серце",
                       "мрію", "вдячн", "разом", "dream", "believe", "love"],
             "instagram": ["inspiring acoustic", "warm piano", "feel good", "cinematic inspiring"]},
    "fun": {"name": "грайлива", "bpm": (100, 125), "energy": "high",
            "words": ["смішно", "мем", "жарт", "ахах", "хаха", "кринж", "лол", "прикол", "уявіть", "фейл",
                      "funny", "lol", "meme"],
             "instagram": ["funny", "quirky", "playful ukulele", "comedy"]},
    "expert": {"name": "зібрана, експертна", "bpm": (90, 112), "energy": "mid",
               "words": ["помилка", "правило", "граматика", "cae", "cpe", "іспит", "часи", "структура", "крок",
                         "пояснюю", "запам'ятай", "словник", "rule", "grammar", "exam", "mistake"],
               "instagram": ["corporate minimal", "focus beat", "minimal electronic", "study lofi"]},
}
ENERGY_DB = {"low": -24.0, "mid": -19.0, "high": -15.0}   # typical RMS of a track for each energy level


class MusicError(RuntimeError):
    pass


# ---------------------------------------------------------------------------- reading the reel (pure)

def words_of(transcript: dict[str, Any] | None, subtitles: list[dict[str, Any]] | None = None) -> list[str]:
    text = []
    for seg in (transcript or {}).get("segments", []) or []:
        text.append(str(seg.get("text", "")))
    for seg in subtitles or []:
        text.append(str(seg.get("text", "")))
    return re.findall(r"[\w'’]+", " ".join(text).lower())


def reel_profile(duration: float, words: list[str], cuts_count: int = 0, mood: str | None = None) -> dict[str, Any]:
    """Mood, pace and target tempo of a reel."""
    if duration <= 0:
        raise MusicError("reel duration must be positive")
    pace = len(words) / duration
    scores = {m: sum(1 for w in words for key in d["words"] if w.startswith(key)) for m, d in MOODS.items()}
    if pace >= 3.0:
        scores["energetic"] += 2
    elif pace <= 1.8 and words:
        scores["calm"] += 2
    if cuts_count / duration >= 0.5:
        scores["energetic"] += 1
    if mood:
        if mood not in MOODS:
            raise MusicError(f"mood must be one of {', '.join(MOODS)}")
        chosen, why = mood, "настрій обрала людина"
    else:
        chosen = max(scores, key=lambda m: (scores[m], m == "warm"))
        why = (f"слова й темп мовлення ({pace:.1f} сл/с)" if scores[chosen] else
               f"нейтральний текст, темп {pace:.1f} сл/с — тепла музика як найбезпечніша")
        if not any(scores.values()):
            chosen = "warm"
    d = MOODS[chosen]
    return {"duration": round(duration, 2), "words_per_second": round(pace, 2), "mood": chosen, "mood_name": d["name"],
            "why": why, "target_bpm": list(d["bpm"]), "energy": d["energy"], "scores": scores,
            "instagram_queries": d["instagram"]}


# ---------------------------------------------------------------------------- measuring tracks

def decode(path: Path, rate: int = 11025, seconds: float = 90.0):
    import numpy as np
    out = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-t", f"{seconds}", "-i", str(path),
                          "-ac", "1", "-ar", str(rate), "-f", "f32le", "-"], capture_output=True)
    if out.returncode:
        raise MusicError(f"could not read {path.name}: {out.stderr.decode(errors='ignore').strip()[:200]}")
    return np.frombuffer(out.stdout, dtype=np.float32), rate


def duration_of(path: Path) -> float:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)],
                         capture_output=True, text=True)
    try:
        return float(json.loads(out.stdout)["format"]["duration"])
    except (KeyError, ValueError, json.JSONDecodeError) as exc:
        raise MusicError(f"could not read the length of {path.name}") from exc


def tempo(samples, rate: int) -> float | None:
    """Beats per minute from the onset envelope's autocorrelation (60–180 BPM). None for beatless audio."""
    import numpy as np
    hop = 256
    n = len(samples) // hop
    if n < 200:
        return None
    frames = samples[: n * hop].reshape(n, hop)
    env = np.sqrt((frames ** 2).mean(axis=1) + 1e-12)
    onset = np.maximum(0.0, np.diff(np.log(env + 1e-6)))
    if float(np.percentile(onset, 99)) < 0.3:   # no clear attacks (pads, drones): no tempo to match
        return None
    onset = np.convolve(onset, np.hanning(5), mode="same")   # beats between envelope frames still line up
    onset = onset - onset.mean()
    fps = rate / hop
    ac = np.correlate(onset, onset, mode="full")[len(onset) - 1:]
    lo, hi = int(fps * 60 / 180), int(fps * 60 / 60)
    if hi >= len(ac):
        return None
    lags = np.arange(lo, hi + 1)
    bpm = 60.0 * fps / lags
    weight = np.exp(-0.5 * (np.log2(bpm / 110.0) / 0.9) ** 2)   # mild preference for common tempos
    score = ac[lo:hi + 1] * weight
    best = int(np.argmax(score))
    if ac[lo + best] <= 0.05 * ac[0]:
        return None
    lag = float(lo + best)
    if 0 < best < len(score) - 1:   # parabolic peak: tempo finer than one envelope frame
        a, b, c = score[best - 1], score[best], score[best + 1]
        denom = a - 2 * b + c
        if denom < 0:
            lag += 0.5 * (a - c) / denom
    return round(60.0 * fps / lag, 1)


def loudness_db(samples) -> float:
    import numpy as np
    if len(samples) == 0:
        return -90.0
    return round(float(20 * math.log10(float(np.sqrt((samples ** 2).mean())) + 1e-9)), 1)


def energy_level(db: float) -> str:
    return "low" if db < -21.5 else ("high" if db > -17.0 else "mid")


def scan(folder: Path) -> dict[str, Any]:
    """Measure every track in the folder; keep what the person wrote in music.json (licence, credit, moods)."""
    folder = Path(folder)
    if not folder.is_dir():
        raise MusicError(f"music folder not found: {folder}")
    path = folder / CATALOG
    old = {t["file"]: t for t in json.loads(path.read_text(encoding="utf-8")).get("tracks", [])} if path.is_file() else {}
    tracks = []
    for f in sorted(p for p in folder.iterdir() if p.suffix.lower() in AUDIO_EXT):
        samples, rate = decode(f)
        db = loudness_db(samples)
        entry = {"file": f.name, "title": f.stem, "licence": "", "credit": "", "moods": [],
                 **old.get(f.name, {})}
        entry.update({"duration": round(duration_of(f), 2), "bpm": tempo(samples, rate), "loudness_db": db,
                      "energy": energy_level(db)})
        tracks.append(entry)
    doc = {"version": 1, "note": "licence: own | licensed (where/receipt) | CC0 | CC BY 4.0 (+ credit). "
                                 "moods: energetic, calm, warm, fun, expert. Tracks without a licence are never used.",
           "tracks": tracks}
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    return doc


# ---------------------------------------------------------------------------- choosing

def licence_ok(track: dict[str, Any]) -> tuple[bool, str]:
    lic = str(track.get("licence", "")).strip()
    if not lic:
        return False, "немає ліцензії в music.json"
    if not SAFE_LICENCE.match(lic):
        return False, f"ліцензія «{lic}» не дозволяє використання в рекламі курсу (NC/ND чи невідома)"
    if CREDIT_NEEDED.match(lic) and not str(track.get("credit", "")).strip():
        return False, "CC BY без автора (credit) — додай автора в music.json"
    return True, lic


def score_track(track: dict[str, Any], prof: dict[str, Any]) -> tuple[float, list[str]]:
    why = []
    s = 0.0
    moods = [m.lower() for m in track.get("moods", [])]
    if prof["mood"] in moods:
        s += 3
        why.append(f"настрій «{MOODS[prof['mood']]['name']}» збігається")
    elif moods:
        s -= 1
        why.append("інший настрій у тегах")
    lo, hi = prof["target_bpm"]
    bpm = track.get("bpm")
    if bpm:
        fits = [b for b in (bpm, bpm * 2, bpm / 2) if lo <= b <= hi]
        if fits:
            s += 2
            why.append(f"темп {bpm:g} BPM пасує")
        else:
            gap = min(abs(bpm - lo), abs(bpm - hi)) / max(lo, 1)
            s += max(-1.5, 1 - gap * 6)
            why.append(f"темп {bpm:g} BPM (бажано {lo}–{hi})")
    if track.get("energy") == prof["energy"]:
        s += 1
        why.append("енергія пасує")
    if float(track.get("duration", 0)) >= prof["duration"]:
        s += 0.5
    else:
        why.append("коротший за ролик — зациклиться")
    return round(s, 2), why


def pick(folder: Path | None, prof: dict[str, Any], top: int = 3) -> dict[str, Any]:
    result: dict[str, Any] = {"profile": prof, "instagram": {
        "how": "Найкраще для Instagram: додати трек у самому Instagram під час публікації (бібліотека Meta, "
               "ліцензована). У MP4 музику тоді не вшиваємо.",
        "search": prof["instagram_queries"]}, "tracks": [], "skipped": []}
    if folder is None:
        return result
    path = Path(folder) / CATALOG
    if not path.is_file():
        raise MusicError(f"{path} not found: run `v2_toolkit.py music-scan --folder {folder}` first")
    tracks = json.loads(path.read_text(encoding="utf-8")).get("tracks", [])
    ranked = []
    for t in tracks:
        ok, why = licence_ok(t)
        if not ok or not (Path(folder) / t["file"]).is_file():
            result["skipped"].append({"file": t["file"], "why": why if not ok else "файлу немає"})
            continue
        sc, reasons = score_track(t, prof)
        ranked.append((sc, t, reasons))
    ranked.sort(key=lambda x: -x[0])
    for sc, t, reasons in ranked[:top]:
        result["tracks"].append({"file": t["file"], "title": t.get("title", t["file"]), "score": sc,
                                 "why": reasons, "licence": t["licence"], "credit": t.get("credit", ""),
                                 "plan": plan_block(Path(folder) / t["file"], t, prof)})
    return result


def plan_block(path: Path, track: dict[str, Any], prof: dict[str, Any]) -> dict[str, Any]:
    level = {"low": -14.0, "mid": -17.0, "high": -20.0}.get(track.get("energy", "mid"), -17.0)
    return {"file": str(path), "title": track.get("title", path.stem), "licence": track.get("licence", ""),
            "credit": track.get("credit", ""), "start": 0.0, "gain_db": level, "duck": True,
            "fade_in": 0.8, "fade_out": 1.5, "requested_by_person": False}


# ---------------------------------------------------------------------------- the render side

def validate_plan(raw: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise MusicError("plan.music must be an object (see music.py)")
    if raw.get("requested_by_person") is not True:
        raise MusicError("plan.music: background music is added only when the person asked for it in this reel — "
                         "set \"requested_by_person\": true only after that")
    path = Path(str(raw.get("file", ""))).expanduser()
    if not path.is_file():
        raise MusicError(f"plan.music: music file not found: {path}")
    ok, why = licence_ok(raw)
    if not ok:
        raise MusicError(f"plan.music: {why}")
    out = {"file": str(path.resolve()), "title": str(raw.get("title", path.stem)), "licence": why,
           "credit": str(raw.get("credit", "")), "start": float(raw.get("start", 0.0)),
           "gain_db": float(raw.get("gain_db", -17.0)), "duck": bool(raw.get("duck", True)),
           "fade_in": float(raw.get("fade_in", 0.8)), "fade_out": float(raw.get("fade_out", 1.5))}
    if not -40.0 <= out["gain_db"] <= -6.0:
        raise MusicError("plan.music.gain_db must be between -40 and -6 dB (music under the voice)")
    if out["start"] < 0 or not 0 <= out["fade_in"] <= 5 or not 0 <= out["fade_out"] <= 8:
        raise MusicError("plan.music: start >= 0, fade_in 0–5 s, fade_out 0–8 s")
    return out


def input_args(m: dict[str, Any], duration: float) -> list[str]:
    # looped so a short track covers the whole reel; the start offset is inside the track
    return ["-stream_loop", "-1", "-ss", f"{m['start']:.3f}", "-i", m["file"]]


def mix_chain(voice_label: str, index: int, m: dict[str, Any], duration: float, out_label: str) -> list[str]:
    """Filter parts: the track trimmed to the reel, faded, at gain_db, ducked under the voice, mixed with it."""
    fo = min(m["fade_out"], duration / 3)
    fi = min(m["fade_in"], duration / 3)
    music = (f"[{index}:a]aresample=48000,aformat=channel_layouts=stereo,atrim=duration={duration:.3f},"
             f"asetpts=PTS-STARTPTS,volume={m['gain_db']:.1f}dB,"
             f"afade=t=in:st=0:d={fi:.2f},afade=t=out:st={max(0.0, duration - fo):.3f}:d={fo:.2f}[mus]")
    parts = [music]
    if m["duck"]:
        parts.append(f"[{voice_label}]asplit=2[mvoice][mkey]")
        parts.append("[mus][mkey]sidechaincompress=threshold=0.02:ratio=6:attack=25:release=400:knee=4[musd]")
        parts.append(f"[mvoice][musd]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[{out_label}]")
    else:
        parts.append(f"[{voice_label}][mus]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[{out_label}]")
    return parts


def render_note(m: dict[str, Any]) -> str:
    credit = f"; credit in the caption: {m['credit']}" if m["credit"] else ""
    return (f"Music: {m['title']} ({m['licence']}{credit}) at {m['gain_db']:+.0f} dB"
            + (", ducked under the voice" if m["duck"] else "") + " — listen to the whole reel before sending")
