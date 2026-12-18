#!/usr/bin/env python3
"""AI LAB memory: keep .user-profile/ between chats in the person's own private GitHub repository.

Cloud sessions of Claude Code start every chat from a fresh clone, and .user-profile/ is
git-ignored, so without this every chat would start from a blank page. This script copies the
profile into a separate branch of the same repository (default: ``ai-lab-memory``) and back.
The branch has its own history, never touches ``main`` and is never part of the participants'
template (``Use this template`` copies only the default branch).

    python3 scripts/memory.py sync              # pull changes from other chats, save local ones
    python3 scripts/memory.py sync --if-changed # do nothing unless something changed locally
    python3 scripts/memory.py status            # what would be saved; no network writes

Hooks (.claude/settings.json): SessionStart runs ``sync --hook session-start``; Stop runs
``sync --if-changed --hook stop``. In hook mode the script never fails the session.

Safety rules (also in CLAUDE.md):
  * only text files (.md, .json, .txt, .csv, .yml, .yaml) up to 512 KB; never photos, video, audio;
  * a file that looks like it holds a password, token or key is skipped and reported;
  * never saves into a public repository (checked through the GitHub API, cached for a day);
  * AI_LAB_MEMORY=off switches everything off.

Several clients in one repository (multi-client mode): when the repository root holds
``ai-lab-clients.json`` (``{"clients": {"anna": "Анна", ...}}``), every client has its own branch
``ai-lab-memory-<id>`` and the script refuses to run until a client is named
(``--client <id>`` or ``AI_LAB_CLIENT``). It also refuses to save a local profile that was
restored for another client (or for nobody): a wrong or forgotten name stops the sync instead
of mixing two people's profiles. Without the file nothing changes (one person, ``ai-lab-memory``).

Merging: three-way per file against the snapshot of the last sync
(.user-profile/.memory-state.json). A file changed in only one place wins; if both this chat and
another chat changed the same file, this chat's version is kept and the other one is saved next
to it as ``<name>.conflict-<date><ext>`` so nothing is lost. Old versions stay in the branch
history.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

PROFILE_DIR = ".user-profile"
STATE_FILE = ".memory-state.json"
DEFAULT_BRANCH = os.environ.get("AI_LAB_MEMORY_BRANCH", "ai-lab-memory")
BRANCH = DEFAULT_BRANCH  # set per run by resolve_client()
CLIENTS_FILE = "ai-lab-clients.json"
CLIENT_PREFIX = "ai-lab-memory-"
CLIENT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
REMOTE = os.environ.get("AI_LAB_MEMORY_REMOTE", "origin")
LOCAL_REF = "refs/ai-lab/memory"
TREE_PREFIX = "profile/"
ALLOWED_SUFFIXES = {".md", ".json", ".txt", ".csv", ".yml", ".yaml"}
MAX_FILE_BYTES = 512 * 1024
VISIBILITY_CACHE = "ai-lab-memory-visibility.json"
VISIBILITY_TTL = 24 * 3600
ERROR_FILE = "ai-lab-memory-last-error.txt"
AUTHOR = {"GIT_AUTHOR_NAME": "AI LAB", "GIT_AUTHOR_EMAIL": "ai-lab@users.noreply.github.com",
          "GIT_COMMITTER_NAME": "AI LAB", "GIT_COMMITTER_EMAIL": "ai-lab@users.noreply.github.com"}

SECRET_PATTERNS = [
    re.compile(r"\b(?:sk-[A-Za-z0-9_-]{20,}|ghp_[A-Za-z0-9]{30,}|gho_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}"
               r"|AKIA[0-9A-Z]{16}|xox[baprs]-[A-Za-z0-9-]{10,}|AIza[0-9A-Za-z_-]{35}|\d{8,10}:AA[0-9A-Za-z_-]{30,})"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"(?i)\b(?:password|passwd|пароль|api[_-]?key|secret|token|токен)\s*[:=]\s*\S{6,}"),
]

README = """# AI LAB — пам'ять між чатами

Ця гілка зберігає особистий профіль AI LAB (`.user-profile/`) між чатами Claude Code.
Її веде скрипт `scripts/memory.py` автоматично: на початку чату профіль підтягується,
після кожної відповіді зміни зберігаються.

- Не зливай цю гілку в `main` і не редагуй її вручну.
- Тут лише текстові файли профілю. Фото, відео, паролі й токени сюди не потрапляють.
- Репозиторій має лишатися приватним. У публічний репозиторій пам'ять не зберігається.
- Попередні версії файлів — в історії цієї гілки.
"""


class MemoryError_(Exception):
    pass


# Errors that usually pass by themselves: the cloud session's GitHub access is not ready yet
# (right after a chat starts or resumes) or the network blinked. Such calls are retried.
TRANSIENT_ERRORS = ("could not read Username", "could not read Password", "Authentication failed",
                    "terminal prompts disabled", "The requested URL returned error: 5", "returned error: 429",
                    "Could not resolve host", "Connection timed out", "Connection reset", "Operation timed out",
                    "Failed to connect", "unable to access", "RPC failed", "early EOF")
RETRY_DELAYS = tuple(float(x) for x in os.environ.get("AI_LAB_MEMORY_RETRY_DELAYS", "2,5").split(",") if x)


def is_transient(err: str) -> bool:
    return any(k in err for k in TRANSIENT_ERRORS)


def explain(err: str) -> str:
    """Plain-language reason for a network error (the raw git text stays at the end for diagnosis)."""
    raw = err.strip().splitlines()[-1][:200] if err.strip() else ""
    if any(k in err for k in ("could not read Username", "could not read Password", "Authentication failed",
                              "terminal prompts disabled")):
        why = ("GitHub тимчасово не дав доступу до репозиторію (у цьому чаті ще не було входу в GitHub). "
               "Зазвичай це минає саме за хвилину: профіль збережеться після наступної відповіді. "
               "Якщо повторюється в кожному чаті — перевір, що GitHub підключено до Claude і Claude GitHub App має доступ до цього репозиторію.")
    elif "Repository not found" in err or "not found" in err.lower():
        why = "GitHub не знайшов репозиторій або Claude не має до нього доступу."
    else:
        why = "Немає зв'язку з GitHub (мережа). Зазвичай минає саме: профіль збережеться після наступної відповіді."
    return f"{why} [git: {raw}]" if raw else why


def git_net(root: Path, *args: str) -> subprocess.CompletedProcess:
    """A git command that talks to GitHub, retried on errors that usually pass by themselves."""
    for delay in (*RETRY_DELAYS, None):
        r = git(root, *args, check=False)
        if r.returncode == 0 or delay is None or not is_transient(r.stderr.decode(errors="replace")):
            return r
        time.sleep(delay)
    return r


# ── git helpers ────────────────────────────────────────────────────────────────

def git(root: Path, *args: str, input: bytes | None = None, env: dict | None = None,
        check: bool = True) -> subprocess.CompletedProcess:
    full_env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", **(env or {})}
    result = subprocess.run(["git", *args], cwd=root, input=input, capture_output=True, env=full_env,
                            timeout=60)
    if check and result.returncode != 0:
        raise MemoryError_(f"git {' '.join(args[:2])}: {result.stderr.decode(errors='replace').strip()[:300]}")
    return result


def git_dir(root: Path) -> Path:
    out = git(root, "rev-parse", "--absolute-git-dir").stdout.decode().strip()
    return Path(out)


def is_git_repo(root: Path) -> bool:
    try:
        r = git(root, "rev-parse", "--is-inside-work-tree", check=False)
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 0 and r.stdout.decode().strip() == "true"


def remote_url(root: Path) -> str | None:
    r = git(root, "remote", "get-url", REMOTE, check=False)
    return r.stdout.decode().strip() or None if r.returncode == 0 else None


def hash_blob(root: Path, data: bytes, write: bool) -> str:
    args = ["hash-object", "--stdin"] + (["-w"] if write else [])
    return git(root, *args, input=data).stdout.decode().strip()


def read_blob(root: Path, sha: str) -> bytes:
    return git(root, "cat-file", "blob", sha).stdout


# ── GitHub visibility ──────────────────────────────────────────────────────────

SLUG_RE = re.compile(r"(?:github\.com[:/]|/git/)([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?$")


def github_slug(url: str | None) -> str | None:
    if not url:
        return None
    m = SLUG_RE.search(url)
    return f"{m.group(1)}/{m.group(2)}" if m else None


def check_visibility(slug: str) -> str:
    """'private', 'public' or 'unknown'."""
    try:
        r = subprocess.run(["gh", "api", f"repos/{slug}", "--jq", ".private"], capture_output=True,
                           text=True, timeout=20)
        if r.returncode == 0 and r.stdout.strip() in {"true", "false"}:
            return "private" if r.stdout.strip() == "true" else "public"
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        req = urllib.request.Request(f"https://api.github.com/repos/{slug}",
                                     headers={"Accept": "application/vnd.github+json", "User-Agent": "ai-lab-memory"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.load(resp)
        return "private" if data.get("private") else "public"
    except urllib.error.HTTPError as exc:
        # A private repository is invisible without a token: GitHub answers 404.
        return "private" if exc.code == 404 else "unknown"
    except (OSError, ValueError):
        return "unknown"


def visibility(root: Path, slug: str | None) -> str:
    forced = os.environ.get("AI_LAB_MEMORY_VISIBILITY")  # tests only
    if forced:
        return forced
    if not slug:
        return "unknown"
    cache = git_dir(root) / VISIBILITY_CACHE
    try:
        data = json.loads(cache.read_text(encoding="utf-8"))
        if data.get("slug") == slug and time.time() - data.get("checked", 0) < VISIBILITY_TTL \
                and data.get("visibility") in {"private", "public"}:
            return data["visibility"]
    except (OSError, ValueError):
        pass
    result = check_visibility(slug)
    if result != "unknown":
        try:
            cache.write_text(json.dumps({"slug": slug, "visibility": result, "checked": time.time()}), encoding="utf-8")
        except OSError:
            pass
    return result


# ── clients (several people in one repository) ────────────────────────────────

def load_clients(root: Path) -> dict[str, str] | None:
    """Clients of multi-client mode (id → display name), or None when the mode is off.

    A broken file never falls back to the single-person branch: that would mix profiles."""
    path = root / CLIENTS_FILE
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        clients = data["clients"]
        if not isinstance(clients, dict) or not clients:
            raise ValueError
    except (OSError, ValueError, KeyError, TypeError):
        raise MemoryError_(f"Файл {CLIENTS_FILE} пошкоджений: пам'ять не запущено, щоб не змішати профілі клієнтів. "
                           'Потрібен вигляд {"clients": {"anna": "Анна"}}.')
    bad = [cid for cid in clients if not isinstance(cid, str) or not CLIENT_ID_RE.match(cid)]
    if bad:
        raise MemoryError_(f"У {CLIENTS_FILE} неправильне ім'я клієнта: {', '.join(map(str, bad))}. "
                           "Лише малі латинські літери, цифри й дефіс, наприклад «anna».")
    return {cid: str(name or cid) for cid, name in clients.items()}


def resolve_client(root: Path, client: str | None) -> tuple[str, str | None, str | None]:
    """Branch, client id and display name for this run; raises when the client is missing or unknown."""
    global BRANCH
    clients = load_clients(root)
    client = (client or os.environ.get("AI_LAB_CLIENT") or "").strip().lower() or None
    if clients is None:
        if client:
            raise MemoryError_(f"Названо клієнта «{client}», але режим кількох клієнтів не ввімкнено "
                               f"(у корені немає {CLIENTS_FILE}). Пам'ять не запущено.")
        BRANCH = DEFAULT_BRANCH
        return BRANCH, None, None
    listed = ", ".join(f"{cid} ({name})" for cid, name in clients.items())
    if not client:
        raise MemoryError_("Увімкнено режим кількох клієнтів: пам'ять не запускається, доки не названо клієнта. "
                           f"Запусти: python3 scripts/memory.py sync --client <ім'я>. Клієнти: {listed}.")
    if client not in clients:
        raise MemoryError_(f"Клієнта «{client}» немає в {CLIENTS_FILE}. Пам'ять не запущено. Клієнти: {listed}.")
    BRANCH = CLIENT_PREFIX + client
    return BRANCH, client, clients[client]


def check_owner(root: Path, state: dict, has_files: bool, client: str | None, adopt: bool) -> None:
    """Refuse to sync a local profile that belongs to someone else (multi-client mode only)."""
    if client is None or not has_files:
        return
    owner = state.get("client")
    if owner == client:
        return
    if owner is None and adopt:
        return
    if owner is None:
        raise MemoryError_(f"У папці {PROFILE_DIR}/ є профіль, але не відомо, чий він. Нічого не збережено. "
                           f"Якщо це точно профіль клієнта «{client}», запусти sync --client {client} --adopt; "
                           "якщо ні — почни нову розмову в проєкті потрібного клієнта.")
    raise MemoryError_(f"У папці {PROFILE_DIR}/ профіль клієнта «{owner}», а названо «{client}». "
                       "Нічого не збережено й не відновлено, щоб не змішати профілі. "
                       "Почни нову розмову в проєкті потрібного клієнта.")


# ── local profile ──────────────────────────────────────────────────────────────

def profile_files(root: Path) -> tuple[dict[str, bytes], list[str]]:
    """Text files of .user-profile/ that may be saved, and notes about skipped files."""
    base = root / PROFILE_DIR
    files: dict[str, bytes] = {}
    skipped: list[str] = []
    if not base.is_dir():
        return files, skipped
    for path in sorted(base.rglob("*")):
        if not path.is_file() or path.is_symlink():
            continue
        rel = path.relative_to(base).as_posix()
        if rel == STATE_FILE or any(part.startswith(".") for part in rel.split("/")):
            continue
        if path.suffix.lower() not in ALLOWED_SUFFIXES:
            continue  # photos, video, audio and other binaries never leave the machine
        try:
            data = path.read_bytes()
        except OSError:
            continue
        if len(data) > MAX_FILE_BYTES:
            skipped.append(f"{rel}: завеликий файл (понад {MAX_FILE_BYTES // 1024} КБ)")
            continue
        text = data.decode("utf-8", errors="replace")
        if any(p.search(text) for p in SECRET_PATTERNS):
            skipped.append(f"{rel}: схоже на пароль, токен або ключ — не збережено")
            continue
        files[rel] = data
    return files, skipped


def load_state(root: Path) -> dict:
    try:
        data = json.loads((root / PROFILE_DIR / STATE_FILE).read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("files"), dict):
            return data
    except (OSError, ValueError):
        pass
    return {"commit": None, "files": {}}


def save_state(root: Path, commit: str | None, files: dict[str, str], client: str | None = None) -> None:
    base = root / PROFILE_DIR
    base.mkdir(exist_ok=True)
    (base / STATE_FILE).write_text(json.dumps({"commit": commit, "branch": BRANCH, "client": client, "files": files,
                                               "synced": datetime.now().isoformat(timespec="seconds")},
                                              ensure_ascii=False, indent=1), encoding="utf-8")


# ── remote branch ──────────────────────────────────────────────────────────────

def fetch_remote(root: Path) -> str | None:
    """Fetch the memory branch into a private ref. Returns its commit or None if the branch is absent."""
    r = git_net(root, "fetch", "--quiet", "--no-tags", "--no-write-fetch-head", REMOTE,
                f"+refs/heads/{BRANCH}:{LOCAL_REF}")
    if r.returncode != 0:
        err = r.stderr.decode(errors="replace")
        if "couldn't find remote ref" in err or "could not find remote ref" in err.lower():
            git(root, "update-ref", "-d", LOCAL_REF, check=False)
            return None
        raise MemoryError_(f"Не вдалося відкрити гілку пам'яті. {explain(err)}")
    return git(root, "rev-parse", LOCAL_REF).stdout.decode().strip()


def remote_files(root: Path, commit: str | None) -> dict[str, str]:
    if not commit:
        return {}
    out = git(root, "ls-tree", "-r", "-z", commit).stdout.decode()
    files = {}
    for entry in filter(None, out.split("\0")):
        meta, path = entry.split("\t", 1)
        _mode, kind, sha = meta.split()
        if kind == "blob" and path.startswith(TREE_PREFIX):
            files[path[len(TREE_PREFIX):]] = sha
    return files


def build_commit(root: Path, files: dict[str, str], parent: str | None, message: str) -> str:
    readme_sha = hash_blob(root, README.encode("utf-8"), write=True)
    with tempfile.TemporaryDirectory() as tmp:
        env = {"GIT_INDEX_FILE": str(Path(tmp) / "index")}
        entries = [f"100644 {readme_sha}\tREADME.md"]
        entries += [f"100644 {sha}\t{TREE_PREFIX}{path}" for path, sha in sorted(files.items())]
        git(root, "update-index", "--add", "--index-info", input=("\n".join(entries) + "\n").encode(), env=env)
        tree = git(root, "write-tree", env=env).stdout.decode().strip()
    if parent:
        parent_tree = git(root, "rev-parse", f"{parent}^{{tree}}").stdout.decode().strip()
        if parent_tree == tree:
            return parent
    args = ["commit-tree", tree, "-m", message] + (["-p", parent] if parent else [])
    return git(root, *args, env=AUTHOR).stdout.decode().strip()


def conflict_name(path: str) -> str:
    stamp = datetime.now().strftime("%Y-%m-%d-%H%M")
    p = Path(path)
    return str(p.with_name(f"{p.stem}.conflict-{stamp}{p.suffix}").as_posix())


# ── sync ───────────────────────────────────────────────────────────────────────

def merge(base: dict[str, str], local: dict[str, str], remote: dict[str, str]) -> tuple[dict[str, str], list[str]]:
    result: dict[str, str] = {}
    conflicts: list[str] = []
    for path in sorted(set(base) | set(local) | set(remote)):
        b, l, r = base.get(path), local.get(path), remote.get(path)
        if l == r:
            chosen = l
        elif l == b:
            chosen = r          # changed only in another chat
        elif r == b:
            chosen = l          # changed only here
        else:
            chosen = l          # changed in both: keep this chat's version, keep the other next to it
            if r is not None:
                copy = conflict_name(path)
                result[copy] = r
                conflicts.append(f"{path} → копія з іншого чату: {copy}")
        if chosen is not None:
            result[path] = chosen
    return result, conflicts


def sync(root: Path, if_changed: bool = False, push: bool = True, client: str | None = None,
         adopt: bool = False) -> dict:
    report: dict = {"ok": True, "restored": [], "saved": [], "deleted": [], "skipped": [], "conflicts": [],
                    "message": ""}
    if os.environ.get("AI_LAB_MEMORY", "").lower() in {"off", "0", "false", "no"}:
        report["message"] = "Пам'ять вимкнено (AI_LAB_MEMORY=off)."
        return report
    _branch, client, client_name = resolve_client(root, client)
    if client:
        report["client"] = f"{client_name} ({client})"
    if not is_git_repo(root):
        report["message"] = "Не git-репозиторій — пам'ять не підключена."
        return report
    url = remote_url(root)
    if not url:
        report["message"] = "Немає підключеного GitHub-репозиторію — пам'ять лише на цьому комп'ютері."
        return report

    local_bytes, skipped = profile_files(root)
    report["skipped"] = skipped
    state = load_state(root)
    check_owner(root, state, bool(local_bytes), client, adopt)
    base = state["files"] if state.get("client") == client else {}
    local = {path: hash_blob(root, data, write=False) for path, data in local_bytes.items()}
    if if_changed and local == base:
        return report

    slug = github_slug(url)
    vis = visibility(root, slug)
    if vis == "public":
        report["ok"] = False
        report["message"] = (f"Репозиторій {slug or url} публічний — пам'ять у нього не зберігається. "
                             "Зроби репозиторій приватним (Settings → General → Danger Zone → Change visibility).")
        return report

    remote_commit = fetch_remote(root)
    remote = remote_files(root, remote_commit)
    merged, conflicts = merge(base, local, remote)
    commit = remote_commit
    if push and merged != remote:
        for data in local_bytes.values():
            hash_blob(root, data, write=True)
        commit, merged, remote = push_with_retry(root, base, local, remote_commit, remote, merged)
        report["saved"] = sorted(p for p in merged if remote.get(p) != merged[p])
        report["deleted"] = sorted(p for p in remote if p not in merged)
    report["conflicts"] = [c for c in conflicts if c.split(" → ")[0] in merged]

    # Bring the local folder in line with the merged result.
    profile = root / PROFILE_DIR
    for path, sha in merged.items():
        if local.get(path) != sha:
            target = profile / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(read_blob(root, sha))
            report["restored"].append(path)
    for path in local:
        if path not in merged:
            (profile / path).unlink(missing_ok=True)
            if path not in report["deleted"]:
                report["deleted"].append(path)

    if push or merged == remote:
        save_state(root, commit, merged, client)
    else:  # pull-only: remember what the branch holds so local edits are still saved later
        save_state(root, remote_commit, remote, client)
    return report


def push_with_retry(root: Path, base: dict[str, str], local: dict[str, str], parent: str | None,
                    remote: dict[str, str], merged: dict[str, str]) -> tuple[str | None, dict, dict]:
    for attempt in range(3):
        if merged == remote:
            return parent, merged, remote
        changed = sorted(p for p in merged if remote.get(p) != merged[p])
        removed = sorted(p for p in remote if p not in merged)
        message = "Пам'ять AI LAB: " + ", ".join((changed + [f"−{p}" for p in removed])[:8])
        commit = build_commit(root, merged, parent, message)
        r = git_net(root, "push", "--quiet", REMOTE, f"{commit}:refs/heads/{BRANCH}")
        if r.returncode == 0:
            git(root, "update-ref", LOCAL_REF, commit, check=False)
            return commit, merged, remote
        err = r.stderr.decode(errors="replace")
        if not any(k in err for k in ("rejected", "fetch first", "non-fast-forward")):
            raise MemoryError_(f"GitHub не прийняв збереження пам'яті. {explain(err)}")
        time.sleep(1 + attempt)
        parent = fetch_remote(root)
        remote = remote_files(root, parent)
        merged, _ = merge(base, local, remote)
    raise MemoryError_("не вдалося зберегти пам'ять: гілку одночасно змінює інший чат, спробуй ще раз")


def status(root: Path, client: str | None = None) -> dict:
    _branch, client, _name = resolve_client(root, client)
    local_bytes, skipped = profile_files(root)
    state = load_state(root)
    local = {p: hash_blob(root, d, write=False) for p, d in local_bytes.items()} if is_git_repo(root) else {}
    changed = sorted(p for p in local if state["files"].get(p) != local[p])
    deleted = sorted(p for p in state["files"] if p not in local)
    return {"ok": True, "branch": BRANCH, "client": client, "profile_client": state.get("client"), "last_commit": state.get("commit"), "synced": state.get("synced"),
            "changed": changed, "deleted": deleted, "skipped": skipped, "files": len(local)}


# ── hooks & CLI ────────────────────────────────────────────────────────────────

def hook_output(root: Path, mode: str, report: dict) -> dict | None:
    """Hook JSON to print. Errors are shown once (until they change), not after every answer."""
    error = "" if report["ok"] else report["message"]
    note_file = None
    try:
        note_file = git_dir(root) / ERROR_FILE
    except MemoryError_:
        pass
    previous = ""
    if note_file:
        try:
            previous = note_file.read_text(encoding="utf-8")
        except OSError:
            pass
        try:
            if error:
                note_file.write_text(error, encoding="utf-8")
            else:
                note_file.unlink(missing_ok=True)
        except OSError:
            pass
    lines = []
    if mode == "session-start":
        if report.get("client"):
            lines.append(f"[AI LAB — КЛІЄНТ] Цей чат працює з профілем клієнта {report['client']} "
                         f"(гілка «{BRANCH}»). Назви клієнта людині в першій відповіді.")
        if report["restored"]:
            lines.append(f"[AI LAB — ПАМ'ЯТЬ] Профіль відновлено з приватної гілки «{BRANCH}»: "
                         f"{len(report['restored'])} файл(ів). Працюй із .user-profile/ як зазвичай; "
                         "зміни зберігаються автоматично після кожної відповіді (scripts/memory.py).")
        if report["conflicts"]:
            lines.append("Конфлікти між чатами (обидві версії збережено): " + "; ".join(report["conflicts"]))
        if report["skipped"]:
            lines.append("Не збережено: " + "; ".join(report["skipped"]))
        if error:
            lines.append(f"[AI LAB — ПАМ'ЯТЬ НЕ ПРАЦЮЄ] {error} Коротко скажи про це людині українською.")
        if lines:
            return {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": "\n".join(lines)}}
        return None
    # Stop hook: speak only about something new.
    messages = []
    if error and error != previous:
        messages.append(f"Пам'ять AI LAB не збережено: {error}")
    if report["conflicts"]:
        messages.append("Пам'ять AI LAB: інший чат змінив ті самі файли, обидві версії збережено.")
    if report["skipped"] and report["saved"]:
        messages.append("Пам'ять AI LAB: " + "; ".join(report["skipped"]))
    if messages:
        return {"systemMessage": " ".join(messages)}
    return None


def env_check_context(root: Path) -> str:
    """Run scripts/env_check.py --hook AFTER the sync, so it reports this chat's real memory and profile.

    Claude Code runs the hooks of one event in parallel: as a separate SessionStart hook the check
    used to read the result of an earlier attempt and the profile before it was restored."""
    script = Path(__file__).resolve().parent / "env_check.py"
    try:
        r = subprocess.run([sys.executable, str(script), "--hook", "--root", str(root)], input="{}",
                           capture_output=True, text=True, timeout=20)
        return json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"] if r.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        return ""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("command", choices=["sync", "status"])
    parser.add_argument("--root", default=os.environ.get("CLAUDE_PROJECT_DIR") or str(Path(__file__).resolve().parents[1]))
    parser.add_argument("--if-changed", action="store_true", help="skip the network unless the profile changed locally")
    parser.add_argument("--no-push", action="store_true", help="only pull from the memory branch")
    parser.add_argument("--hook", choices=["session-start", "stop"], help="hook mode: never fails, prints hook JSON")
    parser.add_argument("--with-env-check", action="store_true",
                        help="session-start hook: run scripts/env_check.py after the sync and add its report")
    parser.add_argument("--client", help="multi-client mode: the client whose profile this chat works with")
    parser.add_argument("--adopt", action="store_true",
                        help="multi-client mode: claim an unmarked local profile for --client (never a profile of another client)")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()

    if args.hook:
        try:
            sys.stdin.read() if not sys.stdin.isatty() else None
        except OSError:
            pass
        try:
            report = sync(root, if_changed=args.if_changed, push=not args.no_push, client=args.client)
        except Exception as exc:  # a hook must never break the chat
            report = {"ok": False, "message": str(exc), "restored": [], "saved": [], "deleted": [],
                      "skipped": [], "conflicts": []}
        try:
            output = hook_output(root, args.hook, report)
        except Exception:
            output = None
        if args.hook == "session-start" and args.with_env_check:
            env_context = env_check_context(root)
            if env_context:
                memory_context = (output or {}).get("hookSpecificOutput", {}).get("additionalContext", "")
                output = {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext":
                          "\n".join(c for c in (env_context, memory_context) if c)}}
        if output:
            print(json.dumps(output, ensure_ascii=False))
        return 0

    try:
        report = (status(root, args.client) if args.command == "status"
                  else sync(root, args.if_changed, not args.no_push, args.client, args.adopt))
    except MemoryError_ as exc:
        report = {"ok": False, "message": str(exc)}
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=1))
    else:
        for key, value in report.items():
            if value not in (None, [], ""):
                print(f"{key}: {value}")
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
