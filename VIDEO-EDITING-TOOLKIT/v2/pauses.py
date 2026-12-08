"""REEL AI STUDIO V2 — «Паузи» block of the review page.

Two pure steps, used by `v2_toolkit.py pause-data` and `pause-apply`:

* `build()` lists the pauses of the current version for the page: the pauses that are
  cut out (each can be given back) and the pauses still in the video between phrases
  (each can be cut out), with output-timeline times and two estimates for the
  «Більше повітря» / «Щільніше» choice.
* `apply()` turns the person's choice from the page (`state/pauses`) into new plan cuts
  and moves every output-timeline item of the plan (inserts, effects, transitions,
  sounds, titles, overlays) so it stays on the same spoken moment.

Rules kept here: a pause is only ever cut between phrases (never inside a subtitle or
transcript segment), cuts that are not pauses (removed takes, stutters) are never given
back from the page, and the voice is never sped up — only silence changes.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any

TIGHT_MIN = 0.3     # «Щільніше» and the «лишилися» list: pauses between phrases from 0.3 s
AIR_EXTRA = 0.15    # «Більше повітря»: each cut pause gives back 0.15 s on each side
MIN_CUT = 0.25      # a cut shorter than this is not worth a splice: it is given back whole
PAUSE_SHARE = 0.8   # a plan cut counts as a pause when at least 80% of it is detected silence
PADDING = 0.15      # breath room kept next to words, same as suggest-cuts
TIMED_LISTS = ("inserts", "effects", "transitions", "sfx", "titles", "overlays")
PACES = ("keep", "airier", "tighter")


class PauseError(ValueError):
    pass


def _cuts(cuts: list[dict[str, Any]]) -> list[tuple[float, float]]:
    return sorted((float(c["start"]), float(c["end"])) for c in cuts)


def cuts_key(cuts: list[dict[str, Any]]) -> str:
    """Fingerprint of a plan's cuts: pause data is only valid for the cuts it was built from."""
    raw = json.dumps([[round(a, 3), round(b, 3)] for a, b in _cuts(cuts)])
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def src_to_out(s: float, cuts: list[tuple[float, float]]) -> float:
    """Source time -> output time; a moment inside a cut lands on the splice."""
    removed = 0.0
    for a, b in cuts:
        if b <= s:
            removed += b - a
        elif a < s < b:
            return a - removed
        else:
            break
    return s - removed


def out_to_src(t: float, cuts: list[tuple[float, float]], duration: float) -> float:
    """Output time -> source time; a splice point maps to the start of the piece after it."""
    cursor = 0.0  # source position of the current kept piece start
    out = 0.0
    for a, b in cuts + [(duration, duration)]:
        piece = a - cursor
        if t < out + piece or (a == duration and t <= out + piece):
            return cursor + (t - out)
        out += piece
        cursor = b
    return duration


def _overlap(a: float, b: float, spans: list[tuple[float, float]]) -> float:
    return sum(max(0.0, min(b, y) - max(a, x)) for x, y in spans)


def _subtract(a: float, b: float, spans: list[tuple[float, float]]) -> list[tuple[float, float]]:
    pieces = [(a, b)]
    for x, y in sorted(spans):
        nxt = []
        for p, q in pieces:
            if y <= p or x >= q:
                nxt.append((p, q))
                continue
            if x > p:
                nxt.append((p, x))
            if y < q:
                nxt.append((y, q))
        pieces = nxt
    return pieces


def _id(prefix: str, start: float) -> str:
    return f"{prefix}{int(round(start * 100))}"


def build(duration: float, plan_cuts: list[dict[str, Any]], silences: list[tuple[float, float]],
          protect: list[tuple[float, float]], *, padding: float = PADDING) -> dict[str, Any]:
    cuts = _cuts(plan_cuts)
    sil = [(max(0.0, a), min(b, duration)) for a, b in silences]
    removed = []
    for a, b in cuts:
        kind = "pause" if b > a and _overlap(a, b, sil) / (b - a) >= PAUSE_SHARE else "other"
        removed.append({"id": _id("r", a), "src": [round(a, 3), round(b, 3)], "at": round(src_to_out(a, cuts), 2),
                        "dur": round(b - a, 2), "kind": kind})
    kept = []
    protect = sorted(protect)
    for s_a, s_b in sil:
        start, end = s_a + padding, s_b - padding
        if s_b >= duration - 0.05:
            end = min(end, duration - 0.3)   # keep the tail, same as suggest-cuts
        if start < 0.05:
            continue                          # the very first frames stay: the hook starts there
        for p, q in _subtract(start, end, [(x - padding, y + padding) for x, y in protect]):
            for x, y in _subtract(p, q, cuts):
                if y - x >= TIGHT_MIN:
                    kept.append({"id": _id("k", x), "src": [round(x, 3), round(y, 3)],
                                 "start": round(src_to_out(x, cuts), 2), "dur": round(y - x, 2)})
    kept.sort(key=lambda k: k["src"][0])
    pause_cuts = [r for r in removed if r["kind"] == "pause"]
    airier = sum(r["dur"] if r["dur"] - 2 * AIR_EXTRA < MIN_CUT else 2 * AIR_EXTRA for r in pause_cuts)
    out_dur = duration - sum(b - a for a, b in cuts)
    return {"version": 1, "cuts_key": cuts_key(plan_cuts), "duration": round(out_dur, 2),
            "removed": removed, "kept": kept,
            "estimate": {"airier": round(airier, 1), "tighter": round(sum(k["dur"] for k in kept), 1)},
            "rules": {"tight_min": TIGHT_MIN, "air_extra": AIR_EXTRA, "min_cut": MIN_CUT}}


def clean_choice(choice: dict[str, Any] | None) -> dict[str, Any]:
    choice = choice or {}
    pace = choice.get("pace", "keep")
    if pace not in PACES:
        raise PauseError(f"Невідомий темп «{pace}»: можна {', '.join(PACES)}")
    ids = lambda k: sorted({str(x) for x in (choice.get(k) or []) if isinstance(x, str)})
    return {"pace": pace, "restore": ids("restore"), "remove": ids("remove")}


def apply(plan: dict[str, Any], data: dict[str, Any], choice: dict[str, Any], duration: float,
          protect: list[tuple[float, float]]) -> tuple[dict[str, Any], list[str]]:
    """New plan with the person's pause choice applied; returns (plan, notes in Ukrainian)."""
    choice = clean_choice(choice)
    if data.get("cuts_key") != cuts_key(plan.get("cuts", [])):
        raise PauseError("Дані пауз зроблені для іншого набору склейок. Спершу запусти pause-data для поточного плану "
                         "й онови state/pauses_list на сторінці.")
    removed = {r["id"]: r for r in data.get("removed", [])}
    kept = {k["id"]: k for k in data.get("kept", [])}
    for i in choice["restore"]:
        if i not in removed:
            raise PauseError(f"Склейки {i} немає в поточній версії")
        if removed[i]["kind"] != "pause":
            raise PauseError(f"Склейка {i} — не пауза (дубль чи запинка): повертається лише через субтитри в чаті")
    for i in choice["remove"]:
        if i not in kept:
            raise PauseError(f"Паузи {i} немає в поточній версії")
    old = _cuts(plan.get("cuts", []))
    new: list[tuple[float, float]] = []
    notes: list[str] = []
    for r in data.get("removed", []):
        a, b = r["src"]
        if r["id"] in choice["restore"]:
            notes.append(f"повернуто паузу {r['dur']:.2f} с на {r['at']:.1f} с")
            continue
        if choice["pace"] == "airier" and r["kind"] == "pause":
            if b - a - 2 * AIR_EXTRA < MIN_CUT:
                notes.append(f"пауза {r['dur']:.2f} с на {r['at']:.1f} с повернута повністю (більше повітря)")
                continue
            a, b = a + AIR_EXTRA, b - AIR_EXTRA
        new.append((a, b))
    for k in data.get("kept", []):
        if k["id"] in choice["remove"] or choice["pace"] == "tighter":
            new.append(tuple(k["src"]))
            notes.append(f"вирізано паузу {k['dur']:.2f} с на {k['start']:.1f} с")
    new.sort()
    merged: list[tuple[float, float]] = []
    for a, b in new:
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    for a, b in merged:
        for p, q in protect:
            if a < q and p < b:
                raise PauseError(f"Склейка {a:.2f}–{b:.2f} с зачепила б фразу {p:.2f}–{q:.2f} с: різати посеред фрази не можна")
    if sum(b - a for a, b in merged) >= duration - 0.5:
        raise PauseError("Після такої зміни від ролика майже нічого не лишиться")
    out = json.loads(json.dumps(plan))
    out["cuts"] = [{"start": round(a, 3), "end": round(b, 3)} for a, b in merged]
    new_points = [src_to_out(a, merged) for a, _ in merged]
    for key in TIMED_LISTS:
        for item in out.get(key) or []:
            if not isinstance(item, dict):
                continue
            for field in ("start", "end", "at"):
                if isinstance(item.get(field), (int, float)):
                    item[field] = round(src_to_out(out_to_src(float(item[field]), old, duration), merged), 3)
            if isinstance(item.get("start"), float) and isinstance(item.get("end"), float) and item["end"] - item["start"] < 0.3:
                notes.append(f"УВАГА: {key} на {item['start']:.1f} с майже зник (пауза під ним вирізана) — перевір план")
            if key == "transitions" and isinstance(item.get("at"), float) \
                    and not any(abs(item["at"] - p) <= 0.35 for p in new_points):
                notes.append(f"УВАГА: перехід на {item['at']:.1f} с лишився без склейки — прибери його з плану або перенеси")
    before = duration - sum(b - a for a, b in old)
    after = duration - sum(b - a for a, b in merged)
    notes.insert(0, f"тривалість {before:.1f} с → {after:.1f} с ({after - before:+.1f} с); "
                    f"темп: {dict(keep='як зараз', airier='більше повітря', tighter='щільніше')[choice['pace']]}")
    return out, notes
