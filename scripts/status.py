#!/usr/bin/env python3
"""AI LAB «що далі»: short status of unfinished work and the next sensible steps.

Read-only. Looks only at local files of this repository (including the private
.user-profile/ folder, which never leaves this machine). No network, no writes.

    python3 scripts/status.py            # Markdown for the chat
    python3 scripts/status.py --json     # machine-readable
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OPEN_STATUSES = {"відкрито", "в роботі", "очікує", "очікує погодження", "на паузі", "open", "in_progress", "waiting"}
AUDIT_STALE_DAYS = 30
MAX_SUGGESTIONS = 5

# Priority: lower number = shown first.
P_PROFILE, P_WAITING, P_OPEN, P_FIX, P_RULES, P_AUDIT = 10, 20, 30, 40, 50, 60


def plural(n: int, one: str, few: str, many: str) -> str:
    """Ukrainian plural: 1 рішення / 2 рішення / 5 рішень."""
    if n % 10 == 1 and n % 100 != 11:
        word = one
    elif 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        word = few
    else:
        word = many
    return f"{n} {word}"


def read_json(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def rel(root: Path, path: Path) -> str:
    try:
        return str(path.relative_to(root))
    except ValueError:
        return str(path)


def md_cells(line: str) -> list[str]:
    body = line.strip().strip("|")
    return [c.strip() for c in re.split(r"(?<!\\)\|", body)]


def parse_session_log(text: str) -> list[dict]:
    """Rows of the «Відкриті справи» table whose status is still open."""
    items, in_table, header = [], False, []
    for line in text.splitlines():
        if line.startswith("## "):
            in_table = "відкриті справи" in line.casefold()
            header = []
            continue
        if not in_table or not line.strip().startswith("|"):
            continue
        cells = md_cells(line)
        if not header:
            header = [c.casefold() for c in cells]
            continue
        if all(set(c) <= set("-: ") for c in cells):
            continue
        row = dict(zip(header, cells))
        status = row.get("статус", "").casefold()
        if status in OPEN_STATUSES and any(row.get(k) for k in ("наступний крок", "що зроблено")):
            items.append({
                "date": row.get("дата", ""),
                "area": row.get("напрямок", ""),
                "done": row.get("що зроблено", ""),
                "next": row.get("наступний крок", ""),
                "files": row.get("файли", ""),
                "status": row.get("статус", ""),
                "service": row.get("послуга", "").strip().strip("`").casefold(),
            })
    return items


def parse_date(value: str) -> date | None:
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", value)
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def collect(root: Path, today: date | None = None, service: str | None = None, client: str | None = None) -> dict:
    """service: show only the open work of this service (its session-log rows and its PROJECTS folder)."""
    today = today or date.today()
    service = (service or "").strip().casefold() or None
    client = (client or "").strip().casefold() or None
    profile_dir = root / ".user-profile"
    suggestions: list[dict] = []
    facts: dict = {}

    def suggest(priority: int, area: str, text: str, source: str) -> None:
        suggestions.append({"priority": priority, "area": area, "text": text, "source": source})

    # 1. Personal profile.
    status = read_json(profile_dir / "onboarding-status.json")
    onboarding = (status or {}).get("status", "not_started")
    facts["onboarding"] = onboarding
    facts["profile_files"] = sorted(p.name for p in profile_dir.glob("*.md")) if profile_dir.is_dir() else []
    if onboarding != "completed":
        step = (status or {}).get("current_step")
        text = "Завершити персональне налаштування" + (f" (зупинились на кроці «{step}»)" if step else "")
        suggest(P_PROFILE, "Профіль", text, ".user-profile/onboarding-status.json")

    # 2. Session log — what the person left unfinished.
    log_path = profile_dir / "session-log.md"
    open_items = parse_session_log(log_path.read_text(encoding="utf-8")) if log_path.is_file() else []
    facts["session_log"] = log_path.is_file()
    facts["service"] = service
    if service:
        open_items = [item for item in open_items if item["service"] == service]
    for item in open_items:
        waiting = "очікує" in item["status"].casefold() or "waiting" in item["status"].casefold()
        text = item["next"] or item["done"]
        if item["date"]:
            text += f" (від {item['date']})"
        suggest(P_WAITING if waiting else P_OPEN, item["area"] or "Робота", text, ".user-profile/session-log.md")

    # 3. Video job in the cloud workspace.
    job = root / "VIDEO-EDITING-TOOLKIT" / "job"
    dist = root / "VIDEO-EDITING-TOOLKIT" / "dist"
    if job.is_dir():
        approval = read_json(job / "subtitle-approval.json")
        final = dist / "final.mp4"
        if (job / "transcript.json").is_file() and not approval:
            suggest(P_WAITING, "Відео", "Субтитри чекають твого погодження — після цього План графіки й рендер", rel(root, job))
        elif approval and not final.is_file():
            suggest(P_OPEN, "Відео", "Субтитри погоджено — наступний крок: План графіки, перевірка й рендер", rel(root, job))
        elif final.is_file():
            suggest(P_OPEN, "Відео", "Ролик змонтовано — переглянь його й скажи, чи потрібні правки", rel(root, final))

    # 4. Projects: decisions waiting for approval.
    # Skills create PROJECTS/<slug>/{app,website}/01-discovery/; older projects used PROJECTS/<slug>/01-discovery/.
    projects = root / "PROJECTS"
    scope = projects / client if client else projects
    if service:
        scope = scope / service
        logs = sorted({*scope.glob("01-discovery/PROJECT_DECISION_LOG.md"),
                       *scope.glob("*/01-discovery/PROJECT_DECISION_LOG.md")})
    else:
        logs = sorted({*scope.glob("*/01-discovery/PROJECT_DECISION_LOG.md"),
                       *scope.glob("*/*/01-discovery/PROJECT_DECISION_LOG.md")})
    kinds = {"app": "застосунок", "website": "сайт"}
    for log in logs:
        text = log.read_text(encoding="utf-8")
        proposed = len(re.findall(r"^- Status:\s*PROPOSED\b", text, flags=re.MULTILINE))
        if proposed:
            folder = log.parents[1]
            if folder.parent in (projects, scope.parent if service else scope):
                name = folder.name
            else:
                name = f"{folder.parent.name} ({kinds.get(folder.name, folder.name)})"
            suggest(P_WAITING, "Проєкт", f"«{name}»: {plural(proposed, 'рішення чекає', 'рішення чекають', 'рішень чекають')} погодження", rel(root, log))

    # 5. Carousels whose last check still has FAIL.
    for report_path in sorted(scope.glob("**/report.json")):
        report = read_json(report_path)
        if report and report.get("status") == "FAIL" and "counts" in report:
            title = report.get("title") or report_path.parent.parent.name
            suggest(P_FIX, "Карусель", f"«{title}»: перевірка знайшла {plural(int(report['counts'].get('FAIL', 0)), 'помилку', 'помилки', 'помилок')} — виправити перед показом", rel(root, report_path))

    # 6. Rules proposed from repeated corrections / voice patterns.
    corrections = profile_dir / "corrections-log.md"
    if corrections.is_file():
        n = len(re.findall(r"\|\s*PROPOSED_RULE\s*\|", corrections.read_text(encoding="utf-8")))
        if n:
            suggest(P_RULES, "Правила", f"{plural(n, 'запропоноване правило', 'запропоновані правила', 'запропонованих правил')} із твоїх правок — потрібне твоє рішення", ".user-profile/corrections-log.md")
    passport = profile_dir / "carousel-passport.md"
    if passport.is_file():
        n = len(re.findall(r"\|\s*PROPOSED_PREF\s*\|", passport.read_text(encoding="utf-8")))
        if n:
            suggest(P_RULES, "Каруселі", f"{plural(n, 'нове вподобання', 'нові вподобання', 'нових вподобань')} у паспорті каруселі — потрібне твоє рішення", ".user-profile/carousel-passport.md")
    evidence = profile_dir / "voice-evidence.md"
    if evidence.is_file():
        n = len(re.findall(r"\|\s*PROPOSED_PATTERN\s*\|", evidence.read_text(encoding="utf-8")))
        if n:
            suggest(P_RULES, "Голос бренду", f"{plural(n, 'нове спостереження', 'нові спостереження', 'нових спостережень')} про твій стиль — потрібне підтвердження", ".user-profile/voice-evidence.md")

    voice = profile_dir / "voice.md"
    if voice.is_file():
        text = voice.read_text(encoding="utf-8")
        n = len(re.findall(r"\|\s*PROPOSED_RULE\s*\|", text))
        if n:
            suggest(P_RULES, "Голос бренду", f"{plural(n, 'запропоноване правило', 'запропоновані правила', 'запропонованих правил')} у паспорті голосу — потрібне твоє рішення", ".user-profile/voice.md")
        n = len(re.findall(r"\|\s*PROPOSED_PATTERN\s*\|", text))
        if n:
            suggest(P_RULES, "Голос бренду", f"{plural(n, 'нове спостереження', 'нові спостереження', 'нових спостережень')} у паспорті голосу — потрібне підтвердження", ".user-profile/voice.md")

    # 7. Learning from publication results.
    results_dir = profile_dir / "content-results"
    audits = sorted(d for d in (parse_date(p.name) for p in results_dir.glob("*.md")) if d) if results_dir.is_dir() else []
    facts["last_results_audit"] = audits[-1].isoformat() if audits else None
    if onboarding == "completed":
        if not audits:
            suggest(P_AUDIT, "Результати", "Розібрати статистику останніх публікацій, щоб наступний контент спирався на твої цифри", ".user-profile/content-results/")
        elif (today - audits[-1]).days > AUDIT_STALE_DAYS:
            suggest(P_AUDIT, "Результати", f"Останній розбір статистики був {audits[-1].isoformat()} — час оновити", rel(root, results_dir))

    suggestions.sort(key=lambda s: s["priority"])
    return {"today": today.isoformat(), "facts": facts, "open_items": open_items, "suggestions": suggestions}


def markdown(data: dict) -> str:
    service = data["facts"].get("service")
    lines = [f"# Що далі — послуга {service}" if service else "# Що далі", ""]
    suggestions = data["suggestions"]
    if not suggestions:
        lines += ["Незавершених справ" + (" цієї послуги" if service else "")
                  + " не знайдено. Опиши, що хочеш зробити, або напиши «меню»."]
        return "\n".join(lines) + "\n"
    for i, s in enumerate(suggestions[:MAX_SUGGESTIONS], start=1):
        lines.append(f"{i}. **{s['area']}** — {s['text']}  \n   _джерело: {s['source']}_")
    hidden = len(suggestions) - MAX_SUGGESTIONS
    if hidden > 0:
        lines += ["", f"Ще {hidden} — покажу, якщо попросиш."]
    lines += ["", "З чого продовжимо?"]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AI LAB: що далі")
    parser.add_argument("--root", default=str(ROOT))
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--today", help="YYYY-MM-DD (for tests)")
    parser.add_argument("--service", default=os.environ.get("AI_LAB_SERVICE"),
                        help="лише справи цієї послуги (проєкт послуги, scripts/services.py)")
    parser.add_argument("--client", default=os.environ.get("AI_LAB_CLIENT"),
                        help="режим кількох клієнтів: лише файли цього клієнта")
    args = parser.parse_args(argv)
    today = datetime.strptime(args.today, "%Y-%m-%d").date() if args.today else None
    data = collect(Path(args.root).resolve(), today, args.service, args.client)
    sys.stdout.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n" if args.json else markdown(data))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
