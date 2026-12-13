#!/usr/bin/env python3
"""Central asset registry of the video studio (M1).

One read-only view over every asset the studio can use, built from the catalogs that already own them, so
nothing is described twice:

* fonts/font-library.json            -> font:<key>          (OFL fonts, downloaded and pinned by SHA-256)
* v2/sfx-catalog.json (+ -cc0.json)  -> sfx:<group>         (owner's and CC0 sound library groups; sfx_library.py setup)
* v2/effects-catalog.json + v2 code  -> v2-effect:/v2-transition:/v2-interrupt:<id>
* scripts/motion_effects.py          -> toolkit-motion:<id> (V1 Motion Effects, implemented or not, with the reason)
* 08-VIDEO-STUDIO/motion-library/registry.json -> motion-library:<id>
* scripts/motion_graphics.py         -> graphic:<type>      (Remotion graphics, incl. three.js 3D; V1 plan.graphics)
* scripts/video_toolkit.py           -> camera:<move> (V1 camera moves) and audio:<preset> (voice and loudness presets)
* assets/external-assets.json        -> everything else (system and setup fonts, committed fonts, vendored runtime, models)

Every entry has: id, name, category, format, files (path or url), dependencies, licence, source, availability,
implementation, verification.

Commands:
  python3 scripts/asset_registry.py list [--category C] [--json]
  python3 scripts/asset_registry.py check [--json]      exit 1 on FAIL

`check` FAILs when an entry has no licence or source, an id repeats, a committed file is missing or its SHA-256 differs,
a licence file named by an entry is missing, or a media file is committed under VIDEO-EDITING-TOOLKIT/ or
08-VIDEO-STUDIO/ without being registered. It WARNs about licence notes still open (for example a model card not checked).
Availability of downloaded assets (fonts, sounds) is reported, not failed: they appear only after setup.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
TOOLKIT = HERE.parent
REPO = TOOLKIT.parent
V2 = TOOLKIT / "v2"
FONTS = TOOLKIT / "fonts"
MOTION_LIBRARY = REPO / "08-VIDEO-STUDIO" / "motion-library"
EXTERNAL = TOOLKIT / "assets" / "external-assets.json"
for p in (str(HERE), str(V2), str(FONTS)):
    if p not in sys.path:
        sys.path.insert(0, p)

MEDIA_SUFFIXES = {".wav", ".mp3", ".ogg", ".m4a", ".flac", ".aac", ".ttf", ".otf", ".woff", ".woff2", ".png",
                  ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".mp4", ".mov", ".webm", ".m4v", ".cube", ".wasm",
                  ".tflite", ".onnx", ".bin"}
# Committed media that belong to tests, not to the studio's library (synthetic fixtures made for the tests).
SCANNED_ROOTS = ("VIDEO-EDITING-TOOLKIT", "08-VIDEO-STUDIO")
IGNORED_PARTS = ("tests", "fixtures")
CATEGORIES = ("font", "sfx", "effect", "transition", "interrupt", "motion", "graphic", "camera", "audio", "dependency", "model")


class RegistryError(Exception):
    pass


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RegistryError(f"{path}: cannot read ({exc})") from None


def _rel(path: Path) -> str:
    try:
        return path.resolve().relative_to(REPO).as_posix()
    except ValueError:
        return str(path)


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ------------------------------------------------------------------ collectors

def fonts() -> list[dict[str, Any]]:
    import font_library
    out = []
    for key, entry in font_library.fonts().items():
        files = []
        present = 0
        for f in entry.get("files", []):
            local = font_library.font_dir() / f["name"]
            present += local.is_file()
            files.append({"url": f["url"], "sha256": f["sha256"], "local": str(local)})
        out.append({
            "id": f"font:{key}", "name": entry["family"], "category": "font",
            "format": Path(entry["files"][0]["name"]).suffix.lstrip(".") if entry.get("files") else "",
            "files": files, "dependencies": [], "licence": entry.get("licence", ""), "source": entry.get("source", ""),
            "licence_file": "VIDEO-EDITING-TOOLKIT/ASSET-LICENSES.md",
            "availability": "installed" if files and present == len(files) else "not installed (font_library.py install)",
            "implementation": "implemented", "used_by": ["VIDEO-EDITING-TOOLKIT/v2/look.py", "VIDEO-EDITING-TOOLKIT/v2/cover.py"],
            "verification": "SHA-256 pinned; Ukrainian letters checked at install",
        })
    return out


def sounds() -> list[dict[str, Any]]:
    import sfx_library
    catalog = sfx_library.load_catalog()
    by_group = sfx_library.variants(catalog)
    out = []
    for group in catalog.get("groups", []):
        gid = group["id"]
        items = by_group.get(gid, [])
        present = sum(sfx_library.sound_path(s["id"]).is_file() for s in items)
        out.append({
            "id": f"sfx:{gid}", "name": group.get("name", gid), "category": "sfx", "format": "wav",
            "files": [{"path": _rel(sfx_library.sound_path(s["id"])), "original_sha256": s.get("sha256")} for s in items],
            "dependencies": [], "library": group.get("library", "own"),
            "licence": group.get("licence", "owner permission (own recordings)"),
            "source": group.get("author", catalog.get("author", "")) + "".join(
                f"; {catalog['packs'][pk]['page']}" for pk in sorted({s['pack'] for s in items if 'pack' in s})),
            "licence_file": "VIDEO-EDITING-TOOLKIT/ASSET-LICENSES.md",
            "availability": f"{present}/{len(items)} files prepared" + ("" if present == len(items) else " (sfx_library.py setup)"),
            "implementation": "implemented", "used_by": ["VIDEO-EDITING-TOOLKIT/v2/sfx_library.py"],
            "verification": ("pack ZIP and file SHA-256 pinned in v2/sfx-catalog-cc0.json" if group.get("library") == "cc0"
                             else "original SHA-256 pinned in v2/sfx-catalog.json"), "when": group.get("when", ""),
            "count": len(items),
        })
    return out


def v2_effects() -> list[dict[str, Any]]:
    import effects
    import motion_effects
    import transitions
    catalog = _read_json(V2 / "effects-catalog.json")
    out = []
    for e in catalog.get("effects", []):
        eid, kind = e["id"], e.get("kind", "effect")
        if kind == "transition":
            impl = "implemented (v2/transitions.py)" if eid in transitions.TRANSITIONS else "catalog only"
        elif eid in effects.SUPPORTED:
            impl = "implemented (v2/effects.py)"
        elif eid in motion_effects.IMPLEMENTED:
            impl = "implemented (V1 scripts/motion_effects.py)"
        else:
            impl = "catalog only"
        deps = []
        if eid in getattr(motion_effects, "MATTE_IMPLEMENTED", ()):
            deps.append("scripts/person_matte.py")
        out.append({
            "id": f"v2-{kind}:{eid}", "name": e.get("name", eid),
            "category": kind if kind in CATEGORIES else "effect", "format": "ffmpeg filter graph",
            "files": [], "dependencies": deps, "licence": "project code", "source": "this repository",
            "licence_file": None, "availability": "available" if impl != "catalog only" else "not available",
            "implementation": impl, "used_by": [f"where={e.get('where', '')}"],
            "verification": "tests in VIDEO-EDITING-TOOLKIT/v2/tests and tests/",
        })
    return out


def toolkit_motion() -> list[dict[str, Any]]:
    import motion_effects
    out = []
    for eid, name, matte, use in motion_effects.EFFECTS:
        done = eid in motion_effects.IMPLEMENTED
        out.append({
            "id": f"toolkit-motion:{eid}", "name": name, "category": "motion", "format": "ffmpeg filter graph",
            "files": [], "dependencies": ["scripts/person_matte.py"] if matte else [],
            "licence": "project code", "source": "this repository (see THIRD-PARTY-NOTICES/claude-reel-motion-effects-skill-NOTICE.md)",
            "licence_file": "THIRD-PARTY-NOTICES/claude-reel-motion-effects-skill-NOTICE.md",
            "availability": "available" if done else "not available",
            "implementation": "implemented" if done else f"not implemented: {motion_effects.NOT_IMPLEMENTED_REASONS.get(eid, '')}",
            "used_by": [use], "verification": "tests/test_motion_effects.py; matte effects need the QA sheet checked by eye",
        })
    return out


def motion_library() -> list[dict[str, Any]]:
    path = MOTION_LIBRARY / "registry.json"
    if not path.is_file():
        return []
    data = _read_json(path)
    out = []
    for e in data.get("effects", []):
        out.append({
            "id": f"motion-library:{e['id']}", "name": e.get("name", e["id"]), "category": "motion",
            "format": "html/css/js", "files": [{"path": _rel(MOTION_LIBRARY / "motion.js")}],
            "dependencies": (["runtime:mediapipe-tasks-vision", "model:selfie-segmenter"] if e.get("needs_mask") else [])
            + ["font:motion-inter-tight", "font:motion-playfair-italic"],
            "licence": "project code", "source": "this repository (see 08-VIDEO-STUDIO/motion-library/README.md)",
            "licence_file": None, "availability": "available", "implementation": "implemented (motion.js, render/render.mjs)",
            "used_by": ["08-VIDEO-STUDIO/motion-library/render/render.mjs"],
            "verification": "08-VIDEO-STUDIO/motion-library/tests/smoke_motion_pipeline.sh",
        })
    return out


def remotion_graphics() -> list[dict[str, Any]]:
    import motion_graphics
    out = []
    for kind in motion_graphics.TYPES:
        three = kind in motion_graphics.THREE_D
        deps = ["runtime:remotion"] + (["runtime:three", "runtime:fonttools"] if three else [])
        if kind == "orbit":
            deps.append("scripts/person_matte.py")
        out.append({
            "id": f"graphic:{kind}", "name": motion_graphics.NAMES[kind], "category": "graphic",
            "format": "Remotion composition (ProRes 4444 with alpha)",
            "files": [{"path": _rel(motion_graphics.PACKAGE / "src" / ("three.jsx" if three else "index.jsx"))}],
            "dependencies": deps, "licence": "project code", "source": "this repository (own implementation, M8)",
            "licence_file": None, "availability": "after setup (npm ci in VIDEO-EDITING-TOOLKIT/motion-remotion)",
            "implementation": "implemented (V1 render, plan.graphics)", "used_by": ["VIDEO-EDITING-TOOLKIT/scripts/video_toolkit.py"],
            "verification": "tests/test_motion_graphics.py (real Remotion renders on synthetic clips)",
        })
    return out


def camera_and_audio() -> list[dict[str, Any]]:
    import video_toolkit
    names = {"hold": "статичний наїзд", "push": "плавний наїзд", "pull": "плавний від'їзд", "jerk": "ривок", "pan": "панорама"}
    out = [{
        "id": f"camera:{move}", "name": names.get(move, move), "category": "camera", "format": "ffmpeg filter graph",
        "files": [], "dependencies": [], "licence": "project code", "source": "this repository (own implementation, M5)",
        "licence_file": None, "availability": "available", "implementation": "implemented (V1 zoom_events move)",
        "used_by": ["VIDEO-EDITING-TOOLKIT/scripts/video_toolkit.py"], "verification": "tests/test_camera_moves.py",
    } for move in sorted(video_toolkit.CAMERA_MOVES)]
    for pid, name, how, test in (("clean-voice", "Чистий голос", 'plan "voice": {"clean": true} (M4)', "tests/test_voice_clean.py"),
                                 ("loudness", "Гучність для Instagram", "render --target-lufs/--true-peak (two-pass EBU R128)",
                                  "tests/test_video_toolkit.py")):
        out.append({
            "id": f"audio:{pid}", "name": name, "category": "audio", "format": "ffmpeg audio filter", "files": [],
            "dependencies": [], "licence": "project code", "source": "this repository (own implementation)",
            "licence_file": None, "availability": "available", "implementation": f"implemented ({how})",
            "used_by": ["VIDEO-EDITING-TOOLKIT/scripts/video_toolkit.py"], "verification": test,
        })
    return out


def external() -> list[dict[str, Any]]:
    data = _read_json(EXTERNAL)
    out = []
    for a in data.get("assets", []):
        files = a.get("files", [])
        local = [REPO / f["path"] for f in files if "path" in f]
        if a.get("delivery") == "committed":
            availability = "present" if all(p.is_file() for p in local) else "missing"
        else:
            availability = f"{a.get('delivery', '')} at setup ({a.get('setup', '')})"
        out.append({**a, "dependencies": a.get("dependencies", []), "availability": availability,
                    "implementation": a.get("implementation", "in use")})
    return out


COLLECTORS = (fonts, sounds, v2_effects, toolkit_motion, motion_library, remotion_graphics, camera_and_audio, external)


def build() -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for collect in COLLECTORS:
        entries.extend(collect())
    return entries


# ------------------------------------------------------------------ checks

def committed_media(repo: Path = REPO) -> list[str]:
    try:
        listed = subprocess.run(["git", "-C", str(repo), "ls-files", "--", *SCANNED_ROOTS],
                                check=True, capture_output=True, text=True).stdout.splitlines()
    except (OSError, subprocess.CalledProcessError) as exc:
        raise RegistryError(f"git ls-files failed ({exc})") from None
    out = []
    for name in listed:
        p = Path(name)
        if p.suffix.lower() in MEDIA_SUFFIXES and not any(part in IGNORED_PARTS for part in p.parts):
            out.append(p.as_posix())
    return sorted(out)


def check(entries: list[dict[str, Any]], media: list[str] | None = None) -> dict[str, list[str]]:
    fails: list[str] = []
    warns: list[str] = []
    seen: set[str] = set()
    registered: set[str] = set()
    for e in entries:
        eid = e.get("id", "")
        if not eid:
            fails.append("entry without id")
            continue
        if eid in seen:
            fails.append(f"{eid}: id repeats")
        seen.add(eid)
        if e.get("category") not in CATEGORIES:
            fails.append(f"{eid}: unknown category '{e.get('category')}'")
        if not e.get("licence"):
            fails.append(f"{eid}: no licence recorded")
        if not e.get("source"):
            fails.append(f"{eid}: no source recorded")
        lf = e.get("licence_file")
        if lf and not (REPO / lf).is_file():
            fails.append(f"{eid}: licence file {lf} is missing")
        if e.get("licence_note"):
            warns.append(f"{eid}: {e['licence_note']}")
        for f in e.get("files", []):
            path = f.get("path")
            if not path or e.get("delivery") != "committed":
                continue
            registered.add(path)
            full = REPO / path
            if not full.is_file():
                fails.append(f"{eid}: committed file {path} is missing")
            elif f.get("sha256") and sha256_of(full) != f["sha256"]:
                fails.append(f"{eid}: {path} SHA-256 differs from the registry")
            elif not f.get("sha256"):
                fails.append(f"{eid}: committed file {path} has no SHA-256")
    for path in media if media is not None else committed_media():
        if path not in registered:
            fails.append(f"{path}: committed media file is not in assets/external-assets.json")
    return {"fail": fails, "warn": warns}


# ------------------------------------------------------------------ CLI

def _summary(e: dict[str, Any]) -> str:
    return f"{e['id']:<42} {e['category']:<10} {e.get('licence', ''):<34} {e.get('availability', '')}  [{e.get('implementation', '')}]"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    ls = sub.add_parser("list", help="print the registry")
    ls.add_argument("--category", choices=CATEGORIES)
    ls.add_argument("--json", action="store_true")
    ck = sub.add_parser("check", help="check licences, hashes and unregistered committed media")
    ck.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    try:
        entries = build()
        if args.cmd == "list":
            if args.category:
                entries = [e for e in entries if e["category"] == args.category]
            if args.json:
                print(json.dumps({"version": 1, "assets": entries}, ensure_ascii=False, indent=1))
            else:
                for e in entries:
                    print(_summary(e))
                print(f"{len(entries)} assets")
            return 0
        result = check(entries)
    except RegistryError as exc:
        print(f"FAIL {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps({**result, "assets": len(entries)}, ensure_ascii=False, indent=1))
    else:
        for line in result["fail"]:
            print(f"FAIL {line}")
        for line in result["warn"]:
            print(f"WARN {line}")
        print(f"{len(entries)} assets: {len(result['fail'])} FAIL, {len(result['warn'])} WARN")
    return 1 if result["fail"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
