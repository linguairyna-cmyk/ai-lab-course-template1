#!/usr/bin/env python3
"""Keep a video job's text files between chats (AI LAB memory).

Cloud sessions lose `VIDEO-EDITING-TOOLKIT/job/` when they end. The video itself can be fetched
again from Drive, but the transcript, approved subtitles, approvals, edit plan, Graphic Plan and
Sound Plan took the person's time to approve. This script copies those TEXT files into
`.user-profile/video-jobs/<name>/`, which `scripts/memory.py` syncs to the private
`ai-lab-memory` branch, and restores them in a new chat.

Same rules as memory.py: only text files (.md .json .txt .csv .yml .yaml) up to 512 KB; never
video, audio or images. A manifest records the SHA-256 of every file and of the source video,
so a restored subtitle approval is trusted only when the re-fetched video is the same file.

  job_memory.py autosave            # Stop hook: save the current job if it has anything approved
  job_memory.py save --name my-reel [--drive-file-id ID]
  job_memory.py list
  job_memory.py restore --name my-reel   # then fetch the video again and run `verify`
  job_memory.py verify --name my-reel    # source.mp4 matches the saved SHA-256?
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
JOB = ROOT / "VIDEO-EDITING-TOOLKIT" / "job"
STORE = ROOT / ".user-profile" / "video-jobs"
ALLOWED = {".md", ".json", ".txt", ".csv", ".yml", ".yaml"}
MAX_BYTES = 512 * 1024
SKIP_DIRS = {"matte", "inserts", "assets", "effect-previews", "style-samples", "sfx-extra", "frames", "cache", "tmp"}
MARKERS = ("transcript.json", "approved_subtitles.json", "subtitle-approval.json", "edit-plan.json")
SOURCES = ("source.mp4", "source.mov", "source.m4v")


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def safe_name(name: str) -> str:
    name = re.sub(r"[^\w.-]+", "_", name.strip(), flags=re.UNICODE).strip("._")
    if not name:
        raise SystemExit("job_memory: empty job name")
    return name[:80]


def text_files(job: Path) -> list[Path]:
    files = []
    for path in sorted(job.rglob("*")):
        rel = path.relative_to(job)
        if not path.is_file() or any(p in SKIP_DIRS or p.startswith(".") for p in rel.parts[:-1]):
            continue
        if path.suffix.lower() in ALLOWED and path.stat().st_size <= MAX_BYTES:
            files.append(path)
    return files


def source_video(job: Path) -> Path | None:
    for name in SOURCES:
        if (job / name).is_file():
            return job / name
    return None


def guess_name(job: Path) -> str | None:
    for marker in ("video-metadata.json", "transcript.json", "approved_subtitles.json"):
        path = job / marker
        if path.is_file():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            src = data.get("source_file") or data.get("source") or data.get("name")
            if isinstance(src, str) and src.strip():
                return safe_name(Path(src).stem)
    return None


def save(job: Path, name: str, drive_file_id: str | None = None, quiet: bool = False) -> Path:
    files = text_files(job)
    if not files:
        raise SystemExit(f"job_memory: no text files in {job}")
    dest = STORE / safe_name(name)
    old = {}
    manifest_path = dest / "manifest.json"
    if manifest_path.is_file():
        try:
            old = json.loads(manifest_path.read_text(encoding="utf-8"))
        except ValueError:
            old = {}
    files_dir = dest / "files"
    if files_dir.exists():
        shutil.rmtree(files_dir)
    hashes = {}
    for path in files:
        rel = path.relative_to(job).as_posix()
        target = files_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
        hashes[rel] = sha256(path)
    src = source_video(job)
    source = old.get("source", {})
    if src is not None:
        source = {**source, "file": src.name, "sha256": sha256(src), "bytes": src.stat().st_size}
    if drive_file_id:
        source["driveFileId"] = drive_file_id
    manifest = {"name": safe_name(name), "saved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "source": source, "sha256": hashes,
                "note": "Text files of a REEL AI STUDIO job. Restore with job_memory.py restore; the video is fetched "
                        "again from Drive and must match source.sha256 for the saved subtitle approval to hold."}
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if not quiet:
        print(f"Saved {len(hashes)} text files of job «{manifest['name']}» to {dest.relative_to(ROOT)}")
    return dest


def command_autosave(args: argparse.Namespace) -> None:
    job = Path(args.job_dir).resolve()
    if not job.is_dir() or not any((job / m).is_file() for m in MARKERS):
        return
    name = guess_name(job)
    if not name:
        return
    dest = STORE / name / "manifest.json"
    if dest.is_file():
        try:
            saved = json.loads(dest.read_text(encoding="utf-8")).get("sha256", {})
        except ValueError:
            saved = {}
        current = {p.relative_to(job).as_posix(): sha256(p) for p in text_files(job)}
        if current == saved:
            return
    save(job, name, quiet=True)


def command_save(args: argparse.Namespace) -> None:
    job = Path(args.job_dir).resolve()
    name = args.name or guess_name(job)
    if not name:
        raise SystemExit("job_memory: pass --name (no source name found in the job files)")
    save(job, name, args.drive_file_id)


def command_list(args: argparse.Namespace) -> None:
    if not STORE.is_dir():
        print("No saved video jobs.")
        return
    for manifest in sorted(STORE.glob("*/manifest.json")):
        data = json.loads(manifest.read_text(encoding="utf-8"))
        names = sorted(data.get("sha256", {}))
        approved = "subtitle-approval.json" in names
        print(f"{data['name']}: saved {data.get('saved_at', '?')}, {len(names)} files"
              f"{', subtitles approved' if approved else ''}"
              f"{', Drive ' + data['source']['driveFileId'] if data.get('source', {}).get('driveFileId') else ''}")


def command_restore(args: argparse.Namespace) -> None:
    src_dir = STORE / safe_name(args.name)
    manifest = json.loads((src_dir / "manifest.json").read_text(encoding="utf-8"))
    job = Path(args.job_dir).resolve()
    bad = []
    for rel, expected in manifest["sha256"].items():
        source = src_dir / "files" / rel
        target = job / rel
        if target.exists() and not args.force and sha256(target) != expected:
            raise SystemExit(f"job_memory: {target} already exists and differs; pass --force to overwrite")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        if sha256(target) != expected:
            bad.append(rel)
    if bad:
        raise SystemExit(f"job_memory: restored files do not match their SHA-256: {', '.join(bad)}")
    print(f"Restored {len(manifest['sha256'])} files of «{manifest['name']}» into {job} (SHA-256 checked).")
    drive = manifest.get("source", {}).get("driveFileId")
    print("Next: fetch the video again" + (f" (Drive file {drive})" if drive else "") +
          f" as {job / manifest.get('source', {}).get('file', 'source.mp4')}, then run: job_memory.py verify --name {manifest['name']}")


def command_verify(args: argparse.Namespace) -> None:
    manifest = json.loads((STORE / safe_name(args.name) / "manifest.json").read_text(encoding="utf-8"))
    expected = manifest.get("source", {}).get("sha256")
    job = Path(args.job_dir).resolve()
    video = source_video(job)
    if not expected:
        raise SystemExit("job_memory: no source SHA-256 was saved; ask the person to approve the subtitles again")
    if video is None:
        raise SystemExit(f"job_memory: no source video in {job}")
    if sha256(video) != expected:
        print("FAIL: the video differs from the one the subtitles were approved for. Ask the person to approve again.")
        raise SystemExit(1)
    print("PASS: same video as before; the saved subtitle approval still holds.")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--job-dir", default=str(JOB))
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("autosave").set_defaults(func=command_autosave)
    s = sub.add_parser("save")
    s.add_argument("--name")
    s.add_argument("--drive-file-id")
    s.set_defaults(func=command_save)
    sub.add_parser("list").set_defaults(func=command_list)
    r = sub.add_parser("restore")
    r.add_argument("--name", required=True)
    r.add_argument("--force", action="store_true")
    r.set_defaults(func=command_restore)
    v = sub.add_parser("verify")
    v.add_argument("--name", required=True)
    v.set_defaults(func=command_verify)
    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
