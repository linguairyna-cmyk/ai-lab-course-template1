#!/usr/bin/env python3
"""AI LAB font library: free fonts (OFL) for REEL AI STUDIO subtitles and covers and for carousels.

Every font in font-library.json is checked for the Ukrainian letters і ї є ґ (and capitals). Files are
downloaded at setup time, pinned by SHA-256, into ~/.local/share/fonts/ai-lab; no font file is committed.

  python3 VIDEO-EDITING-TOOLKIT/fonts/font_library.py list              # what is in the library
  python3 VIDEO-EDITING-TOOLKIT/fonts/font_library.py install --all     # download + check every font
  python3 VIDEO-EDITING-TOOLKIT/fonts/font_library.py install lora caveat
  python3 VIDEO-EDITING-TOOLKIT/fonts/font_library.py check             # installed? letters present?
  python3 VIDEO-EDITING-TOOLKIT/fonts/font_library.py tokens lora --role heading --weight 700
                                                       # a carousel design-tokens `fonts.*` entry

Carousels: a library font is used only when the person picks it, or when their approved design system
names it. It never replaces a design-system font on its own.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
CATALOG = HERE / "font-library.json"
UKRAINIAN = "іїєґІЇЄҐ"
WEIGHTS = (300, 600, 900)          # thin / medium / bold on the «Перегляд ролика» page


class FontLibraryError(RuntimeError):
    pass


def catalog() -> dict[str, Any]:
    return json.loads(CATALOG.read_text(encoding="utf-8"))


def fonts() -> dict[str, dict[str, Any]]:
    return {f["key"]: f for f in catalog()["fonts"]}


def font_dir() -> Path:
    return Path(os.environ.get("AI_LAB_FONT_DIR", "~/.local/share/fonts/ai-lab")).expanduser()


def get(key: str) -> dict[str, Any]:
    lib = fonts()
    if key not in lib:
        raise FontLibraryError(f"no font '{key}' in the library; choose one of: {', '.join(lib)}")
    return lib[key]


def nearest_weight(entry: dict[str, Any], weight: int) -> int:
    """The closest weight the font really has (a font with one style always gives that one)."""
    have = [int(w) for w in entry["instances"]]
    return min(have, key=lambda w: (abs(w - weight), -w))


def instance_name(key: str, weight: int) -> str:
    """Full font name for libass/fontconfig, e.g. ('montserrat', 900) -> 'Montserrat Black'."""
    entry = get(key)
    return entry["instances"][str(nearest_weight(entry, weight))]


def font_file(key: str, italic: bool = False) -> Path:
    entry = get(key)
    files = [f for f in entry["files"] if f["italic"] == italic] or [f for f in entry["files"] if not f["italic"]]
    return font_dir() / files[0]["name"]


def has_ukrainian(path: Path) -> list[str]:
    """Missing Ukrainian letters (empty list = all present). Uses fontconfig, no extra packages."""
    out = subprocess.run(["fc-query", "-i", "0", "-f", "%{charset}", str(path)],
                         capture_output=True, text=True, check=True).stdout
    have: set[int] = set()
    for part in out.split():
        if "-" in part:
            a, b = part.split("-")
            have.update(range(int(a, 16), int(b, 16) + 1))
        else:
            have.add(int(part, 16))
    return [ch for ch in UKRAINIAN if ord(ch) not in have]


def _download(url: str, sha256: str, target: Path, attempts: int = 3) -> None:
    """Download, verify SHA-256, install. A cut-off or garbled transfer (seen through proxies) is retried."""
    last = ""
    for attempt in range(1, attempts + 1):
        with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as tmp:
            try:
                with urllib.request.urlopen(url, timeout=60) as resp:  # noqa: S310 (pinned https URL)
                    shutil.copyfileobj(resp, tmp)
            except OSError as exc:
                last = f"download failed: {url} ({exc})"
        if not last:
            data = Path(tmp.name).read_bytes()
            if hashlib.sha256(data).hexdigest() == sha256:
                os.chmod(tmp.name, 0o644)  # NamedTemporaryFile is 0600: other users (e.g. a non-root app in a container) could not read the font
                os.replace(tmp.name, target)
                return
            last = (f"SHA-256 does not match for {target.name} after {attempts} downloads: not installed "
                    "(the source file was replaced, or the network keeps damaging it)")
        os.unlink(tmp.name)
        if attempt < attempts:
            last = ""
            time.sleep(attempt)
    raise FontLibraryError(last)


def install(keys: list[str]) -> list[str]:
    """Download (if needed), verify SHA-256 and Ukrainian letters. Returns problems (empty = all good)."""
    font_dir().mkdir(parents=True, exist_ok=True)
    problems = []
    for key in keys:
        entry = get(key)
        for f in entry["files"]:
            target = font_dir() / f["name"]
            try:
                if not (target.is_file() and hashlib.sha256(target.read_bytes()).hexdigest() == f["sha256"]):
                    _download(f["url"], f["sha256"], target)
                missing = has_ukrainian(target)
                if missing:
                    problems.append(f"{entry['family']}: no letters {' '.join(missing)}")
            except (FontLibraryError, subprocess.CalledProcessError) as exc:
                problems.append(f"{entry['family']}: {exc}")
    subprocess.run(["fc-cache", "-f", str(font_dir())], capture_output=True, check=False)
    return problems


def installed_names() -> set[str]:
    try:
        out = subprocess.run(["fc-list", ":", "family", "fullname"], capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return set()
    return {n.strip() for line in out.splitlines() for part in line.split(":") for n in part.removeprefix("fullname=").split(",")}


def check(keys: list[str]) -> list[str]:
    names, problems = installed_names(), []
    for key in keys:
        entry = get(key)
        for f in entry["files"]:
            path = font_dir() / f["name"]
            if not path.is_file():
                problems.append(f"{entry['family']}: file {f['name']} is not installed")
            elif missing := has_ukrainian(path):
                problems.append(f"{entry['family']}: no letters {' '.join(missing)}")
        for w in WEIGHTS:
            name = instance_name(key, w)
            if name not in names:
                problems.append(f"{entry['family']}: fontconfig does not see «{name}»")
    return sorted(set(problems))


def tokens_entry(key: str, weight: int, italic: bool = False) -> dict[str, Any]:
    """A carousel design-tokens `fonts.*` entry with the local file (Carousel Kit needs the file)."""
    entry = get(key)
    w = nearest_weight(entry, weight)
    return {"family": entry["family"], "weight": w, "file": str(font_file(key, italic)),
            "source": "AI LAB font library (OFL-1.1)"}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="Show the library")
    for name in ("install", "check"):
        s = sub.add_parser(name)
        s.add_argument("keys", nargs="*")
        s.add_argument("--all", action="store_true")
    t = sub.add_parser("tokens", help="Print a carousel design-tokens fonts.* entry")
    t.add_argument("key")
    t.add_argument("--role", default="heading", choices=["heading", "body", "script"])
    t.add_argument("--weight", type=int, default=400)
    t.add_argument("--italic", action="store_true")
    args = p.parse_args(argv)
    try:
        if args.cmd == "list":
            cat = catalog()
            for group, title in cat["groups"].items():
                print(f"\n{title}")
                for f in cat["fonts"]:
                    if f["group"] == group:
                        weights = ", ".join(f["instances"])
                        print(f"  {f['key']:<11} {f['family']:<20} {f['description']} (товщини: {weights})")
            print("\nУсі шрифти: SIL Open Font License 1.1, перевірені на і ї є ґ.")
            return 0
        if args.cmd in ("install", "check"):
            keys = list(fonts()) if args.all or not args.keys else args.keys
            problems = install(keys) if args.cmd == "install" else check(keys)
            for k in keys:
                print(("MISS " if any(get(k)["family"] + ":" in x for x in problems) else "OK   ") + get(k)["family"])
            for x in problems:
                print("  - " + x, file=sys.stderr)
            return 1 if problems else 0
        if args.cmd == "tokens":
            print(json.dumps({args.role: tokens_entry(args.key, args.weight, args.italic)}, ensure_ascii=False, indent=2))
            return 0
    except FontLibraryError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
