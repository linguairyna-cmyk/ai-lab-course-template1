#!/usr/bin/env python3
"""AI LAB: prepare the video toolkit in the background at the start of a cloud chat.

    python3 scripts/cloud_prep.py start    # SessionStart: start the setup in the background if needed (silent)
    python3 scripts/cloud_prep.py status   # not_needed | not_started | running | done | failed (+ JSON with --json)
    python3 scripts/cloud_prep.py wait     # wait for a running background setup (default up to 15 min)

Only in a Claude Code cloud session (CLAUDE_CODE_REMOTE=true); never on the person's own computer.
`start` does nothing when FFmpeg and speech recognition are already installed (for example, the chat
runs in an "AI LAB" environment whose setup script prepared them) or when AI_LAB_CLOUD_PREP=off.
The setup itself is VIDEO-EDITING-TOOLKIT/scripts/setup_cloud_environment.sh; its log and state live
in the git directory (never committed). setup_cloud_environment.sh calls `wait` first, so a manual run
never collides with the background one.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(os.environ.get("CLAUDE_PROJECT_DIR") or Path(__file__).resolve().parents[1])
SETUP = Path("VIDEO-EDITING-TOOLKIT") / "scripts" / "setup_cloud_environment.sh"
STATE = "ai-lab-cloud-prep.json"
LOG = "ai-lab-cloud-prep.log"
CHILD_ENV = "AI_LAB_PREP_CHILD"

sys.path.insert(0, str(Path(__file__).resolve().parent))
import env_check  # noqa: E402  (video_ready, is_cloud, git_dir, read_json)


def paths(root: Path) -> tuple[Path, Path] | None:
    gdir = env_check.git_dir(root)
    return (gdir / STATE, gdir / LOG) if gdir else None


def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except (OSError, ValueError):
        return False
    try:  # a finished child that nobody reaped is a zombie: treat it as not running
        stat = Path(f"/proc/{pid}/stat").read_text()
        return stat.rsplit(")", 1)[1].split()[0] != "Z"
    except (OSError, IndexError):
        return True


def status(root: Path) -> dict:
    """not_needed | not_started | running | done | failed, with the state file's fields."""
    if not env_check.is_cloud():
        return {"status": "not_needed", "reason": "not a cloud session"}
    found = paths(root)
    state = env_check.read_json(found[0]) if found else {}
    if state.get("pid") and "exit" not in state and pid_alive(int(state["pid"])):
        return {**state, "status": "running", "log": str(found[1])}
    if "exit" in state:
        return {**state, "status": "done" if state["exit"] == 0 else "failed", "log": str(found[1])}
    if env_check.video_ready(root):
        return {"status": "not_needed", "reason": "already installed"}
    if state.get("pid"):  # the process is gone without writing its exit code (container restarted)
        return {**state, "status": "failed", "log": str(found[1]), "reason": "interrupted"}
    return {"status": "not_started"}


def start(root: Path) -> dict:
    if os.environ.get("AI_LAB_CLOUD_PREP", "").lower() == "off":
        return {"status": "off"}
    current = status(root)
    if current["status"] in {"not_needed", "running", "done"}:
        return current
    found = paths(root)
    script = root / SETUP
    if not found or not script.is_file():
        return {"status": "not_started", "reason": "no git directory or setup script"}
    state_file, log_file = found
    # The wrapper records the exit code, so `status` can tell done from failed after the process ends.
    wrapper = (f'bash "{script}"; code=$?; python3 - "$code" "{state_file}" <<\'PY\'\n'
               "import json, sys, time\n"
               "p = sys.argv[2]\n"
               "try:\n    s = json.load(open(p))\nexcept Exception:\n    s = {}\n"
               "s.update(exit=int(sys.argv[1]), finished=time.time())\n"
               "import os\n"
               "json.dump(s, open(p + '.tmp', 'w'))\n"
               "os.replace(p + '.tmp', p)\n"
               "PY\n")
    with open(log_file, "w", encoding="utf-8") as log:
        proc = subprocess.Popen(["bash", "-c", wrapper], cwd=root, stdin=subprocess.DEVNULL, stdout=log,
                                stderr=subprocess.STDOUT, start_new_session=True,
                                env={**os.environ, CHILD_ENV: "1"})
    state = {"pid": proc.pid, "started": time.time()}
    # A fast run may already have recorded its exit code: keep it. Both sides replace the file atomically,
    # so a reader never sees it half-written (an empty read used to look like «not_started»).
    finished = env_check.read_json(state_file)
    if "exit" in finished:
        state.update(exit=finished["exit"], finished=finished.get("finished"))
    tmp = state_file.with_suffix(".tmp")
    tmp.write_text(json.dumps(state), encoding="utf-8")
    os.replace(tmp, state_file)
    return {**state, "status": "running", "log": str(log_file)}


def wait(root: Path, timeout: float, poll: float = 5.0) -> dict:
    deadline = time.time() + timeout
    current = status(root)
    while current["status"] == "running" and time.time() < deadline:
        time.sleep(poll)
        current = status(root)
    return current


MESSAGES = {
    "not_needed": "Підготовка не потрібна: програми для монтажу вже встановлені (або це не хмарна сесія).",
    "not_started": "Фонова підготовка не запускалась.",
    "running": "Програми для монтажу встановлюються у фоні.",
    "done": "Фонова підготовка завершена: програми для монтажу готові.",
    "failed": "Фонова підготовка не завершилась. Запусти: bash VIDEO-EDITING-TOOLKIT/scripts/setup_cloud_environment.sh",
    "off": "Фонова підготовка вимкнена (AI_LAB_CLOUD_PREP=off).",
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AI LAB: background video-toolkit setup in cloud chats")
    parser.add_argument("command", choices=["start", "status", "wait"])
    parser.add_argument("--root", default=str(ROOT))
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--timeout", type=float, default=900)
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    if args.command == "start":
        try:
            result = start(root)
        except Exception as exc:  # a SessionStart step must never break the chat
            result = {"status": "not_started", "reason": str(exc)}
        if args.json:
            print(json.dumps(result, ensure_ascii=False))
        return 0
    result = status(root) if args.command == "status" else wait(root, args.timeout)
    print(json.dumps(result, ensure_ascii=False) if args.json else MESSAGES.get(result["status"], result["status"]))
    return 0 if args.command == "status" or result["status"] != "running" else 1


if __name__ == "__main__":
    raise SystemExit(main())
