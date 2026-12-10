#!/usr/bin/env python3
"""Take Selector V1: conservative transcript-based repeated-take detection.

Documentation: VIDEO-EDITING-TOOLKIT/TAKE-SELECTOR-V1.md

When the speaker records the same phrase several times, this module groups the similar
utterances from the existing word-level transcript, ranks the takes with transparent text/ASR
heuristics and writes a review report. It is a PROPOSAL only:

- it never edits or renders media and never touches subtitles or the subtitle approval;
- `edit_decisions.cuts` is always empty and `edit_decisions.approved` is always false;
- turning a take into a cut happens only in `video_toolkit.py suggest-cuts --take-analysis`,
  and only for takes whose text the user has already removed from the approved subtitles.
"""
from __future__ import annotations

import argparse
import sys
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import video_toolkit as vt  # noqa: E402  (shared JSON, filler/repeat detection and time helpers)
from video_toolkit import ToolkitError  # noqa: E402

SENTENCE_END = (".", "!", "?", "…")
MIN_WORDS = 4
WINNER_MARGIN = 3.0
# «Перемагає останній дубль»: the latest take is proposed unless it scores clearly lower (by this many points)
# or does not end a sentence (likely cut off). Still only a proposal: the person chooses.
LAST_TAKE_TOLERANCE = 12.0
# Possible self-correction markers. Matched as whole tokens / token sequences, never substrings.
REPAIR_MARKERS = {
    "en": ["sorry", "actually", "rather", "i mean", "let me start again", "start again"],
    "uk": ["тобто", "точніше", "перепрошую", "ні"],
    "pl": ["znaczy", "przepraszam", "właściwie"],
}


class TakeSelectorError(ToolkitError):
    """Raised when a transcript cannot safely be analysed."""


def _ends_sentence(text: str) -> bool:
    return text.rstrip().rstrip("\"'’”»)").endswith(SENTENCE_END)


def load_transcript(path: Path) -> dict[str, Any]:
    try:
        data = vt.load_json(path)
    except ToolkitError as exc:
        raise TakeSelectorError(str(exc)) from exc
    if not isinstance(data.get("segments"), list) or not data["segments"]:
        raise TakeSelectorError("Transcript must contain a non-empty segments array")
    return data


def build_utterances(transcript: dict[str, Any], pause_split_seconds: float = 1.15) -> list[dict[str, Any]]:
    """Build speech units from word timestamps; sentence punctuation and long pauses form boundaries."""
    words: list[dict[str, Any]] = []
    for segment in transcript.get("segments", []):
        if not isinstance(segment, dict) or not isinstance(segment.get("words"), list):
            continue
        for word in segment["words"]:
            if not isinstance(word, dict):
                continue
            start, end, text = word.get("start"), word.get("end"), word.get("text")
            if not isinstance(start, (int, float)) or not isinstance(end, (int, float)):
                continue
            if end <= start or start < 0 or not isinstance(text, str) or not text.strip():
                continue
            words.append({"start": float(start), "end": float(end), "text": text,
                          "probability": word.get("probability")})
    words.sort(key=lambda item: (item["start"], item["end"]))
    if not words:
        raise TakeSelectorError(
            "No valid word-level timestamps found. Run video_toolkit.py transcribe first."
        )

    chunks: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []
    for word in words:
        if current and (word["start"] - current[-1]["end"] >= pause_split_seconds
                        or _ends_sentence(current[-1]["text"])):
            chunks.append(current)
            current = []
        current.append(word)
    if current:
        chunks.append(current)

    utterances = []
    for chunk in chunks:
        tokens = [t for t in (vt._norm_word(w["text"]) for w in chunk) if t]
        if not tokens:
            continue
        probabilities = [float(w["probability"]) for w in chunk if isinstance(w.get("probability"), (int, float))]
        utterances.append({
            "start": round(chunk[0]["start"], 3),
            "end": round(chunk[-1]["end"], 3),
            "duration": round(chunk[-1]["end"] - chunk[0]["start"], 3),
            "text": "".join(w["text"] for w in chunk).strip(),
            "tokens": tokens,
            "words": chunk,
            "word_count": len(tokens),
            "mean_word_probability": round(sum(probabilities) / len(probabilities), 4) if probabilities else None,
        })
    return utterances


def similarity(left: list[str], right: list[str]) -> float:
    if not left or not right:
        return 0.0
    return SequenceMatcher(None, left, right, autojunk=False).ratio()


def detect_repeated_groups(utterances: list[dict[str, Any]], *, min_similarity: float = 0.78,
                           max_gap_seconds: float = 60.0, min_words: int = MIN_WORDS) -> list[dict[str, Any]]:
    """Group similar, non-overlapping utterances spoken within a bounded time window."""
    eligible = [i for i, item in enumerate(utterances) if item["word_count"] >= min_words]
    parent = list(range(len(utterances)))
    pair_scores: dict[tuple[int, int], float] = {}

    def find(item: int) -> int:
        while parent[item] != item:
            parent[item] = parent[parent[item]]
            item = parent[item]
        return item

    for offset, left_index in enumerate(eligible):
        left = utterances[left_index]
        for right_index in eligible[offset + 1:]:
            right = utterances[right_index]
            gap = right["start"] - left["end"]
            if gap > max_gap_seconds:
                break
            if gap < 0:
                continue
            # Avoid comparing tiny fragments against much longer passages.
            if min(left["word_count"], right["word_count"]) / max(left["word_count"], right["word_count"]) < 0.62:
                continue
            score = similarity(left["tokens"], right["tokens"])
            if score >= min_similarity:
                ra, rb = find(left_index), find(right_index)
                if ra != rb:
                    parent[rb] = ra
                pair_scores[(left_index, right_index)] = score

    paired = {index for pair in pair_scores for index in pair}
    components: dict[int, list[int]] = {}
    for index in sorted(paired):
        components.setdefault(find(index), []).append(index)

    groups = []
    for indices in components.values():
        if len(indices) < 2:
            continue
        scores = [score for (a, b), score in pair_scores.items() if a in indices and b in indices]
        groups.append({"occurrences": [utterances[i] for i in indices], "similarity": round(max(scores), 3)})
    groups.sort(key=lambda group: group["occurrences"][0]["start"])
    return groups


def _count_markers(tokens: list[str], markers: list[str]) -> int:
    count = 0
    for marker in markers:
        parts = marker.split()
        count += sum(1 for i in range(len(tokens) - len(parts) + 1) if tokens[i:i + len(parts)] == parts)
    return count


def score_take(utterance: dict[str, Any], language: str) -> dict[str, Any]:
    """Return a transparent heuristic score; not a claim of semantic, visual or audio quality.

    Filler words and immediate repeats come from the same detector that suggest-cuts uses.
    """
    candidates = vt.find_word_candidates({"segments": [{"words": utterance["words"]}]})
    filler_count = sum(1 for c in candidates if c["kind"] == "filler")
    repeated_word_count = sum(1 for c in candidates if c["kind"] == "repeat")
    repair_count = _count_markers(utterance["tokens"], REPAIR_MARKERS.get(language, REPAIR_MARKERS["en"]))
    probability = utterance["mean_word_probability"]
    complete = _ends_sentence(utterance["text"])
    score = 70.0 * (float(probability) if probability is not None else 0.5)
    score -= min(18.0, filler_count * 5.0)
    score -= min(16.0, repeated_word_count * 8.0)
    score -= min(12.0, repair_count * 4.0)
    if complete:
        score += 4.0
    flags = []
    if filler_count:
        flags.append("possible_filler_words")
    if repeated_word_count:
        flags.append("consecutive_repeated_word")
    if repair_count:
        flags.append("possible_self_correction")
    if not complete:
        flags.append("no_sentence_ending_punctuation")
    if probability is None:
        flags.append("word_confidence_unavailable")
    return {
        "score": round(max(0.0, min(100.0, score)), 1),
        "score_basis": "transcript_heuristics_only",
        "flags": flags,
        "metrics": {
            "mean_word_probability": probability,
            "possible_filler_count": filler_count,
            "consecutive_repeated_word_count": repeated_word_count,
            "possible_self_correction_markers": repair_count,
        },
    }


def analyse_transcript(transcript: dict[str, Any], *, min_similarity: float = 0.78,
                       max_gap_seconds: float = 60.0) -> dict[str, Any]:
    utterances = build_utterances(transcript)
    language = str(transcript.get("language") or "en").split("-")[0].lower()
    groups = []
    for number, raw in enumerate(detect_repeated_groups(utterances, min_similarity=min_similarity,
                                                         max_gap_seconds=max_gap_seconds), start=1):
        takes = []
        for take_number, utterance in enumerate(raw["occurrences"], start=1):
            takes.append({
                "take_id": f"G{number}-T{take_number}",
                "source_start": utterance["start"],
                "source_end": utterance["end"],
                "duration_seconds": utterance["duration"],
                "transcript": utterance["text"],
                **score_take(utterance, language),
            })
        ranked = sorted(takes, key=lambda item: item["score"], reverse=True)
        margin = ranked[0]["score"] - ranked[1]["score"]
        for rank, item in enumerate(ranked, start=1):
            item["rank"] = rank
        last = takes[-1]   # takes are in time order: «перемагає останній дубль»
        if (ranked[0]["score"] - last["score"] < LAST_TAKE_TOLERANCE
                and "no_sentence_ending_punctuation" not in last["flags"]):
            winner, basis = last, "last_take"
        elif margin >= WINNER_MARGIN:
            winner, basis = ranked[0], "score"
        else:
            winner, basis = None, None
        for item in takes:
            if winner is None:
                item["proposed_action"] = "compare"
            else:
                item["proposed_action"] = "keep_candidate" if item is winner else "remove_candidate"
        groups.append({
            "group_id": f"TAKE-GROUP-{number:03d}",
            "match_similarity": raw["similarity"],
            "confidence": "HIGH" if raw["similarity"] >= 0.9 else ("MEDIUM" if raw["similarity"] >= 0.84 else "LOW"),
            "recommended_take_id": winner["take_id"] if winner else None,
            "selection_status": "SUGGESTED_WINNER" if winner else "NO_CLEAR_WINNER",
            "selection_basis": basis,
            "selection_margin": round(margin, 1),
            "takes": takes,
            "review_note": (
                "The last take is proposed (the latest attempt usually wins). Listen to every take before approving."
                if basis == "last_take" else
                "The last take looks clearly weaker or cut off, so the best-scoring take is proposed. Listen to every take."
                if basis == "score" else
                "Scores are too close for a reliable automatic recommendation. Compare manually."
            ),
        })

    return {
        "schema_version": 1,
        "analysis_type": "transcript_based_repeated_take_detection",
        "source_sha256": transcript.get("source_sha256"),
        "source_file": transcript.get("source_file"),
        "duration_seconds": transcript.get("duration_seconds"),
        "language": language,
        "settings": {
            "minimum_similarity": min_similarity,
            "maximum_gap_seconds": max_gap_seconds,
            "minimum_words_per_occurrence": MIN_WORDS,
        },
        "summary": {
            "utterances_analysed": len(utterances),
            "repeated_take_groups": len(groups),
            "groups_with_suggested_winner": sum(1 for g in groups if g["selection_status"] == "SUGGESTED_WINNER"),
        },
        "groups": groups,
        "edit_decisions": {
            "status": "AWAITING_HUMAN_REVIEW",
            "approved": False,
            "cuts": [],
            "note": (
                "No cuts are generated or applied. The user decides which takes to drop; their text is then "
                "removed from the subtitles, the new subtitle version is approved, and only then "
                "suggest-cuts --take-analysis may draft cuts for those takes."
            ),
        },
        "limitations": [
            "Detection is based on transcript similarity and word timestamps, not visual understanding.",
            "A repeated phrase may be intentional emphasis rather than a retake.",
            "Transcript-only scores cannot reliably judge delivery, facial expression, framing, clipping or background noise.",
            "Word confidence is an ASR confidence signal, not a direct measure of speaking quality.",
            "Utterance boundaries are estimates based on punctuation and pauses; review the video before cutting.",
            "The built-in filler and self-correction vocabularies are small and not comprehensive.",
        ],
    }


ACTION_UA = {"keep_candidate": "пропозиція: залишити", "remove_candidate": "кандидат на вилучення",
             "compare": "порівняти вручну"}


def report_markdown(analysis: dict[str, Any]) -> str:
    """Ukrainian review table for the chat."""
    summary = analysis["summary"]
    lines = [
        "# Повторні дублі — пропозиція для перевірки",
        "",
        "Автоматичний аналіз транскрипції, а не погоджене рішення. Переглянь і прослухай кожен дубль у відео.",
        "Нічого не вирізано й субтитри не змінено. Оцінка враховує лише текст і впевненість розпізнавання,",
        "а не інтонацію, міміку, кадр чи звук.",
        "",
        f"Фраз проаналізовано: {summary['utterances_analysed']}; груп повторів: {summary['repeated_take_groups']}; "
        f"з чіткою пропозицією: {summary['groups_with_suggested_winner']}.",
    ]
    if not analysis["groups"]:
        lines += ["", "Повторних дублів не знайдено. Усе одно переглянь відео, якщо пам'ятаєш, що перезаписувала фразу."]
    for group in analysis["groups"]:
        if group.get("selection_basis") == "last_take":
            status = f"пропозиція — останній дубль {group['recommended_take_id']}"
        elif group["recommended_take_id"]:
            status = (f"пропозиція — {group['recommended_take_id']} (останній дубль помітно слабший "
                      "або обірваний — прослухай)")
        else:
            status = "чіткого переможця немає, порівняй вручну"
        lines += [
            "",
            f"## {group['group_id']} — схожість {group['match_similarity']:.2f} ({group['confidence']}); {status}",
            "",
            "| Дубль | Час | Текст | Оцінка | Позначки | Пропозиція |",
            "|---|---|---|---|---|---|",
        ]
        for take in group["takes"]:
            text = take["transcript"].replace("|", "\\|")
            flags = ", ".join(take["flags"]) or "—"
            lines.append(f"| {take['take_id']} | {vt.fmt_time(take['source_start'])}–{vt.fmt_time(take['source_end'])} | "
                         f"{text} | {take['score']} | {flags} | {ACTION_UA[take['proposed_action']]} |")
    lines += [
        "",
        "## Що далі",
        "",
        "1. Людина сама обирає, які дублі прибрати.",
        "2. Текст цих дублів прибирається з чернетки субтитрів; нова версія субтитрів погоджується окремо (Hard Render Lock).",
        "3. Лише після цього `suggest-cuts --take-analysis` додає склейки для цих дублів у чернетку плану — теж як пропозицію.",
    ]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Detect repeated spoken takes and propose which to keep. Never edits video or subtitles."
    )
    parser.add_argument("--transcript", required=True, help="JSON output from video_toolkit.py transcribe")
    parser.add_argument("--output", required=True, help="Path for take-analysis.json")
    parser.add_argument("--report", help="Markdown table for the chat (default: <output>.report.md)")
    parser.add_argument("--min-similarity", type=float, default=0.78)
    parser.add_argument("--max-gap", type=float, default=60.0, help="Maximum seconds between repeated takes")
    args = parser.parse_args(argv)
    if not 0.5 <= args.min_similarity <= 1.0:
        parser.error("--min-similarity must be between 0.5 and 1.0")
    if args.max_gap <= 0:
        parser.error("--max-gap must be greater than zero")
    try:
        transcript = load_transcript(Path(args.transcript).expanduser().resolve())
        result = analyse_transcript(transcript, min_similarity=args.min_similarity, max_gap_seconds=args.max_gap)
        output = Path(args.output).expanduser().resolve()
        vt.write_json(output, result)
        report = Path(args.report).expanduser().resolve() if args.report else output.with_suffix(".report.md")
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(report_markdown(result), encoding="utf-8")
    except (ToolkitError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    s = result["summary"]
    print(f"Take analysis: {output}")
    print(f"Report for the chat: {report}")
    print(f"Utterances: {s['utterances_analysed']}; repeated-take groups: {s['repeated_take_groups']}; "
          f"suggested winners: {s['groups_with_suggested_winner']}")
    print("Proposal only: no video, subtitles or approval were changed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
