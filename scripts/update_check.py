#!/usr/bin/env python3
"""AI LAB: is there a newer version of the template? Checked quietly at the start of a chat.

    python3 scripts/update_check.py refresh    # SessionStart hook: compare this copy with the template (at most once a day)
    python3 scripts/update_check.py status     # show the cached result

What it does: makes a shallow, read-only clone of the official template into a temporary folder, runs the same
comparison as scripts/update_ai_lab.py (without --apply) and caches the counts in the git directory. scripts/env_check.py
reads that cache and tells Claude, who mentions it once at the start of the chat. It never changes the copy, never
touches .user-profile/, PROJECTS/ or personal rules, and never blocks the chat: a short time limit, any failure is
silent (and retried a few hours later).

Switch off: AI_LAB_UPDATE_CHECK=off. It is skipped inside the template itself (origin = the template).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import update_ai_lab as ual  # noqa: E402

ROOT = Path(os.environ.get("CLAUDE_PROJECT_DIR") or Path(__file__).resolve().parents[1])
STATE = "ai-lab-update-check.json"
OK_TTL = 24 * 3600        # a successful check is reused for a day
FAIL_TTL = 6 * 3600       # a failed one (offline, no access) is retried after a few hours
REMIND_AFTER = 7 * 24 * 3600   # the same pending update is mentioned again after a week
CLONE_TIMEOUT = 12        # seconds: the hook must never hold the chat


def git_dir(root: Path) -> Path | None:
    try:
        out = subprocess.run(["git", "-C", str(root), "rev-parse", "--git-dir"], capture_output=True, text=True,
                             timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        return None
    path = Path(out.stdout.strip())
    return path if path.is_absolute() else (root / path)


def read_state(gdir: Path | None) -> dict:
    if gdir is None:
        return {}
    try:
        data = json.loads((gdir / STATE).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def write_state(gdir: Path | None, state: dict) -> None:
    if gdir is None:
        return
    try:
        (gdir / STATE).write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def norm_url(url: str) -> str:
    url = url.strip().lower().rstrip("/")
    for prefix in ("https://", "http://", "git@github.com:", "ssh://git@github.com/"):
        if url.startswith(prefix):
            url = url[len(prefix):]
    if url.startswith("www."):
        url = url[4:]
    return url[:-4] if url.endswith(".git") else url


def is_template_itself(root: Path, source: str) -> bool:
    try:
        out = subprocess.run(["git", "-C", str(root), "remote", "get-url", "origin"], capture_output=True,
                             text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return False
    return out.returncode == 0 and norm_url(out.stdout) == norm_url(source)


def fetch(source: str, workdir: Path, timeout: float) -> Path:
    local = Path(source).expanduser()
    if local.is_dir():
        return local.resolve()
    target = workdir / "source"
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    subprocess.run(["git", "clone", "--quiet", "--depth", "1", "--branch", "main", source, str(target)],
                   capture_output=True, text=True, timeout=timeout, env=env, check=True)
    return target


def summarize(plan: dict) -> dict:
    changed = sorted(plan["add"] + plan["update"])
    fingerprint = hashlib.sha256("\n".join(changed).encode("utf-8")).hexdigest()[:16]
    return {"add": len(plan["add"]), "update": len(plan["update"]), "conflict": len(plan["conflict"]),
            "count": len(changed), "fingerprint": fingerprint, "new_version": plan.get("new_version")}


def refresh(root: Path, source: str = ual.DEFAULT_TEMPLATE_URL, force: bool = False,
            timeout: float = CLONE_TIMEOUT) -> dict:
    """Compare the copy with the template unless a fresh result exists. Never raises."""
    if os.environ.get("AI_LAB_UPDATE_CHECK", "").lower() in {"off", "0", "false"}:
        return {"status": "off"}
    gdir = git_dir(root)
    if gdir is None or not (root / "CLAUDE.md").exists() or not (root / ".claude").is_dir():
        return {"status": "not_applicable"}
    state = read_state(gdir)
    age = time.time() - float(state.get("checked", 0) or 0)
    if not force and age < (OK_TTL if state.get("ok") else FAIL_TTL):
        return {"status": "cached", **state}
    if is_template_itself(root, source):
        return {"status": "template_itself"}
    keep = {k: state[k] for k in ("announced_fp", "announced_at") if k in state}
    try:
        with tempfile.TemporaryDirectory(prefix="ai-lab-update-check-") as tmp:
            source_root = fetch(source, Path(tmp), timeout)
            if not (source_root / "CLAUDE.md").exists():
                raise ual.UpdateError("not a template")
            new = {"ok": True, "checked": time.time(), **summarize(ual.plan_update(root, source_root)), **keep}
    except Exception:  # offline, no access, timeout, odd copy: silent, retried later
        new = {"ok": False, "checked": time.time(), **keep}
    write_state(gdir, new)
    return {"status": "checked", **new}


def pending(root: Path, mark_announced: bool = False) -> dict | None:
    """The cached result if there is something to update and it is worth mentioning; None otherwise.

    mark_announced=True (session-start hook): the same update is mentioned once, and again after a week."""
    gdir = git_dir(root)
    state = read_state(gdir)
    if not state.get("ok") or int(state.get("count", 0) or 0) <= 0:
        return None
    if mark_announced:
        same = state.get("announced_fp") == state.get("fingerprint")
        recent = time.time() - float(state.get("announced_at", 0) or 0) < REMIND_AFTER
        if same and recent:
            return None
        state["announced_fp"], state["announced_at"] = state.get("fingerprint"), time.time()
        write_state(gdir, state)
    return state


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AI LAB: перевірка нової версії шаблону")
    parser.add_argument("command", choices=["refresh", "status"])
    parser.add_argument("--root", default=str(ROOT))
    parser.add_argument("--force", action="store_true", help="не користуватися кешем")
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    if args.command == "refresh":
        result = refresh(root, force=args.force)
    else:
        result = {"status": "cached", **read_state(git_dir(root))}
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
