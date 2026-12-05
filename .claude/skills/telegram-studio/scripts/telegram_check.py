#!/usr/bin/env python3
"""Технічна перевірка допису для Telegram-каналу перед показом людині.

    python3 .claude/skills/telegram-studio/scripts/telegram_check.py <файл.txt> [--media] [--json]

--media — текст іде підписом під фото, відео чи альбомом (ліміт 1024 знаки замість 4096).
Перевіряє лише техніку: довжину, перший рядок, незакриту розмітку, забуті місця для прикладів,
Markdown, якого Telegram не показує, кількість хештегів і посилань, задовгі абзаци.
Зміст, голос і доречність оцінює людина. Нічого не публікує й нікуди не надсилає.

Код виходу: 0 — немає FAIL; 1 — є FAIL; 2 — помилка вхідних даних.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

TEXT_LIMIT = 4096
CAPTION_LIMIT = 1024
FIRST_LINE_WARN = 90
PARAGRAPH_WARN = 600
HASHTAG_WARN = 3
URL_WARN = 3

# Розмітка, яку Telegram розуміє під час набору: **жирний**, __курсив__, ~~закреслення~~, ||спойлер||, `код`.
PAIRED_MARKERS = ["**", "__", "~~", "||"]
GREETING_RE = re.compile(r"^\W*(привіт|вітаю|доброго\s+(ранку|дня|вечора)|друзі|дорогі|hello|hi|hey)\b", re.I)
PLACEHOLDER_RE = re.compile(r"\[(ваш|ваша|ваше|ваші|вставте|приклад|тут)[^\]]*\]", re.I)
URL_RE = re.compile(r"https?://\S+")
HASHTAG_RE = re.compile(r"(?<![\w&])#[\w]+", re.U)
HEADING_RE = re.compile(r"^#{1,6}\s+\S", re.M)
TABLE_RE = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?\s*$", re.M)
MD_LINK_RE = re.compile(r"\[([^\]]+)\]\((https?://[^)]+)\)")


def utf16_len(text: str) -> int:
    """Telegram рахує довжину в одиницях UTF-16: емодзі часто займають 2."""
    return len(text.encode("utf-16-le")) // 2


def visible_text(text: str) -> str:
    """Текст без службових позначок розмітки — так його побачить читач."""
    out = MD_LINK_RE.sub(r"\1", text)
    for m in PAIRED_MARKERS:
        out = out.replace(m, "")
    return out.replace("`", "")


def check(text: str, media: bool = False) -> list[dict]:
    issues: list[dict] = []

    def add(level: str, code: str, message: str) -> None:
        issues.append({"level": level, "code": code, "message": message})

    if not text.strip():
        add("FAIL", "empty", "Текст порожній.")
        return issues

    limit = CAPTION_LIMIT if media else TEXT_LIMIT
    length = utf16_len(visible_text(text).strip())
    if length > limit:
        where = "підпису під медіа" if media else "допису"
        tip = " Скороти або перенеси частину в окремий допис без медіа." if media else " Розбий на два дописи."
        add("FAIL", "too_long", f"Довжина {where} {length} знаків, ліміт Telegram {limit}.{tip}")

    first = next(line.strip() for line in text.splitlines() if line.strip())
    first_visible = visible_text(first)
    if utf16_len(first_visible) > FIRST_LINE_WARN:
        add("WARN", "first_line_long", f"Перший рядок {utf16_len(first_visible)} знаків: у списку чатів видно лише початок. Краще до {FIRST_LINE_WARN}.")
    if GREETING_RE.search(first_visible):
        add("WARN", "first_line_greeting", "Перший рядок починається з привітання — у списку чатів читач не побачить, про що допис.")

    for marker in PAIRED_MARKERS:
        if text.count(marker) % 2:
            add("FAIL", "unclosed_markup", f"Незакрита розмітка «{marker}»: частина тексту відобразиться не так, як задумано.")
    if (text.count("`") - text.count("```") * 3) % 2:
        add("FAIL", "unclosed_markup", "Незакрита розмітка «`» (моноширинний текст).")

    for m in PLACEHOLDER_RE.finditer(text):
        add("FAIL", "placeholder", f"Забуте місце для прикладу: «{m.group(0)}». Попроси в людини реальну деталь або прибери.")

    if HEADING_RE.search(text):
        add("WARN", "markdown_heading", "Рядок починається з «# »: Telegram не показує заголовки Markdown, читач побачить решітку.")
    if TABLE_RE.search(text):
        add("FAIL", "markdown_table", "У тексті Markdown-таблиця: у Telegram вона перетвориться на рядки з «|». Заміни списком.")

    tags = HASHTAG_RE.findall(text)
    if len(tags) > HASHTAG_WARN:
        add("WARN", "hashtags", f"Хештегів {len(tags)}: у каналі вони потрібні лише для навігації по рубриках, вистачить 1–{HASHTAG_WARN}.")
    urls = URL_RE.findall(MD_LINK_RE.sub(r"\1", text))
    if len(urls) > URL_WARN:
        add("WARN", "links", f"Відкритих посилань {len(urls)}: зроби їх словами-посиланнями або залиш одне головне.")

    for i, para in enumerate(re.split(r"\n\s*\n", text.strip()), 1):
        if utf16_len(visible_text(para)) > PARAGRAPH_WARN:
            add("WARN", "long_paragraph", f"Абзац {i} довший за {PARAGRAPH_WARN} знаків: з телефона це суцільна стіна тексту. Розбий на 2–3 абзаци.")
    return issues


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Технічна перевірка допису для Telegram-каналу")
    ap.add_argument("file", help="текстовий файл із дописом")
    ap.add_argument("--media", action="store_true", help="текст — підпис під фото, відео чи альбомом (ліміт 1024)")
    ap.add_argument("--json", action="store_true", help="результат у JSON")
    args = ap.parse_args(argv)
    path = Path(args.file)
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        print(f"Не вдалося прочитати {path}: {exc}", file=sys.stderr)
        return 2
    issues = check(text, media=args.media)
    fails = sum(1 for i in issues if i["level"] == "FAIL")
    warns = sum(1 for i in issues if i["level"] == "WARN")
    status = "FAIL" if fails else "WARN" if warns else "PASS"
    length = utf16_len(visible_text(text).strip())
    if args.json:
        print(json.dumps({"status": status, "length": length, "limit": CAPTION_LIMIT if args.media else TEXT_LIMIT, "issues": issues}, ensure_ascii=False, indent=2))
    else:
        print(f"{status} — FAIL: {fails}, WARN: {warns} · довжина {length}/{CAPTION_LIMIT if args.media else TEXT_LIMIT}")
        for i in issues:
            print(f"  [{i['level']}] {i['message']}")
        print("Зміст, голос і доречність перевіряє людина.")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
