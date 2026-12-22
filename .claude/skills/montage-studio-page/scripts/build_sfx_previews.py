#!/usr/bin/env python3
"""One preview file per sound group for the studio page, plus lib.json for the page's lib/sfx document.

Variant k of a group starts at (k-1)*slot seconds. Needs the installed library
(python3 VIDEO-EDITING-TOOLKIT/v2/sfx_library.py setup) and ffmpeg. The previews are audio-only .mp4
because the artifact's asset store does not take wav or mp3.
"""
import argparse
import json
import math
import subprocess
import sys
from pathlib import Path

TOOLKIT = Path(__file__).resolve().parents[4] / "VIDEO-EDITING-TOOLKIT" / "v2"
sys.path.insert(0, str(TOOLKIT))
import sfx_library  # noqa: E402


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", required=True, help="folder for the previews and lib.json")
    out = Path(p.parse_args().out)
    out.mkdir(parents=True, exist_ok=True)
    catalog = sfx_library.load_catalog()
    groups = []
    for g in catalog["groups"]:
        files = sorted(sfx_library.LIBRARY_DIR.glob(f"{g['id']}-[0-9][0-9].wav"))
        if not files:
            continue
        slot = math.ceil((float(g.get("max_seconds", 2)) + 0.3) * 10) / 10
        cmd = ["ffmpeg", "-v", "error", "-y"]
        for f in files:
            cmd += ["-i", str(f)]
        chain = "".join(f"[{i}:a]aresample=44100,aformat=channel_layouts=mono,apad,atrim=0:{slot}[a{i}];"
                        for i in range(len(files)))
        chain += "".join(f"[a{i}]" for i in range(len(files))) + f"concat=n={len(files)}:v=0:a=1[out]"
        subprocess.run(cmd + ["-filter_complex", chain, "-map", "[out]", "-c:a", "aac", "-b:a", "96k",
                              str(out / f"{g['id']}.mp4")], check=True)
        groups.append({"id": g["id"], "name": g["name"], "when": g.get("when", "").replace("`", ""),
                       "level": g.get("level", "normal"), "n": len(files), "slot": slot,
                       "cc0": g.get("library") == "cc0", "asset": ""})
    (out / "lib.json").write_text(json.dumps({"groups": groups}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({"groups": len(groups), "sounds": sum(g["n"] for g in groups), "out": str(out)}))
    if not groups:
        sys.exit("Sound library is not installed: python3 VIDEO-EDITING-TOOLKIT/v2/sfx_library.py setup")


if __name__ == "__main__":
    main()
