# Take Selector V1 — repeated-take analysis

## Purpose

When the speaker records the same phrase several times, Take Selector reads the existing word-level transcript, groups the similar utterances, ranks the takes with transparent transcript heuristics and writes a review report for the chat.

It is an analysis-only **proposal**. It does not modify the source video, the subtitles, the subtitle approval or `edit-plan.json`, and it never renders media.

## Run

Create the transcript as usual:

```bash
VIDEO-EDITING-TOOLKIT/.venv/bin/python VIDEO-EDITING-TOOLKIT/scripts/video_toolkit.py transcribe \
  --input VIDEO-EDITING-TOOLKIT/job/source.mp4 \
  --output VIDEO-EDITING-TOOLKIT/job/transcript.json
```

Analyse repeated takes:

```bash
python3 VIDEO-EDITING-TOOLKIT/scripts/take_selector.py \
  --transcript VIDEO-EDITING-TOOLKIT/job/transcript.json \
  --output VIDEO-EDITING-TOOLKIT/job/take-analysis.json
```

Outputs:

- `take-analysis.json` — machine-readable result (schema: `schemas/take-analysis.schema.json`).
- `take-analysis.report.md` (or `--report <path>`) — Ukrainian table for the chat: group, take, timecodes, text, score, flags and proposal.

Optional tuning:

- `--min-similarity 0.78` — similarity threshold from 0.5 to 1.0.
- `--max-gap 60` — maximum seconds between two candidate takes.

Standard library only; it imports shared helpers from `video_toolkit.py`. A transcript without valid word-level `start`/`end`/`text` fails with exit code 2 and writes nothing.

## Workflow and cooperation with `suggest-cuts`

1. `transcribe` → `take_selector.py`. Show the take report next to the subtitle draft.
2. The user listens to / watches the candidates and decides which takes to drop.
3. The text of the dropped takes is removed from the subtitle draft. The new subtitle version goes through the normal explicit approval (`approve`, Hard Render Lock bound to source + subtitle SHA-256). Take selection never replaces subtitle approval.
4. `suggest-cuts --subtitles job/approved_subtitles.json --take-analysis job/take-analysis.json` adds a draft cut (reason `take`) for a take only when:
   - approved subtitles were passed;
   - the take no longer overlaps any approved subtitle segment;
   - another take of the same group is still in the approved subtitles;
   - the analysis `source_sha256` matches the input video (otherwise the command fails).
   The take interval is carved away from every approved subtitle segment (same helper as pause cuts), so the renderer's subtitle-intersection check still holds. Takes that are still subtitled, or groups with no subtitled take, are only listed in the report.
5. The draft plan is still a proposal shown to the user before it becomes `edit-plan.json`.

Why this split: `suggest-cuts` already lists single filler words and immediate repeats ("я я") inside speech as candidates; Take Selector reuses that same detector for its scoring and adds phrase-level grouping of whole repeated attempts. Turning a take into a cut is gated by the approved subtitles, so a take is never removed while its words are still part of the approved text.

## What V1 detects

- Similar utterances (≥ 4 words, similar length) repeated within the time window.
- Approximate utterance boundaries from sentence punctuation and pauses ≥ 1.15 s between words.
- Filler words and consecutive repeated words (shared detector with `suggest-cuts`; uk/en/pl lists).
- Possible self-correction markers from a small uk/en/pl vocabulary, matched as whole words.
- ASR word probability, when present, as one limited signal.

## Ranking and interpretation

Score = 70 × mean word probability (0.5 when absent) − fillers (5 each, max 18) − repeated words (8 each, max 16) − self-correction markers (4 each, max 12) + 4 for sentence-ending punctuation. It is a transparent heuristic, not an AI judgement of delivery.

**Last take wins (default proposal).** The latest take in the group is proposed as `keep_candidate` (others `remove_candidate`, `selection_basis: last_take`) unless it scores at least 12 points below the best take or does not end a sentence (likely cut off). Then the best-scoring take is proposed if it is at least 3 points above the next one (`selection_basis: score`); otherwise the group is `NO_CLEAR_WINNER` and every take is `compare`. Either way it is only a proposal: the person listens and chooses.

Similarity confidence: HIGH (0.90+), MEDIUM (0.84–0.899), LOW (below 0.84). Engineering thresholds, not calibrated probabilities.

## Safety and limitations

- `edit_decisions.cuts` is always empty, `edit_decisions.approved` is always false, status is `AWAITING_HUMAN_REVIEW`.
- Repetition can be intentional emphasis. Similarity is a review signal, not proof of a failed take.
- Word timestamps locate speech but do not prove silence-safe cut boundaries; review take cuts by ear.
- Transcript-only analysis cannot judge tone, facial expression, eye contact, framing, clipping, room noise or naturalness.
- ASR confidence is not a measure of speaking quality.
- Filler and self-correction vocabularies are small and not comprehensive.

## Status

Implemented and covered by unit and synthetic end-to-end tests (`tests/test_take_selector.py`, including generated FFmpeg media for the `suggest-cuts` cooperation). **No real user video has been processed by this module yet**; do not call it production-ready until it is checked on real footage in the cloud host.
