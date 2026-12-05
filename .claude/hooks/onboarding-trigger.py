#!/usr/bin/env python3
"""Inject context for a standalone greeting or a bare content-plan request.

- No completed profile → first-run onboarding instructions.
- Completed profile with open items in .user-profile/session-log.md → offer to continue them («що далі»).
- A bare «контент» / «контент-план» request → the interactive content-plan route
  (07-INSTAGRAM-CONTENT-STUDIO/CONTENT-PLAN-ARTIFACT_UA.md), first question about platforms, second about topics.

Read-only: checks only the submitted prompt and local profile files.
No network calls, telemetry, writes, or external account access.
"""
from __future__ import annotations

import json
import os
import re
import sys
import unicodedata
from pathlib import Path

GREETINGS = {
    "привіт", "привет", "вітаю", "hello", "hi", "hey",
    "доброго ранку", "добрий ранок", "добрий день", "доброго дня",
    "добрий вечір", "good morning", "good afternoon", "good evening",
}

CONTEXT = (
    "[AI LAB — FIRST-RUN ONBOARDING]\n"
    "The user sent a standalone greeting. This installation has no completed onboarding status.\n"
    "Invoke the project-local /onboarding Skill now and follow its complete welcome message exactly. "
    "Do not replace the welcome with a short generic greeting. Do not ask the user to type /onboarding.\n"
    "Begin in Ukrainian unless the user has clearly chosen another language. After the full welcome, "
    "ask only the first onboarding question, in the wording provided by the Skill.\n"
    "Read .user-profile/onboarding-status.json if it exists and resume from its saved step. "
    "Never inspect, mention, or ask about 02-INSTAGRAM-AGENT/voice.md or its author; if a stale local copy exists, ignore it. "
    "Use only .user-profile/ for this person’s profile. "
    "Do not overwrite existing profile files. Do not mark onboarding complete until the user "
    "explicitly approves the generated profile.\n"
)


RESUME_CONTEXT = (
    "[AI LAB — WHAT'S NEXT]\n"
    "The user sent a standalone greeting. The profile is complete and the session log has unfinished work:\n"
    "{items}\n"
    "Greet the user briefly in Ukrainian (one line), then offer to continue the first item and ask "
    "«З чого продовжимо?». Show other items only if asked. Do not restart onboarding. "
    "Before continuing, open the files the item mentions and check they are current. "
    "Use the project-local /status Skill for details (python3 scripts/status.py).\n"
)
CONTENT_PLAN_CONTEXT = (
    "[AI LAB — INTERACTIVE CONTENT PLAN]\n"
    "The user asked for content / a content plan without naming one specific piece. "
    "Use the project-local /instagram-content Skill and follow "
    "07-INSTAGRAM-CONTENT-STUDIO/CONTENT-PLAN-ARTIFACT_UA.md from step 0, in this order:\n"
    "1. Without asking, open every file about this person (.user-profile/, corrections-log, approved examples, "
    "topics-log, session-log, PERSONAL-PROFILES/, approved PROJECTS/) and give a short factual report (3-5 lines).\n"
    "2. In the same message ask exactly ONE question: which platforms the content is for (Instagram, Telegram, "
    "Threads). Do not answer it for the user and do not ask any other question with it.\n"
    "3. If two or more platforms: the second question is the topic approach: one topic rewritten for every "
    "platform, separate topics per platform, or mixed (the three options from the document). Do not pick a default.\n"
    "Only after that: the rest of the interview one question at a time, the topic repetition check, a short brief "
    "and its approval. The texts go into a private artifact page built from "
    "07-INSTAGRAM-CONTENT-STUDIO/content-plan-template/ in the person's own design system "
    "(checked before showing), not into the chat. Never publish or schedule anything. Answer in Ukrainian.\n"
)
CONTENT_PLAN_RE = re.compile(
    r"^(?:(?:давай|зроби|зробимо|хочу|потрібен|потрібно|треба|склади|створи|напиши|мені|будь ласка|ну)\s+)*"
    r"(?:(?:інтерактивний|новий|наступний|мій)\s+)?"
    r"(?:контент(?:\s+план)?|план\s+контенту)"
    r"(?:\s+(?:в|у)\s+артефакті)?"
    r"(?:\s+на\s+(?:тиждень|місяць|два\s+тижні|2\s+тижні|наступний\s+тиждень))?"
    r"(?:\s+(?:з\s+текстами|будь\s+ласка))?$"
)
OPEN_STATUSES = {"відкрито", "в роботі", "очікує", "очікує погодження", "open", "in_progress", "waiting"}
MAX_ITEMS = 3


def open_session_items(root: Path) -> list[str]:
    """Short descriptions of open rows in the «Відкриті справи» table (paused items are skipped)."""
    log = root / ".user-profile" / "session-log.md"
    try:
        text = log.read_text(encoding="utf-8")
    except OSError:
        return []
    items, in_table, header = [], False, []
    for line in text.splitlines():
        if line.startswith("## "):
            in_table = "відкриті справи" in line.casefold()
            header = []
            continue
        if not in_table or not line.strip().startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if not header:
            header = [c.casefold() for c in cells]
            continue
        if all(set(c) <= set("-: ") for c in cells):
            continue
        row = dict(zip(header, cells))
        if row.get("статус", "").casefold() in OPEN_STATUSES:
            step = row.get("наступний крок") or row.get("що зроблено") or ""
            if step:
                area = row.get("напрямок", "")
                items.append(f"- {area}: {step}"[:200] if area else f"- {step}"[:200])
    return items[:MAX_ITEMS]


def normalize_greeting(value: str) -> str:
    value = unicodedata.normalize("NFKC", value).casefold().strip()
    value = re.sub(r"[^\w\s]", " ", value, flags=re.UNICODE)
    return " ".join(value.split())


def resolve_project_root(payload: dict) -> Path:
    raw_root = os.environ.get("CLAUDE_PROJECT_DIR") or payload.get("cwd")
    if not isinstance(raw_root, str) or not raw_root.strip():
        return Path.cwd().resolve()
    return Path(raw_root).expanduser().resolve()


def onboarding_completed(root: Path) -> bool:
    status_file = root / ".user-profile" / "onboarding-status.json"
    if not status_file.is_file():
        return False
    try:
        data = json.loads(status_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    return isinstance(data, dict) and data.get("status") == "completed"


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except (json.JSONDecodeError, OSError):
        return 0
    if not isinstance(payload, dict):
        return 0
    prompt = payload.get("prompt")
    if not isinstance(prompt, str):
        return 0
    if CONTENT_PLAN_RE.match(normalize_greeting(prompt)):
        emit(CONTENT_PLAN_CONTEXT)
        return 0
    if normalize_greeting(prompt) not in GREETINGS:
        return 0
    try:
        root = resolve_project_root(payload)
    except (OSError, RuntimeError):
        return 0
    if onboarding_completed(root):
        items = open_session_items(root)
        if not items:
            return 0
        context = RESUME_CONTEXT.format(items="\n".join(items))
    else:
        context = CONTEXT
    emit(context)
    return 0


def emit(context: str) -> None:
    output = {
        "hookSpecificOutput": {
            "hookEventName": "UserPromptSubmit",
            "additionalContext": context,
        }
    }
    sys.stdout.write(json.dumps(output, ensure_ascii=False))


if __name__ == "__main__":
    raise SystemExit(main())
