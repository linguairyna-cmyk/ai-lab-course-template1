#!/usr/bin/env python3
"""Video language: one saved setting, used for transcription and font checks.

The language of the participant's videos is a two-letter code (uk, en, pl...) or "auto"
(several languages). It is saved once in the private profile, `.user-profile/profile.json`
field `video_language`, and every command that needs it reads it from there unless the
command gets `--language` explicitly. The VIDEO_LANGUAGE environment variable overrides
the profile for one session.

Font check: a font "supports" a language only when it draws every letter of that
language's alphabet (upper and lower case) plus the sample line. Coverage is read from
fontconfig (`fc-list ... %{charset}`), so no font is rendered and nothing is downloaded.

The language samples and the idea of one saved video language follow the MIT-licensed
AI CAMP video-edit kit (scripts/lib/lang.mjs); see VIDEO-EDITING-TOOLKIT/THIRD-PARTY-NOTICES.md.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
PROFILE_PATH = REPO_ROOT / ".user-profile" / "profile.json"

# Lower-case letters each language needs beyond what the sample shows. Upper case is derived.
ALPHABETS: dict[str, str] = {
    "uk": "абвгґдеєжзиіїйклмнопрстуфхцчшщьюя'",
    "ru": "абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
    "be": "абвгдеёжзійклмнопрстуўфхцчшыьэюя'",
    "bg": "абвгдежзийклмнопрстуфхцчшщъьюя",
    "sr": "абвгдђежзијклљмнњопрстћуфхцчџш",
    "kk": "аәбвгғдеёжзийкқлмнңоөпрстуұүфхһцчшщъыіьэюя",
    "en": "abcdefghijklmnopqrstuvwxyz",
    "de": "abcdefghijklmnopqrstuvwxyzäöüß",
    "pl": "aąbcćdeęfghijklłmnńoóprsśtuwyzźż",
    "cs": "aábcčdďeéěfghiíjklmnňoópqrřsštťuúůvwxyýzž",
    "sk": "aáäbcčdďeéfghiíjklĺľmnňoóôpqrŕsštťuúvwxyýzž",
    "es": "abcdefghijklmnñopqrstuvwxyzáéíóúü¿¡",
    "fr": "abcdefghijklmnopqrstuvwxyzàâæçéèêëîïôœùûüÿ",
    "it": "abcdefghijklmnopqrstuvwxyzàèéìíîòóùú",
    "pt": "abcdefghijklmnopqrstuvwxyzáâãàçéêíóôõú",
    "tr": "abcçdefgğhıijklmnoöprsştuüvyz",
    "ro": "aăâbcdefghiîjklmnopqrsștțuvwxyz",
    "lt": "aąbcčdeęėfghiįyjklmnoprsštuųūvzž",
    "lv": "aābcčdeēfgģhiījkķlļmnņoprsštuūvzž",
    "hu": "aábcdeéfghiíjklmnoóöőpqrstuúüűvwxyz",
}

# One readable line with the "hard" letters of each language, for previews.
SAMPLES: dict[str, str] = {
    "uk": "Ґанок, їжак і єнот", "ru": "Съешь ещё этих мягких булок", "be": "Беларуская мова: ў, і, ё",
    "bg": "Щастливо, юнако", "sr": "Ђак, ћерка, џеп", "kk": "Қазақ тілі: әңгіме, өнер",
    "en": "The quick brown fox jumps", "de": "Grüße aus München", "pl": "Zażółć gęślą jaźń",
    "es": "¿Qué tal? Año nuevo", "fr": "Ça va très bien", "it": "Perché no? Così è", "pt": "Não há ação",
    "tr": "Çok güzel, şişe ğ ı", "cs": "Příliš žluťoučký kůň", "ro": "Știință și țară",
}

CODE_RE = re.compile(r"^[a-z]{2}$")


class VideoLanguageError(ValueError):
    pass


def normalize(code: str | None) -> str:
    """'' for unknown, 'auto' for several languages, otherwise a two-letter code."""
    value = (code or "").strip().lower()
    if not value:
        return ""
    if value == "auto" or CODE_RE.match(value):
        return value
    raise VideoLanguageError(f"Video language must be a two-letter code (uk, en, pl...) or 'auto', got {code!r}")


def profile_language(profile_path: Path = PROFILE_PATH) -> str:
    try:
        data = json.loads(profile_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    return normalize(str(data.get("video_language") or ""))


def resolve(explicit: str | None = None, profile_path: Path = PROFILE_PATH) -> tuple[str, str]:
    """Return (language, source). language is '' or 'auto' when Whisper should detect it."""
    if normalize(explicit):
        return normalize(explicit), "--language"
    env = normalize(os.environ.get("VIDEO_LANGUAGE"))
    if env:
        return env, "VIDEO_LANGUAGE"
    saved = profile_language(profile_path)
    if saved:
        return saved, "profile"
    return "", "auto-detect"


def whisper_language(language: str) -> str | None:
    """faster-whisper takes None for auto-detection."""
    return None if language in {"", "auto"} else language


def sample_for(language: str) -> str:
    return SAMPLES.get(language, SAMPLES["en"])


def required_chars(language: str) -> str:
    """Every letter the font must draw: the alphabet in both cases plus the sample line."""
    base = ALPHABETS.get(language, ALPHABETS["en"]) + sample_for(language)
    chars = set()
    for ch in base:
        if ch.isspace():
            continue
        chars.add(ch)
        chars.update(ch.upper())   # "ß".upper() is "SS": both letters are then required
    return "".join(sorted(chars))


def parse_charset(text: str) -> list[tuple[int, int]]:
    ranges = []
    for part in text.split():
        a, _, b = part.partition("-")
        try:
            ranges.append((int(a, 16), int(b or a, 16)))
        except ValueError:
            continue
    return ranges


def font_charset(family: str) -> list[tuple[int, int]] | None:
    """Union of code points over every installed face of this family, or None if not installed."""
    try:
        result = subprocess.run(["fc-list", family, "--format", "%{family}|%{charset}\n"],
                                capture_output=True, text=True, check=False)
    except FileNotFoundError as exc:
        raise VideoLanguageError("fontconfig (fc-list) is not installed") from exc
    ranges: list[tuple[int, int]] = []
    found = False
    for line in result.stdout.splitlines():
        names, _, charset = line.partition("|")
        if family.casefold() not in {n.strip().casefold() for n in names.split(",")}:
            continue
        found = True
        ranges += parse_charset(charset)
    return ranges if found else None


def missing_chars(chars: str, ranges: list[tuple[int, int]]) -> str:
    return "".join(ch for ch in chars if not any(a <= ord(ch) <= b for a, b in ranges))


def check_font(family: str, language: str) -> dict[str, Any]:
    if language in {"", "auto"}:
        raise VideoLanguageError("Font check needs one video language. Save it in the profile or pass --language")
    ranges = font_charset(family)
    if ranges is None:
        return {"font": family, "language": language, "status": "FAIL", "installed": False, "missing": "",
                "message": f"Шрифт «{family}» не встановлено в цій сесії"}
    missing = missing_chars(required_chars(language), ranges)
    status = "PASS" if not missing else "FAIL"
    message = (f"Шрифт «{family}» має всі літери мови {language}" if not missing
               else f"Шрифт «{family}» не малює літери мови {language}: {' '.join(missing)}")
    return {"font": family, "language": language, "status": status, "installed": True, "missing": missing,
            "message": message}
