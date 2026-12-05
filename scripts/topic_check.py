#!/usr/bin/env python3
"""AI LAB topic repetition check: warn when a new content topic repeats one that was already used.

Read-only. Compares candidate topics with the private topics log
(.user-profile/topics-log.md, template PERSONAL-PROFILES/topics-log.template.md)
and with each other. Word-overlap heuristic only: it does not understand synonyms,
so Claude still checks the meaning itself (07-INSTAGRAM-CONTENT-STUDIO/TOPIC-REPETITION-CHECK_UA.md).

    python3 scripts/topic_check.py --topic "Чому учні кидають курс" --angle "історія"
    python3 scripts/topic_check.py --plan plan.md            # Markdown table with «Тема» and «Кут подачі»
    python3 scripts/topic_check.py --plan plan.md --json
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_LOG = ROOT / ".user-profile" / "topics-log.md"

SAME, SIMILAR, NEW = "ТА САМА", "СХОЖА", "НОВА"

TOPIC_RELATED = 0.5   # topics share at least this much → same subject
TOPIC_IDENTICAL = 0.85
THESIS_SAME = 0.6     # same main idea → same topic whatever the angle

COLUMNS = {
    "date": ("дата",),
    "platform": ("платформа", "платформи"),
    "format": ("формат",),
    "topic": ("тема",),
    "angle": ("кут подачі", "кут"),
    "thesis": ("головна думка", "думка"),
    "status": ("статус",),
    "file": ("файл", "файли"),
}

STOPWORDS = set(
    """
    і й та а але або чи як що чому навіщо коли де куди хто який яка яке які якого якій
    для про без під над при через після перед до від із зі з у в на по за між
    не ні так вже ще лише тільки теж також навіть дуже більше менше найбільше
    це цей ця ці той та те ті цього цьому свій своя своє свої мій моя моє мої
    твій твоя ваш ваша наш наша ти ви ми вони він вона воно я мене тебе вас нас їх
    бути є був була було були буде мати має треба можна варто потрібно чого чим
    усі всі весь вся все кожен кожна один одна два дві три чотири п'ять топ раз
    """.split()
)

ENDINGS = sorted(
    """ями ами ові еві ого ому ими ють ать ить ять ій ий ою ею ах ях ів їв ам ям ом ем ти ть ує
    а я о е и і ї у ю ь є""".split(),
    key=len,
    reverse=True,
)


@dataclass
class Topic:
    topic: str
    angle: str = ""
    thesis: str = ""
    date: str = ""
    platform: str = ""
    format: str = ""
    status: str = ""
    file: str = ""
    source: str = ""


@dataclass
class Match:
    level: str
    score: float
    with_topic: str
    with_angle: str
    with_date: str
    with_status: str
    with_file: str
    reason: str


@dataclass
class Result:
    topic: str
    angle: str
    level: str = NEW
    matches: list[Match] = field(default_factory=list)


def stem(word: str) -> str:
    if word.endswith(("ся", "сь")) and len(word) > 5:
        word = word[:-2]
    for end in ENDINGS:
        if word.endswith(end) and len(word) - len(end) >= 3:
            word = word[: -len(end)]
            break
    return word[:5]


def terms(text: str) -> set[str]:
    text = text.lower().replace("’", "'").replace("ʼ", "'").replace("`", "'")
    words = re.findall(r"[a-zа-яіїєґ']+", text)
    return {stem(w.strip("'")) for w in words if len(w.strip("'")) >= 3 and w not in STOPWORDS}


def similarity(a: str, b: str) -> float:
    ta, tb = terms(a), terms(b)
    if not ta or not tb:
        return 0.0
    return 2 * len(ta & tb) / (len(ta) + len(tb))


def norm_angle(angle: str) -> str:
    return " ".join(sorted(terms(angle)))


def md_cells(line: str) -> list[str]:
    body = line.strip().strip("|")
    return [c.strip() for c in re.split(r"(?<!\\)\|", body)]


def parse_table(text: str, source: str) -> list[Topic]:
    """Rows of every Markdown table whose header has a «Тема» column."""
    rows: list[Topic] = []
    index: dict[str, int] | None = None
    for line in text.splitlines():
        if not line.strip().startswith("|"):
            index = None
            continue
        cells = md_cells(line)
        if index is None:
            lower = [c.lower().strip("* ") for c in cells]
            found = {}
            for key, names in COLUMNS.items():
                for i, name in enumerate(lower):
                    if name in names and key not in found:
                        found[key] = i
            index = found if "topic" in found else {}
            continue
        if not index or all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
            continue
        get = lambda k: cells[index[k]] if k in index and index[k] < len(cells) else ""
        if get("topic"):
            rows.append(Topic(**{k: get(k) for k in COLUMNS}, source=source))
    return rows


def compare(cand: Topic, other: Topic) -> Match | None:
    t_sim = max(similarity(cand.topic, other.topic), similarity(cand.topic, other.thesis) if other.thesis else 0.0)
    th_sim = similarity(cand.thesis, other.thesis) if cand.thesis and other.thesis else 0.0
    if t_sim < TOPIC_RELATED and th_sim < THESIS_SAME:
        return None
    rejected = other.status.lower().startswith(("відхил", "reject"))
    same_angle = bool(cand.angle) and norm_angle(cand.angle) == norm_angle(other.angle)
    if rejected:
        level, reason = SAME, "цю тему раніше відхилили"
    elif th_sim >= THESIS_SAME:
        level, reason = SAME, "та сама головна думка"
    elif same_angle:
        level, reason = SAME, "той самий кут подачі"
    elif not cand.angle and t_sim >= TOPIC_IDENTICAL:
        level, reason = SAME, "майже те саме формулювання, кут не названо"
    elif not cand.angle:
        level, reason = SIMILAR, "схожа тема; назви кут подачі, щоб відрізнити"
    else:
        level, reason = SIMILAR, f"схожа тема, інший кут ({cand.angle} замість {other.angle or 'не вказано'})"
    return Match(level, round(max(t_sim, th_sim), 2), other.topic, other.angle, other.date, other.status, other.file, reason)


def check(candidates: list[Topic], log: list[Topic]) -> list[Result]:
    results = []
    for i, cand in enumerate(candidates):
        res = Result(cand.topic, cand.angle)
        earlier = [(o, "журнал") for o in log] + [(o, "цей план") for o in candidates[:i]]
        for other, where in earlier:
            m = compare(cand, other)
            if m:
                if where == "цей план":
                    m.with_date = m.with_date or "цей план"
                res.matches.append(m)
        res.matches.sort(key=lambda m: (m.level != SAME, -m.score))
        if res.matches:
            res.level = res.matches[0].level
        results.append(res)
    return results


def plural(n: int, one: str, few: str, many: str) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return f"{n} {one}"
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return f"{n} {few}"
    return f"{n} {many}"


def render(results: list[Result], log_path: Path, log_rows: int, log_exists: bool) -> str:
    out = ["## Перевірка повторів тем", ""]
    if not log_exists:
        out.append(f"Журналу тем ще немає ({log_path}). Перевірено лише теми між собою.")
    else:
        out.append(f"Журнал: {log_path} — {plural(log_rows, 'тема', 'теми', 'тем')}.")
    out += ["", "| # | Тема | Кут | Результат | З чим збіг |", "|---|---|---|---|---|"]
    for i, r in enumerate(results, 1):
        if r.matches:
            m = r.matches[0]
            prev = f"{m.with_date}: {m.with_topic} (кут: {m.with_angle or '—'}) — {m.reason}"
            if m.with_file:
                prev += f"; {m.with_file}"
        else:
            prev = "—"
        mark = {SAME: "⚠ ТА САМА", SIMILAR: "≈ СХОЖА", NEW: "НОВА"}[r.level]
        out.append(f"| {i} | {r.topic} | {r.angle or '—'} | {mark} | {prev} |")
    same = sum(r.level == SAME for r in results)
    similar = sum(r.level == SIMILAR for r in results)
    out += ["", f"Разом: {same} ТА САМА, {similar} СХОЖА, {len(results) - same - similar} НОВА."]
    out.append("Евристика за словами: синонімів не бачить. Перевір теми за змістом самостійно.")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--log", type=Path, default=DEFAULT_LOG, help="журнал тем (типово .user-profile/topics-log.md)")
    p.add_argument("--plan", type=Path, help="Markdown-файл плану з колонками «Тема» і «Кут подачі»")
    p.add_argument("--topic", help="одна тема для перевірки")
    p.add_argument("--angle", default="", help="кут подачі для --topic")
    p.add_argument("--thesis", default="", help="головна думка для --topic")
    p.add_argument("--json", action="store_true")
    args = p.parse_args(argv)

    candidates: list[Topic] = []
    if args.plan:
        try:
            candidates += parse_table(args.plan.read_text(encoding="utf-8"), str(args.plan))
        except OSError as e:
            print(f"Не вдалося прочитати план: {e}", file=sys.stderr)
            return 2
    if args.topic:
        candidates.append(Topic(args.topic, args.angle, args.thesis, source="--topic"))
    if not candidates:
        print("Немає тем для перевірки: дай --topic або --plan з колонкою «Тема».", file=sys.stderr)
        return 2

    log_exists = args.log.is_file()
    log = parse_table(args.log.read_text(encoding="utf-8"), str(args.log)) if log_exists else []
    if args.plan and log_exists and args.plan.resolve() == args.log.resolve():
        log = []
    results = check(candidates, log)

    if args.json:
        print(json.dumps({"log": str(args.log), "log_exists": log_exists, "log_rows": len(log),
                          "results": [asdict(r) for r in results]}, ensure_ascii=False, indent=2))
    else:
        print(render(results, args.log, len(log), log_exists))
    return 0


if __name__ == "__main__":
    sys.exit(main())
