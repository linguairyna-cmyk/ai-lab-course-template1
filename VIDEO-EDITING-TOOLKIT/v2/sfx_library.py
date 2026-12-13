#!/usr/bin/env python3
"""REEL AI STUDIO V2 — the AI LAB sound library and its rules «коли який звук».

The sounds are the course owner's own recordings, shared with every AI LAB participant
as one ZIP archive on Google Drive («Усі, хто має посилання»). The audio files are never
committed: `setup` downloads the archive (link only, no Google account), checks every
file against the SHA-256 pinned in sfx-catalog.json and prepares it once: silence before
the sound cut, trimmed to the group's length with a fade-out, peak -1 dBFS, 48 kHz
stereo 16-bit WAV.

Edit plan (times on the output timeline, after cuts):

  "sfx": [{"sound": "whoosh-fast", "at": 3.2},                   # a group: variants rotate
          {"sound": "keyboard", "at": 6.0, "length": 1.4},       # cut to the typing time
          {"sound": "chime-02", "at": 9.1, "level": "normal"}]   # one exact variant

`level` is very_quiet | quiet | normal | accent (default: the group's level); `db`
(-40…-6) sets the gain exactly instead. The rules approved by the owner are checked
before every render (check_rules): one sound per 2.5 s at most, no sound inside a word
the voice emphasised, one bass-drop per video, glitch + glass + fail at most two, never the
same file twice in a row. `"rule_ok": true` on an event records that the person
explicitly approved breaking a rule for that one sound.

A second, CC0 library sits next to the owner's (v2/sfx-catalog-cc0.json): sounds from Kenney's original packs
(kenney.nl, CC0 1.0). Its groups start with «cc0-»; the same rules, levels and preparation apply. `setup` takes each
archive of the packs from the project's files (REEL_SFX_PACKS, default /mnt/project-files/sound-packs/) or else from
the owner's Drive link (kenney.nl refuses programs, so the owner downloaded the packs once), checks the archive's
SHA-256 and every file's own SHA-256.

Extra sounds (names starting with «x-») live per job in job/sfx-extra/: each one is a prepared WAV plus
an entry in job/sfx-extra/catalog.json with its source, author and licence (made by the Skill
«extra-sfx»: Openverse, earshot, uisfx). They follow the same rules; a sound
whose licence asks for credit is printed as a «Credit:» line by the render. No catalog — no extras.

Commands:
  setup    download, verify and prepare the library (cloud session only)
  list     the groups, when to use them, how many sounds are installed
  suggest  draft sounds for the events the edit plan shows (inserts, titles, hook)
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
CATALOG = HERE / "sfx-catalog.json"
# the CC0 library (Kenney packs); REEL_SFX_CC0_CATALOG only points tests at a synthetic one
CC0_CATALOG = Path(os.environ.get("REEL_SFX_CC0_CATALOG") or HERE / "sfx-catalog-cc0.json")
CC0_PREFIX = "cc0-"
PACKS_DIR = Path(os.environ.get("REEL_SFX_PACKS") or "/mnt/project-files/sound-packs")
# REEL_SFX_LIBRARY only points tests at a folder of synthetic stand-ins
LIBRARY_DIR = Path(os.environ.get("REEL_SFX_LIBRARY") or HERE.parent / "assets" / "sound-effects" / "library")
# per-job extra sounds (Openverse, earshot, uisfx) with their licences; REEL_SFX_EXTRA points tests elsewhere
EXTRA_DIR = Path(os.environ.get("REEL_SFX_EXTRA") or HERE.parent / "job" / "sfx-extra")
EXTRA_PREFIX = "x-"
EXTRA_MAX_SECONDS = 4.0
CACHE_DIR = Path.home() / ".cache" / "ai-lab-video" / "sfx"
DB_RANGE = (-40.0, -6.0)
PEAK_DB = -1.0
MAX_EVENTS = 80
HOOK_WINDOW = 3.0
WHOOSH_LEAD = 0.25
EMPHASIS = {"gold", "script", "gold_script"}


class SfxError(RuntimeError):
    pass


def load_cc0_catalog() -> dict[str, Any] | None:
    if not CC0_CATALOG.is_file():
        return None
    return json.loads(CC0_CATALOG.read_text(encoding="utf-8"))


def load_catalog(include_cc0: bool = True) -> dict[str, Any]:
    """The owner's library, plus the CC0 library's packs, groups and sounds (marked "library": "cc0")."""
    catalog = json.loads(CATALOG.read_text(encoding="utf-8"))
    for g in catalog["groups"]:
        g.setdefault("library", "own")
    cc0 = load_cc0_catalog() if include_cc0 else None
    if cc0:
        own = {g["id"] for g in catalog["groups"]}
        for g in cc0["groups"]:
            if not g["id"].startswith(CC0_PREFIX) or g["id"] in own:
                raise SfxError(f"{CC0_CATALOG.name}: group '{g['id']}' must start with '{CC0_PREFIX}' and be new")
            catalog["groups"].append({**g, "library": "cc0", "licence": cc0["licence"], "author": cc0["author"]})
        catalog["sounds"] += [{**s, "library": "cc0"} for s in cc0["sounds"]]
        catalog["packs"] = {p["id"]: p for p in cc0["packs"]}
        catalog["cc0_archive"] = cc0["archive"]
    return catalog


def groups_by_id(catalog: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {g["id"]: g for g in catalog["groups"]}


def variants(catalog: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {g["id"]: [] for g in catalog["groups"]}
    for s in catalog["sounds"]:
        out[s["group"]].append(s)
    return out


def sound_path(sound_id: str, library: Path = LIBRARY_DIR) -> Path:
    return library / f"{sound_id}.wav"


def load_extra(extra: Path | None = None) -> dict[str, dict[str, Any]]:
    """{id: entry} of the job's extra sounds (job/sfx-extra/catalog.json); {} when there is none."""
    folder = EXTRA_DIR if extra is None else extra
    path = folder / "catalog.json"
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SfxError(f"{path}: cannot read the extra sounds catalog ({exc})") from None
    out = {}
    for entry in data.get("sounds", []):
        sid = str(entry.get("id", ""))
        if not re.fullmatch(r"x-[a-z0-9][a-z0-9-]{0,40}", sid):
            raise SfxError(f"{path}: bad extra sound id '{sid}' (x-, then a-z, 0-9, -)")
        if not entry.get("license") or not entry.get("source"):
            raise SfxError(f"{path}: extra sound '{sid}' has no source or licence recorded")
        out[sid] = entry
    return out


# ---------------------------------------------------------------- plan -> events

def resolve_events(raw: list[Any], output_duration: float, library: Path = LIBRARY_DIR,
                   extra: Path | None = None) -> list[dict[str, Any]]:
    """Validate plan.sfx and return [{sound, group, path, at, db, volume, length, rule_ok}] sorted by time.

    A group name picks its variants in turn (deterministic), so the same file never plays twice in a row
    when the group has more than one. Only names are accepted (the catalog, or «x-» extras recorded with their
    licence in job/sfx-extra/catalog.json): V2 mixes no other sound files."""
    if not isinstance(raw, list):
        raise SfxError("plan.sfx must be a list")
    if len(raw) > MAX_EVENTS:
        raise SfxError(f"plan.sfx has {len(raw)} sounds; the limit is {MAX_EVENTS}")
    catalog = load_catalog()
    groups, by_group = groups_by_id(catalog), variants(catalog)
    by_id = {s["id"]: s for s in catalog["sounds"]}
    levels = catalog["levels"]
    extra_dir = EXTRA_DIR if extra is None else extra
    extras = load_extra(extra_dir) if any(isinstance(i, dict) and str(i.get("sound", "")).startswith(EXTRA_PREFIX)
                                          for i in raw) else {}
    items = []
    for index, item in enumerate(raw, start=1):
        if not isinstance(item, dict):
            raise SfxError(f"Sound {index}: must be an object")
        if "path" in item:
            raise SfxError(f"Sound {index}: V2 takes only library sounds by name ('sound'), not file paths")
        unknown = set(item) - {"sound", "at", "level", "db", "length", "rule_ok", "note"}
        if unknown:
            raise SfxError(f"Sound {index}: unknown field(s) {', '.join(sorted(unknown))}")
        name = str(item.get("sound", ""))
        if name.startswith(EXTRA_PREFIX):
            if name not in extras:
                raise SfxError(f"Sound {index}: extra sound '{name}' is not in {extra_dir / 'catalog.json'}")
        elif name not in groups and name not in by_id:
            raise SfxError(f"Sound {index}: unknown sound '{name}'. "
                           "Run: python3 VIDEO-EDITING-TOOLKIT/v2/sfx_library.py list")
        try:
            at = float(item["at"])
        except (KeyError, TypeError, ValueError) as exc:
            raise SfxError(f"Sound {index} ({name}): 'at' must be a number") from exc
        if not 0 <= at < output_duration:
            raise SfxError(f"Sound {index} ({name}): at={at:.2f}s is outside the edited video (0–{output_duration:.2f}s)")
        items.append((at, index, name, item))
    items.sort(key=lambda x: (x[0], x[1]))
    turn: dict[str, int] = {}
    events = []
    for at, index, name, item in items:
        credit = None
        if name in extras:  # one file, its own group; level and length limits from its entry
            entry = extras[name]
            sound = {"id": name, "group": name}
            group = {"id": name, "level": str(entry.get("level", "normal")),
                     "max_seconds": float(entry.get("max_seconds", EXTRA_MAX_SECONDS))}
            if entry.get("attribution_required"):
                credit = str(entry.get("attribution") or f"{entry.get('title')} — {entry.get('creator')} ({entry['license']})")
        elif name in groups:
            pool = by_group[name]
            sound = pool[turn.get(name, 0) % len(pool)]
            turn[name] = turn.get(name, 0) + 1
        else:
            sound = by_id[name]
        if name not in extras:
            group = groups[sound["group"]]
        if "db" in item:
            try:
                db = float(item["db"])
            except (TypeError, ValueError) as exc:
                raise SfxError(f"Sound {index} ({name}): db must be a number") from exc
            if not DB_RANGE[0] <= db <= DB_RANGE[1]:
                raise SfxError(f"Sound {index} ({name}): db must be between {DB_RANGE[0]:.0f} and {DB_RANGE[1]:.0f}")
        else:
            level = str(item.get("level", group["level"]))
            if level not in levels:
                raise SfxError(f"Sound {index} ({name}): level must be one of {', '.join(levels)}")
            db = float(levels[level])
        length = None
        if "length" in item:
            try:
                length = float(item["length"])
            except (TypeError, ValueError) as exc:
                raise SfxError(f"Sound {index} ({name}): length must be a number of seconds") from exc
            if not 0.1 <= length <= float(group["max_seconds"]):
                raise SfxError(f"Sound {index} ({name}): length must be 0.1–{group['max_seconds']} s")
        path = sound_path(sound["id"], extra_dir if name in extras else library)
        events.append({"sound": sound["id"], "group": group["id"], "path": path,
                       "at": at, "db": db, "volume": round(10 ** (db / 20), 4), "length": length,
                       "rule_ok": bool(item.get("rule_ok", False)), "credit": credit})
    missing_extra = sorted({e["sound"] for e in events if e["sound"] in extras and not e["path"].is_file()})
    if missing_extra:
        raise SfxError("Extra sound file(s) missing in " + str(extra_dir) + ": " + ", ".join(missing_extra))
    missing = sorted({e["sound"] for e in events if not e["path"].is_file()})
    if missing:
        raise SfxError("Sound library is not installed (" + ", ".join(missing[:5]) + ("…" if len(missing) > 5 else "")
                       + "). Run: python3 VIDEO-EDITING-TOOLKIT/v2/sfx_library.py setup")
    return events


def emphasis_spans(word_timings: list[dict[str, Any]], to_output) -> list[tuple[float, float, str]]:
    """Output-time spans of the words the voice emphasised (gold/script parts of the approved subtitles)."""
    spans = []
    for segment in word_timings:
        for tok in segment["tokens"]:
            if tok.get("style") in EMPHASIS and "start" in tok:
                spans.append((to_output(float(tok["start"])), to_output(float(tok["end"])), str(tok["text"])))
    return spans


def check_rules(events: list[dict[str, Any]], spans: list[tuple[float, float, str]] | None = None,
                catalog: dict[str, Any] | None = None) -> list[str]:
    """The approved rules «коли який звук». Returns problems in Ukrainian; events with rule_ok are exempt."""
    catalog = catalog or load_catalog()
    rules, counts = catalog["rules"], {g: len(v) for g, v in variants(catalog).items()}
    problems = []
    gap = float(rules["min_gap_seconds"])
    for prev, cur in zip(events, events[1:]):
        if cur["rule_ok"] or prev["rule_ok"]:
            continue
        if cur["at"] - prev["at"] < gap:
            problems.append(f"{cur['at']:.2f} с: «{cur['sound']}» ближче ніж {gap:g} с до «{prev['sound']}» ({prev['at']:.2f} с)")
        if cur["sound"] == prev["sound"] and counts.get(cur["group"], 1) > 1:
            problems.append(f"{cur['at']:.2f} с: той самий файл «{cur['sound']}» двічі підряд")
    for spec, limit in rules["max_per_video"].items():
        members = set(spec.split("+"))
        hits = [e for e in events if e["group"] in members and not e["rule_ok"]]
        if len(hits) > limit:
            problems.append(f"{' + '.join(sorted(members))}: {len(hits)} рази, можна не більше {limit} на ролик")
    for e in events:
        if e["rule_ok"]:
            continue
        for start, end, word in spans or []:
            if start + 0.05 < e["at"] < end:
                problems.append(f"{e['at']:.2f} с: «{e['sound']}» посеред виділеного слова «{word}»")
                break
    return problems


def suggest(plan: dict[str, Any], output_duration: float, first_subtitle_at: float | None = None,
            spans: list[tuple[float, float, str]] | None = None) -> list[dict[str, Any]]:
    """Draft plan.sfx for the events the edit plan shows (rows 1–4 of the approved system).

    Priority when two would be closer than the minimum gap: hook > full-screen insert > card > title.
    Sounds that would land inside an emphasised word are moved to the word's start. A draft only:
    the person approves it in the Sound Design Plan."""
    catalog = load_catalog()
    gap = float(catalog["rules"]["min_gap_seconds"])
    candidates = []
    if first_subtitle_at is not None and first_subtitle_at <= HOOK_WINDOW:
        candidates.append((0, max(0.0, first_subtitle_at), "bass-drop", "хук — головна фраза на початку"))
    for item in plan.get("inserts", []):
        start = float(item["start"])
        if item.get("mode") == "full":
            candidates.append((1, max(0.0, start - WHOOSH_LEAD), "whoosh-fast", "вставка на весь екран"))
        else:
            candidates.append((2, start, "click-cyber", "картка поверх кадру"))
    for title in plan.get("titles", []):
        if str(title.get("text", "")).strip():
            candidates.append((3, float(title["start"]), "frame-click", f"напис «{str(title['text'])[:30]}»"))
    chosen: list[tuple[int, float, str, str]] = []
    for cand in sorted(candidates):
        prio, at, group, why = cand
        for start, end, _word in spans or []:
            if start + 0.05 < at < end:
                at = start
        if at >= output_duration:
            continue
        if all(abs(at - c[1]) >= gap for c in chosen):
            chosen.append((prio, at, group, why))
    return [{"sound": g, "at": round(at, 2), "note": why} for _p, at, g, why in sorted(chosen, key=lambda c: c[1])]


# ---------------------------------------------------------------- setup

def _drive_module():
    spec = importlib.util.spec_from_file_location("drive_fetch", HERE.parent / "scripts" / "drive_fetch.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("drive_fetch", module)  # its dataclasses look the module up by name
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return sys.modules["drive_fetch"]


def download_archive(url: str, target: Path) -> None:
    """The shared archive by its Drive link («Усі, хто має посилання»): no Google account, OAuth or keys."""
    drive = _drive_module()

    def probe(path: Path) -> dict[str, Any]:
        if not zipfile.is_zipfile(path):
            raise drive.DriveNotMediaError("За посиланням не ZIP-архів зі звуками.")
        return {"zip": True}

    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        drive.DriveFetcher(log=lambda _m: None).download(url, target, overwrite=True, max_bytes=1024 * 1024 * 1024,
                                                         repo_root=drive.REPO_ROOT, probe=probe)
    except drive.DriveError as exc:
        raise SfxError(f"Архів зі звуками не завантажився: {exc}") from None


def _media(path: Path, what: str) -> float:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True)
    try:
        return float(out.stdout.strip())
    except ValueError:
        raise SfxError(f"Cannot read {what}") from None


def _peak_db(path: Path) -> float:
    """True float peak (astats); volumedetect stops at 0 dBFS and some MP3s decode above it."""
    out = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-af",
                          "astats=measure_perchannel=none:measure_overall=Peak_level", "-f", "null", "-"],
                         capture_output=True, text=True).stderr
    match = re.search(r"Peak level dB:\s*(-?[\d.]+|-inf)", out)
    if not match or match.group(1) == "-inf":
        raise SfxError(f"Cannot measure the peak of {path.name}")
    return float(match.group(1))


def prepare(original: Path, target: Path, start: float, max_seconds: float, fade_only_if_cut: bool = False) -> float:
    """Cut silence before the sound, trim to max_seconds, peak -1 dBFS, fade-out, 48 kHz stereo 16-bit WAV.

    fade_only_if_cut (CC0 library): a sound that ends by itself before max_seconds keeps its own ending, so rising
    sounds whose loudest moment is at the end are not faded below -1 dBFS."""
    with tempfile.TemporaryDirectory(prefix="sfx-") as temp:
        flat = Path(temp) / "flat.wav"
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{start:.3f}", "-i", str(original),
                        "-t", f"{max_seconds:.3f}", "-ar", "48000", "-ac", "2", "-c:a", "pcm_f32le", str(flat)], check=True)
        duration = _media(flat, original.name)
        gain = PEAK_DB - _peak_db(flat)
        fade = min(0.15, duration * 0.25)
        keep_end = fade_only_if_cut and _media(original, original.name) - start < max_seconds - 0.01
        target.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(flat), "-af",
                        f"volume={gain:.3f}dB" + ("" if keep_end else f",afade=t=out:st={max(0.0, duration - fade):.3f}:d={fade:.3f}"),
                        "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", "-map_metadata", "-1", str(target)], check=True)
    return gain


def _cc0_archive(catalog: dict[str, Any], packs: Path, cache: Path) -> Path:
    """The CC0 archive with the pinned SHA-256: from the project's files, the cache, or the owner's Drive link
    («Усі, хто має посилання»; kenney.nl itself refuses programs). Any other file is refused."""
    spec = catalog["cc0_archive"]
    for path in (packs / spec["file"], cache / spec["file"]):
        if path.is_file() and sha256_file(path) == spec["sha256"]:
            return path
    if not spec.get("url"):
        raise SfxError(f"{spec['file']} not found in {packs}")
    target = cache / spec["file"]
    download_archive(spec["url"], target)
    if sha256_file(target) != spec["sha256"]:
        raise SfxError(f"{target.name} from the Drive link is not the pinned archive (SHA-256 differs)")
    return target


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def setup_cc0(todo: list[dict[str, Any]], catalog: dict[str, Any], library: Path, packs: Path, cache: Path,
              result: dict[str, list[str]]) -> None:
    groups = groups_by_id(catalog)
    try:
        zpath = _cc0_archive(catalog, packs, cache)
    except SfxError as exc:
        print(f"WARNING: CC0 library not installed: {exc}", file=sys.stderr)
        result["failed"] += [s["id"] for s in todo]
        return
    with zipfile.ZipFile(zpath) as zf, tempfile.TemporaryDirectory(prefix="sfx-cc0-") as temp:
        names = set(zf.namelist())
        for sound in todo:
            try:
                if sound["original"] not in names:
                    raise SfxError(f"{sound['original']} is not in {zpath.name}")
                data = zf.read(sound["original"])
                if hashlib.sha256(data).hexdigest() != sound["sha256"]:
                    raise SfxError(f"{sound['original']}: SHA-256 mismatch")
                original = Path(temp) / ("orig" + Path(sound["original"]).suffix.lower())
                original.write_bytes(data)
                prepare(original, sound_path(sound["id"], library), float(sound["start"]),
                        float(groups[sound["group"]]["max_seconds"]), fade_only_if_cut=True)
                result["installed"].append(sound["id"])
            except Exception as exc:
                print(f"WARNING: sound {sound['id']} not installed: {exc}", file=sys.stderr)
                result["failed"].append(sound["id"])


def setup(library: Path = LIBRARY_DIR, cache: Path = CACHE_DIR, archive: Path | None = None,
          force: bool = False, only: str | None = None, packs: Path | None = None) -> dict[str, list[str]]:
    """Install the owner's library («own», the Drive archive) and the CC0 library («cc0», Kenney packs)."""
    if not shutil.which("ffmpeg"):
        raise SfxError("ffmpeg is required: run bash VIDEO-EDITING-TOOLKIT/scripts/setup_cloud_environment.sh")
    catalog = load_catalog()
    groups = groups_by_id(catalog)
    wanted = [s for s in catalog["sounds"] if only in (None, s.get("library", "own"))]
    todo_all = [s for s in wanted if force or not sound_path(s["id"], library).is_file()]
    result: dict[str, list[str]] = {"installed": [], "skipped": [s["id"] for s in wanted if s not in todo_all],
                                    "failed": []}
    cc0_todo = [s for s in todo_all if s.get("library") == "cc0"]
    if cc0_todo:
        setup_cc0(cc0_todo, catalog, library, Path(packs) if packs else PACKS_DIR, cache, result)
    todo = [s for s in todo_all if s.get("library", "own") == "own"]
    if not todo:
        return result
    if archive is None:
        archive = cache / "sounds.zip"
        if force or not archive.is_file():
            download_archive(catalog["source"]["url"], archive)
    with zipfile.ZipFile(archive) as zf:
        if hashlib.sha256(archive.read_bytes()).hexdigest() != catalog["source"].get("archive_sha256"):
            print("NOTE: the archive differs from the one the catalog was made from; every sound is still checked "
                  "by its own SHA-256.", file=sys.stderr)
        index = {n: n for n in zf.namelist()}
        root = catalog["source"]["archive_root"].rstrip("/") + "/"
        with tempfile.TemporaryDirectory(prefix="sfx-orig-") as temp:
            for sound in todo:
                try:
                    member = index.get(root + sound["original"])
                    if member is None:
                        raise SfxError(f"{sound['original']} is not in the archive")
                    data = zf.read(member)
                    if hashlib.sha256(data).hexdigest() != sound["sha256"]:
                        raise SfxError(f"{sound['original']} changed in the archive (SHA-256 mismatch)")
                    original = Path(temp) / ("orig" + Path(sound["original"]).suffix.lower())
                    original.write_bytes(data)
                    prepare(original, sound_path(sound["id"], library), float(sound["start"]),
                            float(groups[sound["group"]]["max_seconds"]))
                    result["installed"].append(sound["id"])
                except Exception as exc:  # report per sound, keep going
                    print(f"WARNING: sound {sound['id']} not installed: {exc}", file=sys.stderr)
                    result["failed"].append(sound["id"])
    return result


# ---------------------------------------------------------------- CLI

def command_setup(args: argparse.Namespace) -> None:
    result = setup(Path(args.library), Path(args.cache), Path(args.archive) if args.archive else None, args.force,
                   args.only, Path(args.packs))
    total = len([s for s in load_catalog()["sounds"] if args.only in (None, s.get("library", "own"))])
    print(f"Sound library: {total - len(result['failed'])}/{total} ready in {args.library} "
          f"(new {len(result['installed'])}, already there {len(result['skipped'])}, failed {len(result['failed'])})")
    if result["failed"]:
        sys.exit(1)


def command_list(args: argparse.Namespace) -> None:
    catalog = load_catalog()
    library, pools = Path(args.library), variants(catalog)
    if args.json:
        print(json.dumps([{**g, "installed": sum(sound_path(s["id"], library).is_file() for s in pools[g["id"]])}
                          for g in catalog["groups"]], ensure_ascii=False, indent=1))
        return
    for g in catalog["groups"]:
        ready = sum(sound_path(s["id"], library).is_file() for s in pools[g["id"]])
        lib = "" if g.get("library", "own") == "own" else f" [CC0, {g.get('author', '')}]"
        print(f"{g['id']:<16} {ready:>2}/{len(pools[g['id']]):<2} {g['level']:<10} {g['name']} — {g['when']}{lib}")
    extras = load_extra(Path(args.extra))
    if extras:
        print(f"\nExtra sounds of this job ({args.extra}):")
        for sid, e in extras.items():
            ok = "ok" if sound_path(sid, Path(args.extra)).is_file() else "MISSING"
            credit = " · потрібне зазначення автора" if e.get("attribution_required") else ""
            print(f"{sid:<22} {ok:<7} {e['source']}: {e.get('title', '')} — {e['license']}{credit}")
    print(f"\nLevels (dB): {catalog['levels']}. Rules: {json.dumps(catalog['rules'], ensure_ascii=False)}")


def command_suggest(args: argparse.Namespace) -> None:
    plan = json.loads(Path(args.plan).read_text(encoding="utf-8"))
    draft = suggest(plan, args.duration, args.first_subtitle_at)
    groups = groups_by_id(load_catalog())
    text = json.dumps(draft, ensure_ascii=False, indent=1)
    if args.output:
        Path(args.output).write_text(text + "\n", encoding="utf-8")
    print(text)
    print("\n| # | Час | Подія в кадрі | Звук | Гучність |\n|---|---|---|---|---|")
    for n, e in enumerate(draft, start=1):
        g = groups[e["sound"]]
        print(f"| {n} | {e['at']:.2f} с | {e['note']} | {g['name']} | {g['level']} |")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("setup", help="download, verify and prepare the library")
    p.add_argument("--library", default=str(LIBRARY_DIR))
    p.add_argument("--cache", default=str(CACHE_DIR))
    p.add_argument("--archive", help="use an already downloaded archive instead of the Drive link")
    p.add_argument("--force", action="store_true", help="download and prepare again")
    p.add_argument("--only", choices=("own", "cc0"), help="install one library only")
    p.add_argument("--packs", default=str(PACKS_DIR), help="folder with the CC0 archive (kenney-cc0.zip)")
    p.set_defaults(func=command_setup)
    p = sub.add_parser("list", help="groups, rules and what is installed")
    p.add_argument("--library", default=str(LIBRARY_DIR))
    p.add_argument("--json", action="store_true")
    p.add_argument("--extra", default=str(EXTRA_DIR), help="folder of this job's extra sounds")
    p.set_defaults(func=command_list)
    p = sub.add_parser("suggest", help="draft sounds for inserts, titles and the hook")
    p.add_argument("--plan", required=True)
    p.add_argument("--duration", type=float, required=True, help="output duration after cuts, seconds")
    p.add_argument("--first-subtitle-at", type=float, help="output time of the first subtitle (for the hook)")
    p.add_argument("--output")
    p.set_defaults(func=command_suggest)
    args = parser.parse_args()
    try:
        args.func(args)
    except SfxError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
