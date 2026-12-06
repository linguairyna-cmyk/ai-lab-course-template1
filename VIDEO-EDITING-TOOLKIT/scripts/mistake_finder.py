#!/usr/bin/env python3
"""Mistake Finder: stutters, cut-off words, false starts and fillers, from the word-level transcript.

Complements Take Selector (whole repeated takes) and `suggest-cuts` (pauses). It is a PROPOSAL only:

- it never edits or renders media and never touches subtitles or the subtitle approval;
- every candidate is shown to the person in context; emphatic repetition ("ніколи, ніколи") and
  rhetorical doubling look the same as a stutter to a machine, so the person decides;
- a candidate becomes a draft cut only in `video_toolkit.py suggest-cuts --mistakes`, and only once
  its time range is outside the APPROVED subtitle segments (the person agreed to drop it and the
  new subtitle version was approved).

Editing rules applied here (from real edit rounds, see .claude/skills/video-studio/references/editing-rules.md):
- cut between phrases, never inside one: each candidate says whether both sides of the cut are silent;
- a filler is a clean cut only with silence on both sides; a filler that runs into the next word stays
  listed as "inside a phrase" because cutting it would clip the neighbouring words;
- the voice is never sped up to save time.

Detection logic adapted from the MIT-licensed AI CAMP video-edit kit (cut-mistakes); see
VIDEO-EDITING-TOOLKIT/THIRD-PARTY-NOTICES.md. Unlike the original, tokens keep Cyrillic and other
non-Latin letters, so Ukrainian speech is analysed too.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import video_toolkit as vt  # noqa: E402  (shared JSON, word normalisation, filler list, time helpers)
from video_toolkit import ToolkitError  # noqa: E402

ANALYSIS_TYPE = "transcript_based_mistake_detection"
STUTTER_MAX_GAP = 0.6        # seconds between the two copies of a repeated word / phrase
CLEAN_GAP = 0.08             # silence on a cut side that makes it a join "between phrases"
PHRASE_PAUSE = 0.35          # a pause this long splits phrases for false-start detection
FALSE_START_MAX_WORDS = 5
FALSE_START_MAX_SECONDS = 3.0
FALSE_START_MAX_GAP = 3.0


def load_words(transcript: dict[str, Any]) -> list[dict[str, Any]]:
    words = []
    for segment in transcript.get("segments", []):
        for word in (segment.get("words") or []) if isinstance(segment, dict) else []:
            if not isinstance(word, dict):
                continue
            start, end, text = word.get("start"), word.get("end"), word.get("text")
            if not isinstance(start, (int, float)) or not isinstance(end, (int, float)) or end <= start:
                continue
            if not isinstance(text, str) or not text.strip():
                continue
            words.append({"start": float(start), "end": float(end), "text": text.strip(),
                          "token": vt._norm_word(text).strip("-'’")})
    words.sort(key=lambda w: (w["start"], w["end"]))
    if not words:
        raise ToolkitError("No word-level timestamps found. Run video_toolkit.py transcribe first.")
    return words


def _text(words: list[dict[str, Any]]) -> str:
    return " ".join(w["text"] for w in words)


def _context(words: list[dict[str, Any]], first: int, last: int, around: int = 5) -> str:
    return _text(words[max(0, first - around):min(len(words), last + 1 + around)])


def _join(words: list[dict[str, Any]], first: int, last: int) -> dict[str, Any]:
    """How clean the cut [words[first].start, words[last].end] is: silence before and after it."""
    before = words[first]["start"] - words[first - 1]["end"] if first > 0 else 9.0
    after = words[last + 1]["start"] - words[last]["end"] if last + 1 < len(words) else 9.0
    clean = before >= CLEAN_GAP and after >= CLEAN_GAP
    return {"silence_before": round(max(0.0, before), 3), "silence_after": round(max(0.0, after), 3),
            "join": "between_phrases" if clean else "inside_phrase"}


def _cut_range(words: list[dict[str, Any]], first: int, last: int) -> dict[str, float]:
    """Remove words[first..last]; the cut ends where the kept word starts, so no syllable is lost."""
    end = words[last + 1]["start"] if last + 1 < len(words) else words[last]["end"]
    return {"start": round(words[first]["start"], 3), "end": round(end, 3)}


def find_stutters(words: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Repeated words or short phrases said back to back ("я я", "я хочу я хочу"), and cut-off words ("при- привіт")."""
    found: list[dict[str, Any]] = []
    taken: set[int] = set()
    tokens = [w["token"] for w in words]
    for n in (3, 2, 1):
        for i in range(len(words) - 2 * n + 1):
            block = range(i, i + n)
            if any(j in taken for j in range(i, i + 2 * n)):
                continue
            if not all(tokens[j] for j in range(i, i + 2 * n)):
                continue
            if tokens[i:i + n] != tokens[i + n:i + 2 * n]:
                continue
            if words[i + n]["start"] - words[i + n - 1]["end"] >= STUTTER_MAX_GAP:
                continue
            taken.update(block)
            # "ніколи, ніколи": a comma between the copies usually marks deliberate emphasis.
            emphatic = words[i + n - 1]["text"].endswith((",", "!", "…"))
            found.append({"type": "stutter", "first": i, "last": i + n - 1,
                          "keeps": _text(words[i + n:i + 2 * n]),
                          "confidence": "high" if n > 1 and not emphatic else "medium",
                          "note": ("схоже на навмисний наголос" if emphatic else
                                   "повтор фрази" if n > 1 else "повтор слова (перевір: може бути навмисний наголос)")})
    for i in range(len(words) - 1):
        raw, nxt = words[i]["text"], words[i + 1]["token"]
        if i in taken or not raw.endswith(("-", "—", "–")) or not words[i]["token"] or not nxt:
            continue
        if nxt.startswith(words[i]["token"]) and nxt != words[i]["token"]:
            taken.add(i)
            found.append({"type": "cut_off_word", "first": i, "last": i, "keeps": words[i + 1]["text"],
                          "confidence": "high", "note": "обірване слово, далі сказане повністю"})
    return found


def _phrases(words: list[dict[str, Any]]) -> list[tuple[int, int]]:
    phrases, start = [], 0
    for i in range(1, len(words)):
        if words[i]["start"] - words[i - 1]["end"] >= PHRASE_PAUSE or vt_ends_sentence(words[i - 1]["text"]):
            phrases.append((start, i - 1))
            start = i
    phrases.append((start, len(words) - 1))
    return phrases


def vt_ends_sentence(text: str) -> bool:
    return text.rstrip().rstrip("\"'’”»)").endswith((".", "!", "?", "…"))


def find_false_starts(words: list[dict[str, Any]], taken: set[int]) -> list[dict[str, Any]]:
    """A short phrase abandoned and started again with the same opening ("Сьогодні я... Сьогодні я покажу")."""
    found = []
    phrases = _phrases(words)
    for (a0, a1), (b0, b1) in zip(phrases, phrases[1:]):
        a_tokens = [w["token"] for w in words[a0:a1 + 1] if w["token"]]
        b_tokens = [w["token"] for w in words[b0:b1 + 1] if w["token"]]
        if len(a_tokens) < 2 or len(a_tokens) > FALSE_START_MAX_WORDS or len(b_tokens) <= len(a_tokens):
            continue
        if words[a1]["end"] - words[a0]["start"] > FALSE_START_MAX_SECONDS:
            continue
        if words[b0]["start"] - words[a1]["end"] > FALSE_START_MAX_GAP:
            continue
        if a_tokens[:2] != b_tokens[:2] or any(j in taken for j in range(a0, a1 + 1)):
            continue
        same_prefix = b_tokens[:len(a_tokens)] == a_tokens
        taken.update(range(a0, a1 + 1))
        found.append({"type": "false_start", "first": a0, "last": a1, "keeps": _text(words[b0:b1 + 1]),
                      "confidence": "high" if same_prefix else "medium",
                      "note": "фразу почато й почато знову"})
    return found


def find_fillers(words: list[dict[str, Any]], taken: set[int]) -> list[dict[str, Any]]:
    found = []
    for i, word in enumerate(words):
        if i in taken or word["token"] not in vt.ALL_FILLERS:
            continue
        found.append({"type": "filler", "first": i, "last": i, "keeps": "", "confidence": "high",
                      "note": "слово-паразит"})
    return found


def analyse(transcript: dict[str, Any]) -> dict[str, Any]:
    words = load_words(transcript)
    raw = find_stutters(words)
    taken = {j for c in raw for j in range(c["first"], c["last"] + 1)}
    raw += find_false_starts(words, taken)
    taken |= {j for c in raw for j in range(c["first"], c["last"] + 1)}
    raw += find_fillers(words, taken)
    raw.sort(key=lambda c: words[c["first"]]["start"])
    candidates = []
    for n, c in enumerate(raw, start=1):
        join = _join(words, c["first"], c["last"])
        cut = _cut_range(words, c["first"], c["last"])
        if c["type"] == "filler" and join["join"] == "inside_phrase":
            recommend = "keep"      # cutting it would clip the neighbouring words
        elif c["confidence"] == "high":
            recommend = "cut"
        else:
            recommend = "review"
        candidates.append({
            "id": f"m{n:03d}", "type": c["type"], "confidence": c["confidence"], "recommend": recommend,
            "cut": cut, "removes": _text(words[c["first"]:c["last"] + 1]), "keeps": c["keeps"],
            "context": _context(words, c["first"], c["last"]), "note": c["note"], **join,
        })
    counts: dict[str, int] = {}
    for c in candidates:
        counts[c["type"]] = counts.get(c["type"], 0) + 1
    return {
        "analysis_type": ANALYSIS_TYPE,
        "source_file": transcript.get("source_file"),
        "source_sha256": transcript.get("source_sha256"),
        "word_count": len(words),
        "counts": counts,
        "candidates": candidates,
        "edit_decisions": {"approved": False, "cuts": []},
        "note": "Proposal only. The person decides every candidate; nothing is cut here.",
    }


TYPE_UA = {"stutter": "запинка / повтор", "cut_off_word": "обірване слово",
           "false_start": "хибний початок фрази", "filler": "слово-паразит"}
RECOMMEND_UA = {"cut": "прибрати", "review": "вирішити на слух", "keep": "залишити"}
JOIN_UA = {"between_phrases": "у паузі", "inside_phrase": "усередині фрази — перевір на слух"}


def report_markdown(analysis: dict[str, Any]) -> str:
    lines = [
        "# Запинки, хибні початки й слова-паразити (лише пропозиція)",
        "",
        "Нічого не вирізано. Вирішуєш ти: машина не відрізняє запинку від навмисного повтору для наголосу.",
        "Склейка «усередині фрази» може зачепити сусіднє слово, тому такі місця краще перевірити на слух.",
        "Голос ніколи не пришвидшується, щоб скоротити ролик (лише якщо ти сама про це попросиш).",
        "",
        "| # | Час | Що прибрати | Що лишається | Тип | Склейка | Порада |",
        "|---|---|---|---|---|---|---|",
    ]
    for n, c in enumerate(analysis["candidates"], start=1):
        lines.append(f"| {n} | {vt.fmt_time(c['cut']['start'])}–{vt.fmt_time(c['cut']['end'])} | «{c['removes']}» | "
                     f"{('«' + c['keeps'] + '»') if c['keeps'] else '—'} | {TYPE_UA[c['type']]} | {JOIN_UA[c['join']]} | "
                     f"{RECOMMEND_UA[c['recommend']]} |")
    if not analysis["candidates"]:
        lines.append("| — | — | Нічого не знайдено: чисте мовлення — теж нормальний результат | — | — | — | — |")
    lines += ["", "Контекст кожного місця — у JSON (`context`). Повторні дублі цілих фраз шукає Take Selector."]
    return "\n".join(lines) + "\n"


def mistake_cut_proposals(analysis: dict[str, Any], subtitles: dict[str, Any] | None, *,
                          min_cut: float = 0.05) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """For suggest-cuts: a candidate is a draft cut only when its range is outside every approved subtitle segment."""
    segments = vt.speech_segments(subtitles)
    cuts, rows = [], []
    for c in analysis.get("candidates", []):
        start, end = float(c["cut"]["start"]), float(c["cut"]["end"])
        row = {"id": c["id"], "type": c["type"], "start": start, "end": end, "removes": c.get("removes", ""),
               "status": "candidate"}
        if subtitles is not None:
            if any(s < end and e > start for s, e in segments):
                row["status"] = "in_subtitles"
            elif end - start >= min_cut:
                row["status"] = "draft_cut"
                cuts.append({"start": round(start, 3), "end": round(end, 3), "reason": "mistake"})
        rows.append(row)
    return cuts, rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Find stutters, cut-off words, false starts and fillers. Never edits video or subtitles.")
    parser.add_argument("--transcript", required=True, help="JSON output from video_toolkit.py transcribe")
    parser.add_argument("--output", required=True, help="Path for mistakes.json")
    parser.add_argument("--report", help="Markdown table for the chat (default: <output>.report.md)")
    args = parser.parse_args(argv)
    try:
        transcript = vt.load_json(Path(args.transcript).expanduser().resolve())
        result = analyse(transcript)
        output = Path(args.output).expanduser().resolve()
        vt.write_json(output, result)
        report = Path(args.report).expanduser().resolve() if args.report else output.with_suffix(".report.md")
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(report_markdown(result), encoding="utf-8")
    except (ToolkitError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print(f"Mistake analysis: {output}")
    print(f"Report for the chat: {report}")
    print(f"Candidates: {len(result['candidates'])} {result['counts']}")
    print("Proposal only: no video, subtitles or approval were changed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
