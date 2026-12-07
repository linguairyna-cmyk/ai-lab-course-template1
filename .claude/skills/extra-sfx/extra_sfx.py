#!/usr/bin/env python3
"""extra-sfx — extra sounds for REEL AI STUDIO V2 from three outside sources, each with its licence recorded.

Sources:
  openverse  Openverse (openverse.org/audio): search and take CC0 / Public Domain sounds (CC BY only with
             --allow-by: the author must then be credited in the caption). NC, ND and SA are never taken.
  earshot    earshot (github.com/Leonxlnx/earshot): a new take of a sound rendered by code from words;
             free for any use, commercial too, without credit (earshot's licence).
  uisfx      the CC0 interface sounds the real-sfx Skill installs (78 cues in 12 packs).

Every sound is prepared like the AI LAB library (silence before it cut, trimmed with a fade-out, peak -1 dBFS,
48 kHz stereo WAV) into the job's folder VIDEO-EDITING-TOOLKIT/job/sfx-extra/ (ignored by git) and recorded in
job/sfx-extra/catalog.json. The edit plan uses it by name like any library sound:

  "sfx": [{"sound": "x-deep-whoosh", "at": 3.2, "note": "вставка на весь екран"}]

Nothing is published. The files stay in the job and are deleted with it.

Commands:
  install                      earshot (pinned) + uisfx for real-sfx, in this cloud session
                               (setup_cloud_environment.sh runs it)
  openverse search WORDS       candidates: id, title, author, licence, length, link
  openverse add ID --name N    download, check the licence again, prepare, record
  earshot add "WORDS" --name N render with earshot, prepare, record
  uisfx list [--pack P]        the installed uisfx cues
  uisfx add PACK/CUE --name N  prepare and record one cue
  list                         the extra sounds of this job
  credits                      the credit lines to put in the caption (CC BY only)
  remove NAME                  take a sound out of this job
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from datetime import date
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
SFX_LIBRARY = ROOT / "VIDEO-EDITING-TOOLKIT" / "v2" / "sfx_library.py"
REAL_SFX = ROOT / ".claude" / "skills" / "real-sfx"
UISFX_DIR = Path(os.environ.get("EXTRA_SFX_UISFX") or REAL_SFX / "vendor" / "node_modules" / "uisfx")

OPENVERSE_API = os.environ.get("OPENVERSE_API", "https://api.openverse.org/v1")
USER_AGENT = "ai-lab-extra-sfx/1.0"
EARSHOT_PIN = "7a7f7c5c70d4a763a1eca4b3666af7c77e313f97"
EARSHOT_PACKAGE = f"earshot @ git+https://github.com/Leonxlnx/earshot@{EARSHOT_PIN}"

# Openverse licence codes: only what a reel may use without passing a licence on or limiting its use
FREE_LICENSES = {"cc0", "pdm"}
CREDIT_LICENSES = {"by"}
LEVELS = ("very_quiet", "quiet", "normal", "accent")
MAX_DOWNLOAD = 40 * 1024 * 1024

_spec = importlib.util.spec_from_file_location("reel_sfx_library", SFX_LIBRARY)
sfxlib = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sfxlib)  # type: ignore[union-attr]


class ExtraError(RuntimeError):
    pass


# ---------------------------------------------------------------- catalog

def extra_dir() -> Path:
    return Path(os.environ.get("REEL_SFX_EXTRA") or sfxlib.EXTRA_DIR)


def load(folder: Path) -> dict[str, Any]:
    path = folder / "catalog.json"
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8"))
    return {"version": 1, "note": "Extra sounds of this job, with their source and licence (extra-sfx).",
            "sounds": []}


def save(folder: Path, data: dict[str, Any]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "catalog.json").write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def sound_id(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    sid = slug if slug.startswith("x-") else f"x-{slug}"
    if not re.fullmatch(r"x-[a-z0-9][a-z0-9-]{0,40}", sid):
        raise ExtraError(f"Name '{name}': use Latin letters, digits and '-', up to 40 characters (e.g. deep-whoosh)")
    return sid


def record(folder: Path, original: Path, entry: dict[str, Any], start: float, max_seconds: float,
           replace: bool) -> dict[str, Any]:
    if not shutil.which("ffmpeg"):
        raise ExtraError("ffmpeg is required: run bash VIDEO-EDITING-TOOLKIT/scripts/setup_cloud_environment.sh")
    if not 0.1 <= max_seconds <= sfxlib.EXTRA_MAX_SECONDS:
        raise ExtraError(f"--max-seconds must be 0.1–{sfxlib.EXTRA_MAX_SECONDS:g}")
    if entry.get("level", "normal") not in LEVELS:
        raise ExtraError(f"--level must be one of {', '.join(LEVELS)}")
    data = load(folder)
    if any(s["id"] == entry["id"] for s in data["sounds"]) and not replace:
        raise ExtraError(f"'{entry['id']}' is already in this job; another name, or --replace")
    target = folder / f"{entry['id']}.wav"
    try:
        sfxlib.prepare(original, target, start, max_seconds)
    except (subprocess.CalledProcessError, sfxlib.SfxError) as exc:
        raise ExtraError(f"The sound could not be prepared: {exc}") from None
    entry = {**entry, "max_seconds": max_seconds, "seconds": round(sfxlib._media(target, target.name), 3),
             "added": date.today().isoformat()}
    data["sounds"] = [s for s in data["sounds"] if s["id"] != entry["id"]] + [entry]
    save(folder, data)
    return entry


def summary(entry: dict[str, Any]) -> str:
    credit = f"\n  Потрібне зазначення автора в описі: {entry['attribution']}" if entry.get("attribution_required") else ""
    return (f"Added: {entry['id']} ({entry['seconds']:.2f} s, {entry['level']}) — {entry['source']}: "
            f"{entry.get('title', '')}; licence {entry['license']}{credit}\n"
            f"  In the edit plan: {{\"sound\": \"{entry['id']}\", \"at\": <seconds>}}")


# ---------------------------------------------------------------- Openverse

def _get(url: str, limit: int = MAX_DOWNLOAD) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=40) as response:
            data = response.read(limit + 1)
    except urllib.error.HTTPError as exc:  # Openverse explains a refused request in its JSON «detail»
        try:
            detail = json.loads(exc.read(4096).decode("utf-8")).get("detail")
        except Exception:
            detail = None
        raise ExtraError(f"{urllib.parse.urlsplit(url).netloc}: HTTP {exc.code}" + (f" — {detail}" if detail else "")) from None
    except Exception as exc:  # network, TLS: one line for the person
        raise ExtraError(f"{urllib.parse.urlsplit(url).netloc} did not answer: {exc}") from None
    if len(data) > limit:
        raise ExtraError("The file is larger than 40 MB: not a short sound effect")
    return data


def _json(url: str) -> dict[str, Any]:
    try:
        return json.loads(_get(url, 5 * 1024 * 1024).decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ExtraError("Openverse sent an answer that is not JSON") from None


def allowed(allow_by: bool) -> set[str]:
    return FREE_LICENSES | (CREDIT_LICENSES if allow_by else set())


def openverse_search(words: str, allow_by: bool, max_seconds: float, count: int) -> list[dict[str, Any]]:
    query = urllib.parse.urlencode({"q": words, "license": ",".join(sorted(allowed(allow_by))),
                                    "page_size": 20, "mature": "false"})
    results = _json(f"{OPENVERSE_API}/audio/?{query}").get("results", [])
    out = []
    for r in results:
        seconds = (r.get("duration") or 0) / 1000
        if r.get("license") not in allowed(allow_by) or not r.get("url") or (seconds and seconds > max_seconds):
            continue
        out.append(r)
        if len(out) >= count:
            break
    return out


def attribution(meta: dict[str, Any]) -> str:
    version = f" {meta['license_version']}" if meta.get("license_version") else ""
    return (f"«{meta.get('title') or 'sound'}» — {meta.get('creator') or 'unknown'}, "
            f"CC {meta['license'].upper()}{version} ({meta.get('foreign_landing_url') or meta.get('url')})")


def openverse_add(sid: str, ident: str, allow_by: bool, start: float, max_seconds: float, level: str,
                  replace: bool) -> dict[str, Any]:
    if not re.fullmatch(r"[0-9a-f-]{36}", ident):
        raise ExtraError("Openverse id looks like eab8a6e2-0ac8-4615-9e0d-ebde30523783 (from «openverse search»)")
    meta = _json(f"{OPENVERSE_API}/audio/{ident}/")
    lic = str(meta.get("license", ""))
    if lic not in allowed(allow_by):
        hint = " (CC BY: only with --allow-by, and the author goes into the caption)" if lic == "by" else ""
        raise ExtraError(f"Licence '{lic}' is not taken{hint}. Only CC0 and Public Domain"
                         + (" and CC BY" if allow_by else "") + "; never NC, ND or SA.")
    if not meta.get("url"):
        raise ExtraError("Openverse gives no file for this sound")
    suffix = "." + str(meta.get("filetype") or "mp3").lower().strip(".")[:5]
    with tempfile.TemporaryDirectory(prefix="extra-sfx-") as temp:
        original = Path(temp) / f"original{suffix}"
        original.write_bytes(_get(meta["url"]))
        entry = {"id": sid, "source": "openverse", "openverse_id": ident, "title": meta.get("title"),
                 "creator": meta.get("creator"), "provider": meta.get("provider"), "license": lic,
                 "license_version": meta.get("license_version"), "license_url": meta.get("license_url"),
                 "landing_url": meta.get("foreign_landing_url"), "file_url": meta["url"],
                 "attribution_required": lic in CREDIT_LICENSES, "level": level}
        if lic in CREDIT_LICENSES:
            entry["attribution"] = attribution(meta)
        return record(extra_dir(), original, entry, start, max_seconds, replace)


# ---------------------------------------------------------------- earshot

def earshot_bin() -> str:
    # on PATH, next to this Python, or in the Video Toolkit venv (setup_cloud_environment.sh installs it there)
    candidates = [shutil.which("earshot"), Path(sys.executable).parent / "earshot",
                  ROOT / "VIDEO-EDITING-TOOLKIT" / ".venv" / "bin" / "earshot"]
    found = next((str(c) for c in candidates if c and Path(c).is_file()), None)
    if not found:
        raise ExtraError("earshot is not installed in this session: python3 .claude/skills/extra-sfx/extra_sfx.py install")
    return found


def earshot_add(sid: str, words: str, seed: int | None, start: float, max_seconds: float, level: str,
                replace: bool) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="extra-sfx-") as temp:
        original = Path(temp) / "earshot.wav"
        cmd = [earshot_bin(), "make", words, "-o", str(original)]
        if seed is not None:
            cmd += ["--seed", str(seed)]
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
        if done.returncode != 0 or not original.is_file():
            raise ExtraError("earshot: " + (done.stderr.strip().splitlines() or ["no sound made"])[-1])
        said = done.stdout.strip().splitlines()
        design = re.search(r":\s*([\w/-]+)\s*\(", said[0]).group(1) if said and re.search(r":\s*([\w/-]+)\s*\(", said[0]) else None
        for line in said:
            print(f"  earshot: {line}")
        entry = {"id": sid, "source": "earshot", "title": words, "design": design, "seed": seed,
                 "creator": "earshot (rendered in this session)", "earshot_version": EARSHOT_PIN[:7],
                 "license": "earshot render: free for any use, commercial too, without credit",
                 "license_url": "https://github.com/Leonxlnx/earshot#licence",
                 "attribution_required": False, "level": level}
        return record(extra_dir(), original, entry, start, max_seconds, replace)


# ---------------------------------------------------------------- uisfx

def uisfx_root() -> Path:
    if not (UISFX_DIR / "sounds").is_dir():
        raise ExtraError("uisfx is not installed in this session: python3 .claude/skills/extra-sfx/extra_sfx.py install")
    return UISFX_DIR


def uisfx_list(pack: str | None) -> list[str]:
    root = uisfx_root() / "sounds"
    packs = [root / pack] if pack else sorted(p for p in root.iterdir() if p.is_dir())
    if pack and not packs[0].is_dir():
        raise ExtraError(f"No uisfx pack '{pack}'. Packs: {', '.join(p.name for p in sorted(root.iterdir()) if p.is_dir())}")
    return [f"{p.name}/{f.stem}" for p in packs for f in sorted(p.glob("*.mp3"))]


def uisfx_add(sid: str, cue: str, start: float, max_seconds: float, level: str, replace: bool) -> dict[str, Any]:
    if not re.fullmatch(r"[a-z0-9-]+/[a-z0-9-]+", cue):
        raise ExtraError("A cue is PACK/CUE, e.g. soft/check (see «uisfx list»)")
    file = uisfx_root() / "sounds" / f"{cue}.mp3"
    if not file.is_file():
        raise ExtraError(f"No uisfx cue '{cue}' (see «uisfx list»)")
    entry = {"id": sid, "source": "uisfx", "title": cue, "creator": "uisfx (Yuki Capital)", "license": "CC0-1.0",
             "license_url": "https://creativecommons.org/publicdomain/zero/1.0/", "attribution_required": False,
             "level": level}
    return record(extra_dir(), file, entry, start, max_seconds, replace)


# ---------------------------------------------------------------- install

def install() -> None:
    try:
        print(f"earshot: already installed ({earshot_bin()})")
    except ExtraError:
        print("earshot: installing (numpy, scipy, numba; ~350 MB, no models) ...", flush=True)
        subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", EARSHOT_PACKAGE])
    if (UISFX_DIR / "manifest.json").is_file():
        print("uisfx: already installed")
    else:
        if not shutil.which("npm"):
            raise ExtraError("npm is required for uisfx (Node.js)")
        print("uisfx: installing into real-sfx (CC0, ~9 MB) ...", flush=True)
        vendor = REAL_SFX / "vendor"
        vendor.mkdir(exist_ok=True)
        if not (vendor / "package.json").exists():
            (vendor / "package.json").write_text('{"name":"real-sfx-vendor","private":true,"version":"1.0.0"}',
                                                 encoding="utf-8")
        subprocess.check_call(["npm", "install", "uisfx", "--prefix", str(vendor), "--no-audit", "--no-fund",
                               "--silent"])
    print("Ready. Openverse needs no install and no key.")


# ---------------------------------------------------------------- CLI

def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    def common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--name", required=True, help="short Latin name; the plan uses it as x-<name>")
        p.add_argument("--start", type=float, default=0.0, help="where the sound starts in the original, seconds")
        p.add_argument("--max-seconds", type=float, default=2.0, help="trim to this length (fade-out), ≤ 4")
        p.add_argument("--level", default="normal", choices=LEVELS)
        p.add_argument("--replace", action="store_true")

    sub.add_parser("install")
    ov = sub.add_parser("openverse").add_subparsers(dest="action", required=True)
    p = ov.add_parser("search")
    p.add_argument("words")
    p.add_argument("--allow-by", action="store_true", help="also CC BY (the author must be credited)")
    p.add_argument("--max-seconds", type=float, default=10.0, help="skip longer recordings")
    p.add_argument("--count", type=int, default=10)
    p.add_argument("--json", action="store_true")
    p = ov.add_parser("add")
    p.add_argument("id")
    p.add_argument("--allow-by", action="store_true")
    common(p)
    es = sub.add_parser("earshot").add_subparsers(dest="action", required=True)
    p = es.add_parser("add")
    p.add_argument("words")
    p.add_argument("--seed", type=int)
    common(p)
    us = sub.add_parser("uisfx").add_subparsers(dest="action", required=True)
    p = us.add_parser("list")
    p.add_argument("--pack")
    p = us.add_parser("add")
    p.add_argument("cue")
    common(p)
    sub.add_parser("list")
    sub.add_parser("credits")
    p = sub.add_parser("remove")
    p.add_argument("name")
    args = parser.parse_args()

    try:
        if args.command == "install":
            install()
        elif args.command == "openverse" and args.action == "search":
            found = openverse_search(args.words, args.allow_by, args.max_seconds, args.count)
            if args.json:
                print(json.dumps(found, ensure_ascii=False, indent=1))
                return
            if not found:
                print("Nothing under these licences. Other words in English (whoosh, click, pop, riser), or --allow-by.")
            print("| # | id | Назва | Автор | Ліцензія | Довжина | Сторінка |\n|---|---|---|---|---|---|---|")
            for n, r in enumerate(found, start=1):
                seconds = f"{(r.get('duration') or 0) / 1000:.1f} с" if r.get("duration") else "?"
                credit = " (автор в описі)" if r["license"] in CREDIT_LICENSES else ""
                print(f"| {n} | {r['id']} | {r.get('title', '')} | {r.get('creator', '')} | "
                      f"{r['license'].upper()}{credit} | {seconds} | {r.get('foreign_landing_url', '')} |")
        elif args.command == "openverse":
            print(summary(openverse_add(sound_id(args.name), args.id, args.allow_by, args.start, args.max_seconds,
                                        args.level, args.replace)))
        elif args.command == "earshot":
            print(summary(earshot_add(sound_id(args.name), args.words, args.seed, args.start, args.max_seconds,
                                      args.level, args.replace)))
        elif args.command == "uisfx" and args.action == "list":
            print("\n".join(uisfx_list(args.pack)))
        elif args.command == "uisfx":
            print(summary(uisfx_add(sound_id(args.name), args.cue, args.start, args.max_seconds, args.level,
                                    args.replace)))
        elif args.command == "list":
            data = load(extra_dir())
            if not data["sounds"]:
                print(f"No extra sounds in {extra_dir()}")
            for s in data["sounds"]:
                ok = "ok" if (extra_dir() / f"{s['id']}.wav").is_file() else "MISSING"
                credit = " · автор в описі" if s.get("attribution_required") else ""
                print(f"{s['id']:<24} {ok:<7} {s.get('seconds', 0):.2f} s  {s['source']}: {s.get('title', '')} "
                      f"— {s['license']}{credit}")
        elif args.command == "credits":
            lines = [s["attribution"] for s in load(extra_dir())["sounds"] if s.get("attribution_required")]
            print("\n".join(["Звуки: " + "; ".join(lines)]) if lines else "No sound in this job needs a credit.")
        elif args.command == "remove":
            sid, data = sound_id(args.name), load(extra_dir())
            if not any(s["id"] == sid for s in data["sounds"]):
                raise ExtraError(f"'{sid}' is not in this job")
            data["sounds"] = [s for s in data["sounds"] if s["id"] != sid]
            save(extra_dir(), data)
            (extra_dir() / f"{sid}.wav").unlink(missing_ok=True)
            print(f"Removed: {sid}")
    except (ExtraError, sfxlib.SfxError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
