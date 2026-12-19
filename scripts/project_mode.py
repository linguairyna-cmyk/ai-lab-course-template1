#!/usr/bin/env python3
"""AI LAB without hooks: Projects (Beta) in Claude Code and any chat where .claude/settings.json does not run.

The three hooks of .claude/settings.json, as commands Claude runs itself (Project instructions say when):

    python3 scripts/project_mode.py start  [--client <id>]   # chat start: video prep, update check, memory, session check
    python3 scripts/project_mode.py route  <<'AI_LAB_MSG'    # before each answer: which Skill and rules this message needs
    <the person's message, verbatim>
    AI_LAB_MSG
    python3 scripts/project_mode.py finish [--client <id>]   # after an answer that changed files: save memory and video job

A service project (scripts/services.py) adds --service <id> to all three: start names the service and its facts file,
and the greeting and «що далі» show only this service's open work (AI_LAB_SERVICE).

`route` runs the same logic as the UserPromptSubmit hook (.claude/hooks/onboarding-trigger.py) and prints its
[AI LAB — …] blocks as plain text, or a line that no special route applies. The message comes on stdin (a quoted
heredoc), never as an argument, so apostrophes and quotes in Ukrainian text are safe.
Nothing here publishes, sends or changes external accounts; memory goes only where scripts/memory.py allows.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / ".claude" / "hooks" / "onboarding-trigger.py"
REGISTRY = ROOT / "09-SYSTEM-MENU" / "SKILLS-REGISTRY.json"
NO_ROUTE = ("[AI LAB — МАРШРУТ] Окремого маршруту для цього повідомлення немає: "
            "дій за CLAUDE.md і таблицею маршрутизації (09-SYSTEM-MENU/SKILLS-REGISTRY.json).")


def run(args: list[str], quiet: bool = False, timeout: int = 120) -> str:
    try:
        r = subprocess.run([sys.executable, *args], cwd=ROOT, capture_output=True, text=True, timeout=timeout,
                           env={**os.environ, "CLAUDE_PROJECT_DIR": str(ROOT)})
    except (OSError, subprocess.TimeoutExpired) as exc:
        return "" if quiet else f"(не вдалося: {' '.join(args)} — {exc})"
    if quiet:
        return ""
    return (r.stdout + ("\n" + r.stderr if r.returncode and r.stderr else "")).strip()


def memory_args(client: str | None, *extra: str) -> list[str]:
    return ["scripts/memory.py", "sync", *extra, *(["--client", client] if client else [])]


def service_block(client: str | None, service: str) -> str:
    sys.path.insert(0, str(ROOT / "scripts"))
    import services as sv
    try:
        cid, cname = sv.owner(ROOT, client)
        sid = sv.check_sid(service)
    except sv.ServicesError as exc:
        return f"[AI LAB — ПОСЛУГА НЕ ЗНАЙДЕНА] {exc} Зупинись і скажи людині, нічого не пиши."
    path = sv.folder(ROOT, sid, cid)
    name = sv.service_name(path)
    rel = path.relative_to(ROOT).as_posix()
    if not name:
        return (f"[AI LAB — ПОСЛУГА НЕ ЗНАЙДЕНА] Немає {rel}/{sv.SERVICE_FILE}. Скажи людині: послугу треба додати "
                f"(«Додай послугу …» у звичайному чаті) або оновити копію («онови AI LAB»). Нічого не пиши.")
    head = f"Клієнт: {cname} · Послуга: {name}" if cid else f"Послуга: {name}"
    return (f"[AI LAB — ПОСЛУГА] {head} ({sid}). Профіль (голос бренду, дизайн-система, журнал правок) — спільний; "
            f"факти цієї послуги — лише з {rel}/{sv.SERVICE_FILE} (відкрий перед контентом), матеріали — лише в {rel}/. "
            "Факти й файли інших послуг не бери. Правки лише про цю послугу записуй у її SERVICE.md, не в голос бренду. "
            f"Кожну справу в журналі сесій позначай у колонці «Послуга»: {sid}. «Що далі» тут — лише її справи "
            f"(python3 scripts/status.py --service {sid}{' --client ' + cid if cid else ''}). "
            f"Першим рядком першої відповіді — «{head}».")


def start(client: str | None, service: str | None = None) -> int:
    run(["scripts/cloud_prep.py", "start"], quiet=True)          # background, cloud only, no-op when ready
    run(["scripts/update_check.py", "refresh"], quiet=True)      # at most once a day
    if service:
        print(service_block(client, service) + "\n")
    print("[AI LAB — ПАМ'ЯТЬ]\n" + (run(memory_args(client)) or "Без змін."))
    print("\n[AI LAB — СЕРЕДОВИЩЕ]\nАвтоматичні кроки (hooks) тут не запускаються: цей звіт отримано вручну "
          "через scripts/project_mode.py.\n" + run(["scripts/env_check.py"]))
    return 0


def route(message: str) -> int:
    spec = importlib.util.spec_from_file_location("ai_lab_onboarding_trigger", HOOK)
    if not spec or not spec.loader:
        print(NO_ROUTE)
        return 0
    hook = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(hook)
    captured: list[str] = []
    hook.emit = captured.append  # the hook's output, as plain text instead of hook JSON
    payload = json.dumps({"prompt": message, "cwd": str(ROOT)}, ensure_ascii=False)
    stdin = sys.stdin
    try:
        import io
        sys.stdin = io.StringIO(payload)
        hook.main()
    finally:
        sys.stdin = stdin
    extra = registry_block(message)
    blocks = captured + ([extra] if extra else [])
    print("\n\n".join(blocks) if blocks else NO_ROUTE)
    return 0


def _trigger_patterns(trigger: str) -> list[re.Pattern]:
    """Short phrases of a registry trigger as word-start patterns; descriptions (>4 words) are skipped."""
    text = re.sub(r"\([^)]*\)", " ", trigger).replace("«", " ").replace("»", " ")
    out = []
    for part in text.split("/"):
        part = " ".join(part.casefold().split())
        if not part or len(part.split()) > 4:
            continue
        end = r"(?!\w)" if len(part) <= 5 else ""  # «пост», «тред», «сайт»: whole word only
        out.append(re.compile(r"(?<!\w)" + re.escape(part) + end))
    return out


def registry_skills(message: str) -> list[str]:
    """Active Skills of 09-SYSTEM-MENU/SKILLS-REGISTRY.json whose triggers occur in the message."""
    try:
        skills = json.loads(REGISTRY.read_text(encoding="utf-8"))["skills"]
    except (OSError, ValueError, KeyError):
        return []
    text = " ".join(message.casefold().split())
    found = []
    for skill in skills:
        if skill.get("status") != "active" or not (ROOT / ".claude" / "skills" / skill["name"] / "SKILL.md").is_file():
            continue
        if any(p.search(text) for trig in skill.get("triggers", []) for p in _trigger_patterns(trig)):
            found.append(skill["name"])
    return found


def registry_block(message: str) -> str:
    names = registry_skills(message)
    if not names:
        return ""
    files = "; ".join(f"{n} (.claude/skills/{n}/SKILL.md)" for n in names)
    return ("[AI LAB — SKILLS ЗА РЕЄСТРОМ]\nЗа словами повідомлення підходять: " + files + ". "
            "Якщо Skill не запускається командою, відкрий його SKILL.md і дій за ним. Це підказка за словами: "
            "остаточний маршрут — за CLAUDE.md (координатор /instagram-content для контенту), зайве відкинь.")


def finish(client: str | None) -> int:
    run(["VIDEO-EDITING-TOOLKIT/scripts/job_memory.py", "autosave"], quiet=True)
    print(run(memory_args(client, "--if-changed")) or "Пам'ять: змін немає.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="AI LAB без hooks (Projects у Claude Code)")
    parser.add_argument("command", choices=["start", "route", "finish"])
    parser.add_argument("--client", help="режим кількох клієнтів: латинське ім'я клієнта")
    parser.add_argument("--service", help="проєкт послуги: латинська назва послуги (scripts/services.py)")
    args = parser.parse_args()
    client = args.client or os.environ.get("AI_LAB_CLIENT")
    service = (args.service or os.environ.get("AI_LAB_SERVICE") or "").strip().lower() or None
    if service:
        os.environ["AI_LAB_SERVICE"] = service  # the greeting and «що далі» show only this service's work
    if client:
        os.environ["AI_LAB_CLIENT"] = client
    if args.command == "start":
        return start(client, service)
    if args.command == "finish":
        return finish(client)
    message = sys.stdin.read().strip()
    if not message:
        print("Передай повідомлення людини через stdin (heredoc <<'AI_LAB_MSG').")
        return 2
    return route(message)


if __name__ == "__main__":
    raise SystemExit(main())
