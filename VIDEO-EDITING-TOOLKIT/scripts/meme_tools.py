"""Deterministic helpers for meme/GIF search: query normalisation, EN/UK emotion
expansion and explainable ranking. No network access and no LLM calls: semantic
judgement stays with Claude in the chat; this module only does repeatable work."""
from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path
from typing import Any

from media_errors import E_INPUT_NOT_FOUND, E_SCHEMA, MediaError

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_TAXONOMY = ROOT / "config" / "meme-emotions.json"
MAX_QUERY_CHARS = 50  # common provider limit (GIPHY documents 50 chars for q)
DEFAULT_MAX_VARIANTS = 3
_CYRILLIC = re.compile(r"[Ѐ-ӿ]")
_LATIN = re.compile(r"[A-Za-z]")
_TOKEN_SPLIT = re.compile(r"[^\w]+", re.UNICODE)

# Ranking weights. Components are each in [0, 1]; the score is their weighted sum.
WEIGHTS = {
    "relevance": 0.45,
    "provider_rank": 0.20,
    "preview": 0.10,
    "aspect": 0.10,
    "attribution": 0.10,
    "size": 0.05,
}


def load_taxonomy(path: Path | None = None) -> dict[str, Any]:
    path = path or DEFAULT_TAXONOMY
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise MediaError(E_INPUT_NOT_FOUND, f"Emotion taxonomy not found: {path.name}") from exc
    except json.JSONDecodeError as exc:
        raise MediaError(E_SCHEMA, f"Invalid emotion taxonomy JSON: {exc}") from exc
    emotions = data.get("emotions")
    if data.get("version") != 1 or not isinstance(emotions, dict) or not emotions:
        raise MediaError(E_SCHEMA, "Emotion taxonomy must have version 1 and a non-empty 'emotions' object")
    for name, entry in emotions.items():
        for key in ("en", "uk", "triggers"):
            values = entry.get(key)
            if not isinstance(values, list) or not values or not all(isinstance(v, str) and v.strip() for v in values):
                raise MediaError(E_SCHEMA, f"Emotion '{name}' needs a non-empty '{key}' list of strings")
    return data


def normalize_query(text: str) -> str:
    """NFKC, collapse whitespace, trim. Case is kept: it is what the user typed."""
    if not isinstance(text, str):
        raise MediaError(E_SCHEMA, "Query must be text")
    value = " ".join(unicodedata.normalize("NFKC", text).split())
    if not value:
        raise MediaError(E_SCHEMA, "Query is empty")
    if len(value) > MAX_QUERY_CHARS:
        raise MediaError(E_SCHEMA, f"Query is longer than {MAX_QUERY_CHARS} characters; shorten it")
    return value


def tokens(text: str) -> list[str]:
    folded = unicodedata.normalize("NFKC", text).casefold().replace("’", "'").replace("ʼ", "'")
    folded = folded.replace("'", "")
    return [t for t in _TOKEN_SPLIT.split(folded) if t and t != "_"]


def detect_lang(text: str) -> str:
    """'uk' when the text contains Cyrillic letters and no more Latin than Cyrillic; else 'en'."""
    cyrillic = len(_CYRILLIC.findall(text))
    latin = len(_LATIN.findall(text))
    return "uk" if cyrillic and cyrillic >= latin else "en"


def _contains_sequence(haystack: list[str], needle: list[str]) -> int:
    """Index of the first whole-token occurrence of needle in haystack, or -1."""
    if not needle:
        return -1
    for index in range(len(haystack) - len(needle) + 1):
        if haystack[index:index + len(needle)] == needle:
            return index
    return -1


def detect_emotions(text: str, taxonomy: dict[str, Any]) -> list[str]:
    """Emotions whose trigger words/phrases occur as whole tokens, ordered by first position."""
    text_tokens = tokens(text)
    found: list[tuple[int, str]] = []
    for name, entry in taxonomy["emotions"].items():
        positions = [_contains_sequence(text_tokens, tokens(t)) for t in entry["triggers"]]
        positions = [p for p in positions if p >= 0]
        if positions:
            found.append((min(positions), name))
    return [name for _, name in sorted(found)]


def expand_queries(text: str, *, emotion: str | None = None, lang: str | None = None,
                   max_variants: int = DEFAULT_MAX_VARIANTS,
                   taxonomy: dict[str, Any] | None = None) -> dict[str, Any]:
    """Build ordered, de-duplicated search variants. The user's own words are always first."""
    taxonomy = taxonomy or load_taxonomy()
    if not isinstance(max_variants, int) or not 1 <= max_variants <= 10:
        raise MediaError(E_SCHEMA, "max_variants must be between 1 and 10")
    query = normalize_query(text)
    detected_lang = detect_lang(query)
    if lang is not None and lang not in {"en", "uk"}:
        raise MediaError(E_SCHEMA, "lang must be 'en' or 'uk'")
    if emotion is not None:
        if emotion not in taxonomy["emotions"]:
            known = ", ".join(sorted(taxonomy["emotions"]))
            raise MediaError(E_SCHEMA, f"Unknown emotion '{emotion}'. Known: {known}")
        emotions = [emotion]
        emotion_source = "explicit"
    else:
        emotions = detect_emotions(query, taxonomy)
        emotion_source = "detected" if emotions else "none"

    variants: list[dict[str, str]] = []
    seen: set[str] = set()

    def add(value: str, value_lang: str, source: str) -> None:
        key = " ".join(tokens(value))
        if key and key not in seen:
            seen.add(key)
            variants.append({"query": value, "lang": value_lang, "source": source})

    add(query, lang or detected_lang, "user")
    for name in emotions:
        entry = taxonomy["emotions"][name]
        # Reaction GIF catalogues are mostly tagged in English, so English variants come first.
        for en_value, uk_value in _zip_longest(entry["en"], entry["uk"]):
            if en_value:
                add(en_value, "en", f"taxonomy:{name}")
            if uk_value:
                add(uk_value, "uk", f"taxonomy:{name}")
    return {
        "text": query,
        "lang": lang or detected_lang,
        "emotions": emotions,
        "emotion_source": emotion_source,
        "variants": variants[:max_variants],
        "variants_available": len(variants),
    }


def _zip_longest(a: list[str], b: list[str]) -> list[tuple[str | None, str | None]]:
    length = max(len(a), len(b))
    return [(a[i] if i < len(a) else None, b[i] if i < len(b) else None) for i in range(length)]


def _relevance(result: dict[str, Any], variants: list[dict[str, str]]) -> float:
    title_tokens = set(tokens(" ".join(str(result.get(k) or "") for k in ("title", "slug"))))
    best = 0.0
    for variant in variants:
        variant_tokens = set(tokens(variant["query"]))
        if not variant_tokens:
            continue
        weight = 1.0 if variant["source"] == "user" else 0.8
        best = max(best, weight * len(variant_tokens & title_tokens) / len(variant_tokens))
    return best


def _aspect(result: dict[str, Any]) -> float:
    media = result.get("media") or result.get("preview") or {}
    width, height = media.get("width"), media.get("height")
    if not isinstance(width, int) or not isinstance(height, int) or width <= 0 or height <= 0:
        return 0.0
    ratio = width / height
    if 0.5 <= ratio <= 2.0:
        return 1.0
    distance = (0.5 / ratio) if ratio < 0.5 else (ratio / 2.0)
    return max(0.0, 1.0 - (distance - 1.0))


def _size(result: dict[str, Any]) -> float:
    size = (result.get("media") or {}).get("size_bytes")
    if not isinstance(size, int) or size <= 0:
        return 0.5
    if size <= 8 * 1024 * 1024:
        return 1.0
    if size <= 20 * 1024 * 1024:
        return 0.5
    return 0.0


def score_components(result: dict[str, Any], variants: list[dict[str, str]], total: int) -> dict[str, float]:
    position = int(result.get("provider_position", 0))
    return {
        "relevance": round(_relevance(result, variants), 4),
        "provider_rank": round(1.0 - (position / max(total, 1)), 4),
        "preview": 1.0 if (result.get("preview") or {}).get("url") else 0.0,
        "aspect": round(_aspect(result), 4),
        "attribution": 1.0 if result.get("attribution") and result.get("source_page_url") else 0.0,
        "size": _size(result),
    }


def rank_results(results: list[dict[str, Any]], variants: list[dict[str, str]], *,
                 reorder: bool = True) -> list[dict[str, Any]]:
    """Attach score components and rank deterministically.

    reorder=False keeps the provider's order (required by providers whose terms forbid
    reordering); scores are still attached for explanation only.
    """
    total = max((int(r.get("provider_position", 0)) for r in results), default=0) + 1
    ranked = []
    for result in results:
        item = dict(result)
        components = score_components(item, variants, total)
        item["score_components"] = components
        item["score"] = round(sum(WEIGHTS[k] * v for k, v in components.items()), 4)
        ranked.append(item)
    if reorder:
        ranked.sort(key=lambda r: (-r["score"], int(r.get("provider_position", 0)),
                                   str(r.get("provider")), str(r.get("provider_asset_id"))))
    else:
        ranked.sort(key=lambda r: (int(r.get("variant_index", 0)), int(r.get("provider_position", 0))))
    for rank, item in enumerate(ranked, start=1):
        item["rank"] = rank
    return ranked
