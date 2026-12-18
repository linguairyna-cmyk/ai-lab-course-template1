#!/usr/bin/env python3
"""AI LAB session check: what works in THIS session and what does not, in plain Ukrainian.

    python3 scripts/env_check.py           # short report for the person
    python3 scripts/env_check.py --json    # the same as JSON
    python3 scripts/env_check.py --hook    # hook mode: context for Claude + a marker file
                                          # (SessionStart runs it via memory.py --with-env-check, after the sync)

Read-only and offline: it looks at local files, environment variables and installed programs.
It makes no network calls (GitHub visibility is read from memory.py's cache), sends nothing
anywhere and never changes the profile. In hook mode it also writes a small marker into the
git directory, so a later manual run can tell whether the project hooks started in this chat.

What a script cannot see: whether Claude in Chrome is connected (Claude checks its own tool
list) and whether the person is on a phone. The report says so instead of guessing.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(os.environ.get("CLAUDE_PROJECT_DIR") or Path(__file__).resolve().parents[1])
MARKER = "ai-lab-session-check.json"
MEMORY_ERROR = "ai-lab-memory-last-error.txt"     # written by scripts/memory.py
MEMORY_VISIBILITY = "ai-lab-memory-visibility.json"
CONTEXT_TAG = "[AI LAB — СЕРЕДОВИЩЕ]"
REQUIRED_HOOKS = {
    "SessionStart": "scripts/memory.py",
    "UserPromptSubmit": ".claude/hooks/onboarding-trigger.py",
    "Stop": "scripts/memory.py",
}
ICON = {"ok": "✅", "warn": "⚠️", "fail": "❌", "unknown": "❔", "info": "ℹ️"}


def item(key: str, title: str, status: str, detail: str, fix: str = "") -> dict:
    return {"key": key, "title": title, "status": status, "detail": detail, "fix": fix}


def is_cloud() -> bool:
    return os.environ.get("CLAUDE_CODE_REMOTE", "").lower() == "true"


def git_dir(root: Path) -> Path | None:
    try:
        out = subprocess.run(["git", "rev-parse", "--absolute-git-dir"], cwd=root, capture_output=True,
                             text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    return Path(out.stdout.strip()) if out.returncode == 0 and out.stdout.strip() else None


def read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


# ── individual checks ─────────────────────────────────────────────────────────

def check_session() -> dict:
    if is_cloud():
        return item("session", "Де працює чат", "info",
                    "Хмарна сесія Claude Code: файли й програми — у тимчасовому контейнері, не на твоєму комп'ютері.")
    if os.environ.get("CLAUDECODE"):
        return item("session", "Де працює чат", "info", "Claude Code на твоєму комп'ютері.")
    return item("session", "Де працює чат", "unknown", "Не вдалося визначити тип сесії.")


def check_hooks(root: Path, hook_mode: bool, gdir: Path | None) -> dict:
    settings = read_json(root / ".claude" / "settings.json")
    hooks = settings.get("hooks", {}) if isinstance(settings.get("hooks"), dict) else {}
    missing = []
    for event, script in REQUIRED_HOOKS.items():
        commands = [h.get("command", "") for group in hooks.get(event, []) for h in group.get("hooks", [])]
        if not any(script in c for c in commands):
            missing.append(event)
    title = "Автоматичні кроки (hooks): привітання, пам'ять"
    if missing:
        return item("hooks", title, "fail", f"У .claude/settings.json бракує: {', '.join(missing)}.",
                    "Онови AI LAB («онови AI LAB») або віднови .claude/settings.json із шаблону.")
    if hook_mode:
        return item("hooks", title, "ok", "Запустилися на початку цього чату.")
    session = os.environ.get("CLAUDE_CODE_SESSION_ID") or os.environ.get("CLAUDE_CODE_REMOTE_SESSION_ID")
    marker = read_json(gdir / MARKER) if gdir else {}
    if session and marker.get("session") == session:
        return item("hooks", title, "ok", "Запустилися на початку цього чату.")
    fix = ("У хмарній сесії це залежить від типу сесії. Пам'ять можна ввімкнути вручну: попроси "
           "«Увімкни мою пам'ять AI LAB» (див. 00-START-HERE/MEMORY-BETWEEN-CHATS_UA.md)."
           if is_cloud() else
           "Відкрий у Claude Code меню /hooks, переглянь кроки AI LAB і дозволь їх для цієї довіреної папки. "
           "До того пам'ять вмикається фразою «Увімкни мою пам'ять AI LAB».")
    if session:
        return item("hooks", title, "fail", "На початку цього чату не запустилися: привітання й пам'ять самі не спрацюють.", fix)
    return item("hooks", title, "unknown", "Не вдалося перевірити, чи запустилися в цьому чаті.", fix)


def check_memory(root: Path, gdir: Path | None) -> dict:
    title = "Пам'ять між чатами"
    if os.environ.get("AI_LAB_MEMORY", "").lower() == "off":
        return item("memory", title, "warn", "Вимкнена (AI_LAB_MEMORY=off): новий чат не пам'ятатиме профіль.",
                    "Прибери змінну AI_LAB_MEMORY=off, щоб увімкнути.")
    if gdir is None:
        return item("memory", title, "fail", "Папка AI LAB не є git-репозиторієм, тому зберігати профіль нікуди.",
                    "Працюй у власній копії AI LAB на GitHub (00-START-HERE/UPLOAD-TO-YOUR-GITHUB_UA.md).")
    try:
        remote = subprocess.run(["git", "remote", "get-url", "origin"], cwd=root, capture_output=True,
                                text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        remote = ""
    if "github.com" not in remote and "/git/" not in remote:
        return item("memory", title, "fail", "Немає зв'язку з репозиторієм на GitHub.",
                    "Працюй у власній копії AI LAB на GitHub (00-START-HERE/UPLOAD-TO-YOUR-GITHUB_UA.md).")
    error_file = gdir / MEMORY_ERROR
    if error_file.is_file():
        message = error_file.read_text(encoding="utf-8", errors="replace").strip()[:300]
        return item("memory", title, "fail", f"Остання спроба збереження не вдалася: {message}",
                    "Деталі й що робити — 00-START-HERE/MEMORY-BETWEEN-CHATS_UA.md.")
    visibility = read_json(gdir / MEMORY_VISIBILITY).get("visibility")
    if visibility == "public":
        return item("memory", title, "fail", "Репозиторій публічний: пам'ять туди не зберігається (захист особистих даних).",
                    "Зроби репозиторій приватним у налаштуваннях GitHub.")
    state = read_json(root / ".user-profile" / ".memory-state.json")
    synced = state.get("synced")
    if visibility == "private" and synced:
        return item("memory", title, "ok", f"Працює; остання синхронізація: {synced}.")
    if visibility == "private":
        return item("memory", title, "ok", "Налаштована; профіль ще не синхронізувався (порожній або новий).")
    return item("memory", title, "unknown", "Ще не перевірялась у цьому чаті (немає результату першої синхронізації).",
                "Якщо новий чат тебе не пам'ятає — фраза «Увімкни мою пам'ять AI LAB».")


def check_client(root: Path) -> dict | None:
    """Multi-client mode (ai-lab-clients.json): whose profile this chat holds. None when the mode is off."""
    path = root / "ai-lab-clients.json"
    if not path.is_file():
        return None
    title = "Клієнт"
    clients = read_json(path).get("clients")
    if not isinstance(clients, dict) or not clients:
        return item("client", title, "fail", "Файл ai-lab-clients.json пошкоджений: пам'ять клієнтів не запускається.",
                    'Потрібен вигляд {"clients": {"anna": "Анна"}} (00-START-HERE/MULTIPLE-CLIENTS_UA.md).')
    owner = read_json(root / ".user-profile" / ".memory-state.json").get("client")
    if owner in clients:
        return item("client", title, "ok", f"{clients[owner] or owner} ({owner}): у цьому чаті профіль саме цього клієнта.")
    names = ", ".join(f"{cid} ({name})" for cid, name in clients.items())
    return item("client", title, "warn", "Режим кількох клієнтів: клієнта в цьому чаті ще не названо, профіль не відновлено.",
                f"Запусти python3 scripts/memory.py sync --client <ім'я> з Project instructions цього клієнта. Клієнти: {names}.")


def check_profile(root: Path) -> dict:
    status = read_json(root / ".user-profile" / "onboarding-status.json")
    title = "Особистий профіль"
    if status.get("status") == "completed" or status.get("profile_approved"):
        return item("profile", title, "ok", "Затверджений: тексти пишуться твоїм голосом.")
    if status:
        return item("profile", title, "warn", "Знайомство ще не завершене: голос бренду й аудиторія ще не затверджені.",
                    "Напиши «привіт», щоб продовжити знайомство.")
    return item("profile", title, "warn", "Ще не створений.", "Напиши «привіт», щоб почати знайомство.")


def site_packages_have(venv: Path, module: str) -> bool:
    return bool(glob.glob(str(venv / "lib" / "python*" / "site-packages" / module)))


def module_available(module: str) -> bool:
    import importlib.util
    try:
        return importlib.util.find_spec(module) is not None
    except (ImportError, ValueError):
        return False


def check_video(root: Path) -> dict:
    title = "Монтаж відео (REEL AI STUDIO)"
    if not is_cloud():
        return item("video", title, "warn", "Відео обробляється лише в хмарній сесії Claude Code, не на твоєму комп'ютері.",
                    "Для монтажу відкрий хмарну сесію (claude.ai/code) з цим репозиторієм.")
    venv = root / "VIDEO-EDITING-TOOLKIT" / ".venv"
    ffmpeg = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
    whisper = site_packages_have(venv, "faster_whisper") or module_available("faster_whisper")
    prep = cloud_prep_status(root)
    if prep == "running":
        return item("video", title, "info", "Програми для монтажу встановлюються у фоні (~2–5 хв); тобі нічого не треба робити.",
                    "Перед монтажем: python3 scripts/cloud_prep.py wait")
    if ffmpeg and whisper:
        return item("video", title, "ok", "FFmpeg і розпізнавання мовлення встановлені.")
    if prep == "failed":
        return item("video", title, "warn", "Фонова підготовка до монтажу не завершилась. Я повторю її перед першим монтажем.",
                    "bash VIDEO-EDITING-TOOLKIT/scripts/setup_cloud_environment.sh")
    missing = [name for name, ok in (("FFmpeg", ffmpeg), ("розпізнавання мовлення", whisper)) if not ok]
    return item("video", title, "warn", f"Ще не встановлено: {', '.join(missing)}. Я встановлю це перед першим монтажем (~2–5 хв).",
                "bash VIDEO-EDITING-TOOLKIT/scripts/setup_cloud_environment.sh")


def video_ready(root: Path) -> bool:
    venv = root / "VIDEO-EDITING-TOOLKIT" / ".venv"
    ffmpeg = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
    return ffmpeg and (site_packages_have(venv, "faster_whisper") or module_available("faster_whisper"))


def cloud_prep_status(root: Path) -> str:
    """Background setup started by scripts/cloud_prep.py at session start: running | done | failed | ''."""
    gdir = git_dir(root)
    state = read_json(gdir / "ai-lab-cloud-prep.json") if gdir else {}
    if "exit" in state:
        return "done" if state["exit"] == 0 else "failed"
    if state.get("pid"):
        try:
            os.kill(int(state["pid"]), 0)
            return "running"
        except (OSError, ValueError):
            return "failed"
    return ""


def check_cloud_environment(root: Path) -> dict | None:
    """Optional: a separate "AI LAB" environment prepares the toolkit before the chat starts (00-START-HERE/CLOUD-ENVIRONMENT_UA.md).
    Shown only in a cloud chat that started without that preparation, and only until it was offered once."""
    if not is_cloud() or (video_ready(root) and not cloud_prep_status(root)):
        return None
    if read_json(root / ".user-profile" / "cloud-environment.json"):
        return None  # already offered (accepted or declined): never nag
    return item("cloud_env", "Окреме середовище «AI LAB» (необов'язково)", "info",
                "Можна зробити так, щоб нові чати стартували вже з програмами для монтажу, без фонової підготовки.",
                "00-START-HERE/CLOUD-ENVIRONMENT_UA.md")


def check_effects(root: Path) -> dict:
    title = "Ефекти у відео (маска людини, перевірка обличчя)"
    cache = Path(os.environ.get("AI_LAB_MODEL_DIR") or Path.home() / ".cache" / "ai-lab-video" / "models").expanduser()
    matte = bool(glob.glob(str(cache / "modnet-*.onnx")))
    face = bool(glob.glob(str(cache / "yunet-*.onnx")))
    if matte and face:
        return item("effects", title, "ok", "Моделі для ефектів і перевірки обличчя завантажені.")
    if cloud_prep_status(root) == "running":
        return item("effects", title, "info", "Завантажуються у фоні разом із програмами для монтажу.")
    missing = [n for n, ok in (("маска людини", matte), ("перевірка обличчя", face)) if not ok]
    return item("effects", title, "warn" if is_cloud() else "info",
                f"Ще не завантажено: {', '.join(missing)}. Завантажується разом із підготовкою до монтажу.",
                "bash VIDEO-EDITING-TOOLKIT/scripts/setup_cloud_environment.sh")


def check_previews() -> dict:
    title = "Прев'ю сітки, каруселей і прототипів"
    node = shutil.which("node")
    if not node:
        return item("previews", title, "fail", "Немає Node.js: автоматичні прев'ю й перевірки макетів не запустяться.",
                    "Встанови Node.js 18+ або працюй у хмарній сесії Claude Code.")
    try:
        found = subprocess.run([node, "-e", "require.resolve('playwright')"], capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.SubprocessError):
        found = False
    if found:
        return item("previews", title, "ok", "Node.js і браузер для прев'ю доступні.")
    return item("previews", title, "warn",
                "Node.js є, але браузер для картинок-прев'ю (Playwright) не знайдено: текстові перевірки працюють, PNG-прев'ю — ні.",
                "У хмарній сесії Claude Code браузер уже встановлений; локально: npm i -g playwright && npx playwright install chromium")


def check_chrome() -> dict:
    if is_cloud():
        return item("chrome", "Дослідження Instagram за посиланням (Claude in Chrome)", "warn",
                    "У хмарній сесії розширення Claude in Chrome зазвичай недоступне; на телефоні воно не працює ніколи.",
                    "Відкрий Claude Code на комп'ютері з Chrome (00-START-HERE/CLAUDE-IN-CHROME-SETUP_UA.md) або надішли "
                    "текст і скриншоти профілю конкурента в чат.")
    return item("chrome", "Дослідження Instagram за посиланням (Claude in Chrome)", "unknown",
                "Скрипт цього не бачить: Claude перевірить, чи підключене розширення, коли знадобиться. "
                "Якщо браузер не підключений, напиши в чаті /chrome і повтори запит.",
                "Напиши /chrome у чаті Claude Code; налаштування — 00-START-HERE/CLAUDE-IN-CHROME-SETUP_UA.md")


def check_update(root: Path, hook_mode: bool) -> dict | None:
    """A newer template version, found by scripts/update_check.py (cached result; no network here).
    In the session-start hook the same update is announced once (and again after a week)."""
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import update_check
        state = update_check.pending(root, mark_announced=hook_mode)
    except Exception:
        return None
    if not state:
        return None
    count, new, upd = state.get("count", 0), state.get("add", 0), state.get("update", 0)
    return item("update", "Нова версія AI LAB", "info",
                f"У шаблоні є оновлення: {count} файл(ів) (нових {new}, змінених {upd}). Нічого не змінено.",
                "Скажи «онови AI LAB»: Claude покаже план і застосує його лише після твого «так».")


def run_checks(root: Path, hook_mode: bool = False) -> list[dict]:
    gdir = git_dir(root)
    items = [check_session(), check_hooks(root, hook_mode, gdir), check_memory(root, gdir), check_client(root), check_profile(root),
             check_video(root), check_cloud_environment(root), check_effects(root), check_previews(), check_chrome(),
             check_update(root, hook_mode)]
    return [i for i in items if i]


# ── output ────────────────────────────────────────────────────────────────────

def human_report(items: list[dict]) -> str:
    lines = ["Що працює в цій сесії AI LAB", ""]
    for it in items:
        lines.append(f"{ICON[it['status']]} {it['title']}: {it['detail']}")
        if it["fix"] and it["status"] in {"warn", "fail", "unknown"}:
            lines.append(f"   → {it['fix']}")
    lines += ["", "Перевірка лише читає локальні файли; нічого не надсилає й не змінює."]
    return "\n".join(lines)


def hook_context(items: list[dict]) -> str:
    rows = "\n".join(f"- {ICON[it['status']]} {it['title']}: {it['detail']}" + (f" Що зробити: {it['fix']}" if it["fix"]
                     and it["status"] in {"warn", "fail"} else "") for it in items)
    return (
        f"{CONTEXT_TAG} Перевірка сесії (scripts/env_check.py; лише локальні файли):\n{rows}\n"
        "Як користуватися: не показуй цей звіт без запиту. Якщо є пункт ❌, у першій відповіді цього чату додай "
        "наприкінці один короткий рядок українською, що саме не працює й що зробити. Пункт ⚠️ згадуй лише тоді, "
        "коли запит людини від нього залежить, і до початку роботи. На «що працює в цій сесії» / «перевір середовище» "
        "запусти python3 scripts/env_check.py і покажи результат. Claude in Chrome визначай за своїм списком "
        "інструментів (mcp__claude-in-chrome__*), а не за цим звітом; якщо їх немає в чаті на комп'ютері, "
        "підкажи людині одну дію: написати /chrome і повторити запит. Не обіцяй того, що тут позначено як недоступне.\n"
        "Пункт «Окреме середовище «AI LAB»» не згадуй на старті: запропонуй його один раз, коли людина вперше "
        "береться за монтаж у такому чаті, за 00-START-HERE/CLOUD-ENVIRONMENT_UA.md (розділ «Для Claude»).\n"
        "Пункт «Нова версія AI LAB» (якщо є): у першій відповіді цього чату додай наприкінці один короткий рядок "
        "українською: є нова версія AI LAB (скільки файлів) і можна сказати «онови AI LAB». Нічого не оновлюй без "
        "«так» людини й не повторюй цей рядок у наступних відповідях."
    )


def write_marker(gdir: Path | None) -> None:
    if gdir is None:
        return
    session = os.environ.get("CLAUDE_CODE_SESSION_ID") or os.environ.get("CLAUDE_CODE_REMOTE_SESSION_ID") or ""
    try:
        (gdir / MARKER).write_text(json.dumps({"session": session, "checked": time.time()}), encoding="utf-8")
    except OSError:
        pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AI LAB: what works in this session")
    parser.add_argument("--root", default=str(ROOT))
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--hook", action="store_true", help="SessionStart hook mode (never fails)")
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    if args.hook:
        try:
            if not sys.stdin.isatty():
                sys.stdin.read()
        except OSError:
            pass
        try:
            items = run_checks(root, hook_mode=True)
            write_marker(git_dir(root))
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart",
                                                     "additionalContext": hook_context(items)}}, ensure_ascii=False))
        except Exception as exc:  # a hook must never break the chat
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart",
                                                     "additionalContext": f"{CONTEXT_TAG} Перевірка не вдалася: {exc}"}},
                             ensure_ascii=False))
        return 0
    items = run_checks(root)
    print(json.dumps(items, ensure_ascii=False, indent=2) if args.json else human_report(items))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
