#!/usr/bin/env python3
"""Small FFmpeg-based editing toolkit for Claude Code cloud sessions."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import drive_fetch  # noqa: E402  (stdlib-only Google Drive link downloader)

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = ROOT / "config" / "default-style.json"
PREVIEW_SIZE = (540, 960)  # render --preview: half of the 1080x1920 canvas


class ToolkitError(RuntimeError):
    pass


class CodedToolkitError(ToolkitError):
    """ToolkitError with a stable code; printed as 'ERROR: [CODE] message'."""

    def __init__(self, code: str, message: str):
        super().__init__(f"[{code}] {message}")
        self.code = code


def _media_module(name: str):
    """Lazily import a Meme & GIF Studio module so plain V1 jobs never depend on it."""
    import importlib
    scripts_dir = str(Path(__file__).resolve().parent)
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    return importlib.import_module(name)


def _media_errors_as_toolkit_errors(func):
    def wrapper(*args, **kwargs):
        errors = _media_module("media_errors")
        try:
            return func(*args, **kwargs)
        except errors.MediaError as exc:
            raise CodedToolkitError(exc.code, exc.message) from exc
    wrapper.__name__ = func.__name__
    wrapper.__doc__ = func.__doc__
    return wrapper


def load_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ToolkitError(f"File not found: {path}") from exc
    except json.JSONDecodeError as exc:
        raise ToolkitError(f"Invalid JSON in {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ToolkitError(f"Expected a JSON object in {path}")
    return data


def write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def require_tool(name: str) -> str:
    resolved = shutil.which(name)
    if not resolved:
        raise ToolkitError(f"Required tool '{name}' is not installed. Run scripts/setup_cloud_environment.sh first.")
    return resolved


def run(command: list[str], *, capture: bool = False) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            command,
            check=True,
            text=True,
            stdout=subprocess.PIPE if capture else None,
            stderr=subprocess.PIPE if capture else None,
        )
    except subprocess.CalledProcessError as exc:
        details = (exc.stderr or exc.stdout or "").strip()
        raise ToolkitError(f"Command failed ({exc.returncode}): {' '.join(command)}\n{details[-4000:]}") from exc


def probe_video(path: Path, *, allow_audio_only: bool = False) -> dict[str, Any]:
    """ffprobe summary. allow_audio_only=True accepts a voiceover file without a picture
    (only transcribe, approve and assemble-voiceover use it; render still needs video)."""
    require_tool("ffprobe")
    if not path.is_file():
        raise ToolkitError(f"Input file does not exist: {path}")
    result = run([
        "ffprobe", "-v", "error", "-show_entries",
        "format=duration,format_name,size:stream=index,codec_type,codec_name,width,height,pix_fmt,r_frame_rate,avg_frame_rate,sample_rate,channels",
        "-of", "json", str(path)
    ], capture=True)
    try:
        data = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise ToolkitError("ffprobe returned invalid JSON") from exc
    streams = data.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if not video and not (allow_audio_only and audio):
        raise ToolkitError("The input file does not contain a video stream")
    duration = float(data.get("format", {}).get("duration") or 0)
    if duration <= 0:
        raise ToolkitError("Could not determine a valid video duration")
    return {
        "file": str(path),
        "duration_seconds": round(duration, 3),
        "size_bytes": int(data.get("format", {}).get("size") or path.stat().st_size),
        "container": data.get("format", {}).get("format_name"),
        "video": video,
        "audio": audio,
        "has_audio": audio is not None,
    }


def command_inspect(args: argparse.Namespace) -> None:
    info = probe_video(Path(args.input).expanduser().resolve())
    if args.output:
        write_json(Path(args.output), info)
    print(json.dumps(info, ensure_ascii=False, indent=2))


TRANSCRIBE_MODELS = ["tiny", "base", "small", "medium", "large-v3-turbo"]
DEFAULT_MODEL = "large-v3-turbo"   # most accurate for Ukrainian; ~1.6 GB, cached after the first run
FALLBACK_MODEL = "small"


SAMPLE_RATE = 16000
REGION_SILENCE_MS = 500    # speech regions are split at pauses of at least this length
REGION_PAD_MS = 200


class _Seg:
    """A Whisper segment moved by `offset` seconds (same fields the transcript code reads)."""

    def __init__(self, segment: Any, offset: float) -> None:
        self.start, self.end, self.text = segment.start + offset, segment.end + offset, segment.text
        self.words = [type("W", (), {"start": None if w.start is None else w.start + offset,
                                      "end": None if w.end is None else w.end + offset,
                                      "word": w.word, "probability": w.probability})()
                      for w in (segment.words or [])]


def transcribe_regions(model: Any, audio: Any, regions: list[dict[str, int]], options: dict[str, Any],
                       sample_rate: int = SAMPLE_RATE) -> tuple[list[Any], Any]:
    """Transcribe each speech region on its own, without the previous text as context.

    One pass over the whole file lets Whisper drop a sentence it has just written: identical retakes
    ("the same phrase said three times") came back as one. Region by region every take is kept.
    The language found in the first region is used for the rest when none was given."""
    opts = {**options, "vad_filter": False, "condition_on_previous_text": False}
    segments: list[Any] = []
    info = None
    for region in regions:
        offset = region["start"] / sample_rate
        found, region_info = model.transcribe(audio[region["start"]:region["end"]], **opts)
        if info is None:
            info = region_info
            if not opts.get("language"):
                opts["language"] = region_info.language
        segments.extend(_Seg(seg, offset) for seg in found)
    return segments, info


def speech_regions(audio: Any) -> list[dict[str, int]]:
    from faster_whisper.vad import VadOptions, get_speech_timestamps
    return get_speech_timestamps(audio, VadOptions(min_silence_duration_ms=REGION_SILENCE_MS, speech_pad_ms=REGION_PAD_MS))


def command_transcribe(args: argparse.Namespace) -> None:
    source = Path(args.input).expanduser().resolve()
    info = probe_video(source, allow_audio_only=True)
    if not info["has_audio"]:
        raise ToolkitError("The input file has no audio stream to transcribe")
    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:
        raise ToolkitError("faster-whisper is not installed. Run scripts/setup_cloud_environment.sh") from exc

    import video_language  # local module; kept lazy so the toolkit's other commands never depend on it
    try:
        language, language_source = video_language.resolve(args.language)
    except video_language.VideoLanguageError as exc:
        raise ToolkitError(str(exc)) from exc
    print(f"Video language: {language or 'auto'} ({language_source})")
    glossary = load_glossary(Path(args.glossary).expanduser().resolve()) if args.glossary else {"terms": [], "replacements": []}
    model_name = args.model
    try:
        model = WhisperModel(model_name, device="cpu", compute_type="int8")
    except Exception as exc:  # download blocked, disk full, corrupt cache...
        if model_name == FALLBACK_MODEL:
            raise ToolkitError(f"Speech model {model_name} could not be loaded: {exc}") from exc
        print(f"WARNING: speech model {model_name} could not be loaded ({exc.__class__.__name__}); "
              f"falling back to {FALLBACK_MODEL} (less accurate: check the subtitles carefully).", file=sys.stderr)
        model_name = FALLBACK_MODEL
        model = WhisperModel(model_name, device="cpu", compute_type="int8")
    options: dict[str, Any] = {
        "language": video_language.whisper_language(language),
        "word_timestamps": True,
        "vad_filter": True,
        "beam_size": 5,
    }
    prompt = glossary_prompt(glossary)
    if prompt:
        options["initial_prompt"] = prompt
        options["hotwords"] = prompt
    def run(opts: dict[str, Any]) -> tuple[Any, Any]:
        regions = None
        if not getattr(args, "whole_file", False):
            try:
                from faster_whisper import decode_audio
                audio = decode_audio(str(source), sampling_rate=SAMPLE_RATE)
                regions = speech_regions(audio)
            except ImportError:   # very old faster-whisper: one pass as before
                regions = None
        if regions is None:
            return model.transcribe(str(source), **opts)
        if not regions:   # no speech found: keep the detected language from a normal pass
            return model.transcribe(str(source), **opts)
        return transcribe_regions(model, audio, regions, opts)
    try:
        segments, language_info = run(options)
    except TypeError:
        # Older faster-whisper without hotwords support: keep the glossary as initial_prompt only.
        options.pop("hotwords", None)
        segments, language_info = run(options)
    output_segments = []
    for segment in segments:
        words = []
        for word in (segment.words or []):
            if word.start is None or word.end is None:
                continue
            words.append({
                "start": round(float(word.start), 3),
                "end": round(float(word.end), 3),
                "text": word.word,
                "probability": round(float(word.probability), 4) if word.probability is not None else None,
            })
        output_segments.append({
            "start": round(float(segment.start), 3),
            "end": round(float(segment.end), 3),
            "text": segment.text.strip(),
            "words": words,
        })
    output_segments = tighten_segments(output_segments, split_gap=getattr(args, "split_gap", 0.35))
    result = {
        "source_file": source.name,
        "source_sha256": sha256(source),
        "duration_seconds": info["duration_seconds"],
        "language": language_info.language,
        "language_probability": round(float(language_info.language_probability), 4),
        "model": model_name,
        "requested_language": language or "auto",
        "requested_language_source": language_source,
        "segments": output_segments,
        "glossary_terms": glossary["terms"],
        "transcription": "whole file" if getattr(args, "whole_file", False) else "speech region by region",
        "note": "Machine transcript only. Review and approve the full subtitle text before rendering.",
    }
    review = build_review(result, glossary, args.uncertain_threshold)
    result["review"] = review
    write_json(Path(args.output), result)
    review_path = Path(args.review) if args.review else Path(args.output).with_suffix(".review.md")
    review_path.parent.mkdir(parents=True, exist_ok=True)
    review_path.write_text(review_markdown(review), encoding="utf-8")
    print(f"Transcript saved: {args.output}")
    print(f"Review table for the chat: {review_path}")
    print(f"Detected language: {result['language']} ({result['language_probability']:.0%})")
    print(f"Segments: {len(output_segments)}; uncertain words: {len(review['uncertain'])}; glossary fixes: {len(review['glossary_fixes'])}")


def command_review(args: argparse.Namespace) -> None:
    transcript = load_json(Path(args.transcript).expanduser().resolve())
    glossary = load_glossary(Path(args.glossary).expanduser().resolve()) if args.glossary else {"terms": [], "replacements": []}
    review = build_review(transcript, glossary, args.uncertain_threshold)
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(review_markdown(review), encoding="utf-8")
    print(f"Review table for the chat: {out}")
    print(f"Uncertain words: {len(review['uncertain'])}; glossary fixes: {len(review['glossary_fixes'])}")


# ---------------------------------------------------------------------------
# Glossary (hotwords) and uncertain-word marking
# ---------------------------------------------------------------------------

def load_glossary(path: Path) -> dict[str, Any]:
    """Read a plain-text glossary.

    One entry per line. `Term` — a word or name that must be recognised correctly.
    `wrong variant -> Term` — a known mis-recognition that is replaced automatically
    (the replacement is always listed in the review so the user sees it). `#` starts a comment.
    """
    if not path.is_file():
        raise ToolkitError(f"Glossary file not found: {path}")
    terms: list[str] = []
    replacements: list[tuple[str, str]] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        if "->" in line:
            wrong, right = (part.strip() for part in line.split("->", 1))
            if not wrong or not right:
                raise ToolkitError(f"Invalid glossary line: {raw!r}")
            replacements.append((wrong, right))
            if right not in terms:
                terms.append(right)
        elif line not in terms:
            terms.append(line)
    return {"terms": terms, "replacements": replacements}


def glossary_prompt(glossary: dict[str, Any]) -> str:
    return ", ".join(glossary.get("terms", []))[:800]


def _norm_word(text: str) -> str:
    return re.sub(r"[^\w'’-]+", "", text.casefold())


def apply_glossary(text: str, glossary: dict[str, Any]) -> tuple[str, list[dict[str, str]]]:
    fixes = []
    for wrong, right in glossary.get("replacements", []):
        pattern = re.compile(r"(?<!\w)" + re.escape(wrong) + r"(?!\w)", re.IGNORECASE)
        if pattern.search(text):
            text = pattern.sub(right, text)
            fixes.append({"from": wrong, "to": right})
    return text, fixes


def build_review(transcript: dict[str, Any], glossary: dict[str, Any], threshold: float = 0.6) -> dict[str, Any]:
    """Mark low-confidence words with [brackets] and apply glossary replacements.

    Words that exactly match a glossary term are not marked: the user has confirmed their spelling.
    Nothing is rewritten except explicit glossary replacements, which are listed separately.
    """
    if not 0 < threshold < 1:
        raise ToolkitError("uncertain threshold must be between 0 and 1")
    known = {_norm_word(t) for term in glossary.get("terms", []) for t in term.split()}
    rows, uncertain, all_fixes = [], [], []
    for index, segment in enumerate(transcript.get("segments", []), start=1):
        words = segment.get("words") or []
        if words:
            pieces = []
            for word in words:
                text = str(word.get("text", ""))
                core = text.strip()
                probability = word.get("probability")
                low = probability is not None and float(probability) < threshold
                if low and core and _norm_word(core) not in known:
                    lead = text[: len(text) - len(text.lstrip())]
                    pieces.append(f"{lead}[{core}]")
                    uncertain.append({"segment": index, "time": float(word.get("start", segment.get("start", 0))),
                                      "word": core, "probability": round(float(probability), 2)})
                else:
                    pieces.append(text)
            text = "".join(pieces).strip()
        else:
            text = str(segment.get("text", "")).strip()
        text, fixes = apply_glossary(text, glossary)
        for fix in fixes:
            all_fixes.append({"segment": index, **fix})
        rows.append({"index": index, "start": float(segment["start"]), "end": float(segment["end"]), "text": text})
    return {"threshold": threshold, "rows": rows, "uncertain": uncertain, "glossary_fixes": all_fixes}


def fmt_time(seconds: float) -> str:
    minutes, secs = divmod(max(0.0, float(seconds)), 60)
    return f"{int(minutes)}:{secs:04.1f}"


def review_markdown(review: dict[str, Any]) -> str:
    lines = [
        "# Чернетка субтитрів для перевірки",
        "",
        f"Машинне розпізнавання. Слова [у квадратних дужках] розпізнані невпевнено (ймовірність < {review['threshold']:.0%}) — перевір їх.",
        "Текст не перекладено й не переписано. Рендер можливий лише після явного погодження цієї версії.",
        "",
        "| # | Час | Текст |",
        "|---|---|---|",
    ]
    for row in review["rows"]:
        text = row["text"].replace("|", "\\|")
        lines.append(f"| {row['index']} | {fmt_time(row['start'])}–{fmt_time(row['end'])} | {text} |")
    lines += ["", "## Сумнівні слова", ""]
    if review["uncertain"]:
        for item in review["uncertain"]:
            lines.append(f"- {fmt_time(item['time'])} (рядок {item['segment']}): [{item['word']}] — {item['probability']:.0%}")
    else:
        lines.append("- Немає слів нижче порогу. Усе одно перевір імена, терміни й числа.")
    lines += ["", "## Виправлено за словником", ""]
    if review["glossary_fixes"]:
        for fix in review["glossary_fixes"]:
            lines.append(f"- рядок {fix['segment']}: «{fix['from']}» → «{fix['to']}»")
    else:
        lines.append("- Немає.")
    return "\n".join(lines) + "\n"


def validate_subtitle_data(data: dict[str, Any]) -> None:
    if data.get("version") != 1:
        raise ToolkitError("approved_subtitles.json must have version: 1")
    segments = data.get("segments")
    if not isinstance(segments, list):
        raise ToolkitError("approved_subtitles.json must contain a 'segments' array")
    previous_start = -1.0
    for index, segment in enumerate(segments, start=1):
        if not isinstance(segment, dict):
            raise ToolkitError(f"Subtitle segment {index} must be an object")
        start, end = segment.get("start"), segment.get("end")
        if not isinstance(start, (int, float)) or not isinstance(end, (int, float)) or start < 0 or end <= start:
            raise ToolkitError(f"Subtitle segment {index} has invalid start/end times")
        if start < previous_start:
            raise ToolkitError("Subtitle segments must be ordered by start time")
        previous_start = float(start)
        parts = segment.get("parts")
        if parts is None:
            if not isinstance(segment.get("text"), str) or not segment["text"].strip():
                raise ToolkitError(f"Subtitle segment {index} needs text or parts")
        else:
            if "text" in segment:
                raise ToolkitError(f"Subtitle segment {index} must use either text or parts, not both")
            if not isinstance(parts, list) or not parts:
                raise ToolkitError(f"Subtitle segment {index} parts must be a non-empty array")
            for part in parts:
                if not isinstance(part, dict) or not isinstance(part.get("text"), str):
                    raise ToolkitError(f"Subtitle segment {index} contains an invalid part")
                if part.get("style", "normal") not in {"normal", "gold", "script", "gold_script"}:
                    raise ToolkitError(f"Subtitle segment {index} has an unsupported part style")


def command_approve(args: argparse.Namespace) -> None:
    if not args.confirm_user_approval:
        raise ToolkitError("Refusing to save approval without --confirm-user-approval after explicit user approval in the calling interface")
    source = Path(args.source).expanduser().resolve()
    source_info = probe_video(source, allow_audio_only=True)
    approval_source = getattr(args, "approval_source", "claude_code_chat")
    approval_bases = {
        "claude_code_chat": "explicit_user_decision_in_current_Claude_Code_chat",
        "video_studio_ui": "explicit_user_decision_in_AI_LAB_Video_Studio_UI",
    }
    if approval_source not in approval_bases:
        raise ToolkitError(f"Unsupported approval source: {approval_source}")
    record: dict[str, Any] = {
        "version": 1,
        "source_file": source.name,
        "source_sha256": sha256(source),
        "approved_at": datetime.now(timezone.utc).isoformat(),
        "approval_basis": approval_bases[approval_source],
    }
    if args.no_subtitles:
        record["status"] = "NO_SUBTITLES_APPROVED"
        record["subtitle_sha256"] = None
    else:
        if not args.subtitles:
            raise ToolkitError("Provide --subtitles or explicitly use --no-subtitles")
        subtitles_path = Path(args.subtitles).expanduser().resolve()
        subtitles = load_json(subtitles_path)
        validate_subtitle_data(subtitles)
        for index, segment in enumerate(subtitles.get("segments", []), start=1):
            if float(segment["end"]) > float(source_info["duration_seconds"]) + 0.05:
                raise ToolkitError(f"Subtitle segment {index} extends beyond the source duration")
        record["status"] = "SUBTITLES_APPROVED"
        record["subtitle_file"] = str(subtitles_path)
        record["subtitle_sha256"] = sha256(subtitles_path)
    approval_path = Path(args.approval).expanduser().resolve()
    write_json(approval_path, record)
    print(f"Approval saved: {approval_path}")
    print(f"Status: {record['status']}")


def ass_time(seconds: float) -> str:
    total_cs = max(0, int(round(seconds * 100)))
    hours, remainder = divmod(total_cs, 360000)
    minutes, remainder = divmod(remainder, 6000)
    secs, centis = divmod(remainder, 100)
    return f"{hours}:{minutes:02d}:{secs:02d}.{centis:02d}"


def ass_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}").replace("\n", "\\N")


def remove_intervals(duration: float, cuts: list[dict[str, Any]]) -> list[tuple[float, float]]:
    clean: list[tuple[float, float]] = []
    cursor = 0.0
    for cut in sorted(cuts, key=lambda x: float(x["start"])):
        start, end = float(cut["start"]), float(cut["end"])
        if start < cursor or end <= start or end > duration:
            raise ToolkitError(f"Invalid or overlapping cut interval: {start}–{end}")
        if start > cursor:
            clean.append((cursor, start))
        cursor = end
    if cursor < duration:
        clean.append((cursor, duration))
    if not clean:
        raise ToolkitError("The edit plan removes the entire video")
    return clean


# render --cuts-inside-subtitles: a cut may fall inside an approved subtitle segment (a pause between two
# words of one phrase). Off by default. The caller must then check every word itself (V2 check-words on the
# source audio, as the Video Studio runtime does); the subtitle keeps its approved text, its time just shrinks.
ALLOW_CUTS_INSIDE_SUBTITLES = False


def map_time_to_output(value: float, cuts: list[dict[str, Any]]) -> float:
    removed = 0.0
    for cut in sorted(cuts, key=lambda x: float(x["start"])):
        start, end = float(cut["start"]), float(cut["end"])
        if start < value < end and ALLOW_CUTS_INSIDE_SUBTITLES:
            return max(0.0, start - removed)   # an edge inside a cut moves to where the cut begins
        if start < value < end:
            raise ToolkitError(
                f"A cut ({start:.2f}–{end:.2f}s) intersects a subtitle segment. "
                "Move the cut into silence or adjust the subtitle segmentation before approval."
            )
        if end <= value:
            removed += end - start
    return max(0.0, value - removed)


def map_subtitles(data: dict[str, Any], cuts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    mapped = []
    for segment in data.get("segments", []):
        original_start, original_end = float(segment["start"]), float(segment["end"])
        for cut in cuts:
            cut_start, cut_end = float(cut["start"]), float(cut["end"])
            if original_start < cut_end and original_end > cut_start and not ALLOW_CUTS_INSIDE_SUBTITLES:
                raise ToolkitError(
                    f"A cut ({cut_start:.2f}–{cut_end:.2f}s) intersects subtitle text "
                    f"({original_start:.2f}–{original_end:.2f}s). Move the cut fully into silence."
                )
        item = dict(segment)
        item["start"] = map_time_to_output(original_start, cuts)
        item["end"] = map_time_to_output(original_end, cuts)
        if item["end"] > item["start"]:
            mapped.append(item)
    return mapped


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Recursively apply a partial personal style override to the default config."""
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def load_style_config(path: str | None) -> dict[str, Any]:
    """Default config, with an optional partial override (e.g. .user-profile/video-style.json) merged on top."""
    config = load_json(DEFAULT_CONFIG)
    if path:
        config = deep_merge(config, load_json(Path(path).expanduser().resolve()))
    return config


def hex_to_ass(value: str, default: str) -> str:
    """Convert #RRGGBB to ASS &H00BBGGRR; fall back to default for invalid input."""
    colour = str(value or default).strip().lstrip("#")
    if len(colour) != 6 or any(c not in "0123456789abcdefABCDEF" for c in colour):
        colour = default.lstrip("#")
    rr, gg, bb = colour[0:2], colour[2:4], colour[4:6]
    return f"&H00{bb}{gg}{rr}".upper()


def map_word_times(segment: dict[str, Any], cuts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Word timings moved onto the output timeline (a word inside a cut snaps to the cut's start)."""
    out = []
    for word in segment.get("words") or []:
        item = dict(word)
        for key in ("start", "end"):
            value = float(word.get(key, segment["start"]))
            removed = 0.0
            for cut in sorted(cuts, key=lambda x: float(x["start"])):
                a, b = float(cut["start"]), float(cut["end"])
                if b <= value:
                    removed += b - a
                elif a < value:
                    removed += value - a
            item[key] = max(0.0, value - removed)
        out.append(item)
    return out


def subtitle_ass(data: dict[str, Any], config: dict[str, Any], cuts: list[dict[str, Any]]) -> str:
    style = config["subtitles"]
    if style.get("preset"):
        # Presets A, C–H (style config "subtitles": {"preset": ...}): word-by-word layout drawn by subtitle_presets.
        import subtitle_presets
        mapped = []
        for original in data.get("segments", []):
            for segment in map_subtitles({"segments": [original]}, cuts):
                mapped.append({**segment, "words": map_word_times(original, cuts)} if original.get("words") else segment)
        return subtitle_presets.preset_ass(mapped, style)
    margin_v = int(style.get("margin_v", 500))
    font_size = int(style.get("font_size", 58))
    gold_size = int(style.get("gold_font_size", font_size))
    script_size = int(style.get("script_font_size", 72))
    gold = hex_to_ass(style.get("gold_color_hex"), "#FFC95C")
    text_colour = hex_to_ass(style.get("text_color_hex"), "#FFFFFF")
    outline = hex_to_ass(style.get("outline_hex"), "#151515")
    lines = [
        "[Script Info]", "ScriptType: v4.00+", "PlayResX: 1080", "PlayResY: 1920", "WrapStyle: 2", "ScaledBorderAndShadow: yes", "",
        "[V4+ Styles]", "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Default,{style.get('font_name','DejaVu Sans')},{font_size},{text_colour},&H000000FF,{outline},&H64000000,0,0,1,3,1,2,90,90,{margin_v},1",
        f"Style: Gold,{style.get('font_name','DejaVu Sans')},{gold_size},{gold},&H000000FF,{outline},&H64000000,1,0,1,3,1,2,90,90,{margin_v},1",
        f"Style: Script,{style.get('script_font_name','Great Vibes')},{script_size},{text_colour},&H000000FF,{outline},&H64000000,0,0,1,2,1,2,90,90,{margin_v},1",
        f"Style: GoldScript,{style.get('script_font_name','Great Vibes')},{script_size},{gold},&H000000FF,{outline},&H64000000,1,0,1,2,1,2,90,90,{margin_v},1",
        "", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    for segment in map_subtitles(data, cuts):
        start, end = ass_time(float(segment["start"])), ass_time(float(segment["end"]))
        content = []
        parts = segment.get("parts")
        if parts is None:
            content.append(ass_escape(segment["text"]))
        else:
            for part in parts:
                style_name = {"normal": "Default", "gold": "Gold", "script": "Script", "gold_script": "GoldScript"}[part.get("style", "normal")]
                content.append("{" + f"\\r{style_name}" + "}" + ass_escape(part["text"]))
            content.append("{\\rDefault}")
        text = "".join(content)
        if not text.strip():
            continue
        text = "{\\fad(90,110)}" + text
        lines.append(f"Dialogue: 0,{start},{end},Default,,0,0,0,,{text}")
    return "\n".join(lines) + "\n"


CAMERA_MOVES = {"hold", "push", "pull", "jerk", "pan"}
JERK_RAMP, JERK_SHAKE_PX, JERK_SHAKE_S = 0.3, 14, 0.5


def _anchor(value: Any, label: str) -> tuple[float, float]:
    if not isinstance(value, dict) or set(value) != {"x", "y"}:
        raise ToolkitError(f"{label} must be {{\"x\": 0..1, \"y\": 0..1}}")
    x, y = value["x"], value["y"]
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= 1 for v in (x, y)):
        raise ToolkitError(f"{label} x and y must be numbers between 0 and 1")
    return float(x), float(y)


def check_camera_event(event: dict[str, Any]) -> None:
    """Optional camera move of a zoom event. Without move/anchor it is the old static centre zoom."""
    move = event.get("move", "hold")
    if move not in CAMERA_MOVES:
        raise ToolkitError(f"Zoom event move must be one of {sorted(CAMERA_MOVES)}")
    zoom, length = float(event.get("zoom", 1.0)), float(event["end"]) - float(event["start"])
    if "anchor" in event:
        _anchor(event["anchor"], "Zoom event anchor")
    if move == "pan":
        if "from_anchor" not in event or "anchor" not in event:
            raise ToolkitError("A pan needs both from_anchor and anchor")
        _anchor(event["from_anchor"], "Zoom event from_anchor")
        if zoom < 1.05:
            raise ToolkitError("A pan needs zoom of at least 1.05 (there is nothing to move across at 1.0)")
    elif "from_anchor" in event:
        raise ToolkitError("from_anchor is only for move: pan")
    if move in {"push", "pull", "jerk"} and zoom < 1.05:
        raise ToolkitError(f"move {move} needs zoom of at least 1.05")
    if move == "jerk" and length < JERK_RAMP + 0.2:
        raise ToolkitError(f"A jerk needs at least {JERK_RAMP + 0.2:.1f} s")


def make_timeline(duration: float, cuts: list[dict[str, Any]], zoom_events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    kept = remove_intervals(duration, cuts)
    events = sorted(zoom_events, key=lambda x: float(x["start"]))
    for event in events:
        event_start, event_end = float(event["start"]), float(event["end"])
        if event_start < 0 or event_end <= event_start or event_end > duration:
            raise ToolkitError(f"Invalid zoom event interval: {event_start}–{event_end}")
        check_camera_event(event)
    result: list[dict[str, float]] = []
    for kept_start, kept_end in kept:
        boundaries = {kept_start, kept_end}
        for event in events:
            start, end = float(event["start"]), float(event["end"])
            if not 1.0 <= float(event.get("zoom", 1.0)) <= 1.25:
                raise ToolkitError("Zoom must be between 1.00 and 1.25 in V1")
            if kept_start < start < kept_end:
                boundaries.add(start)
            if kept_start < end < kept_end:
                boundaries.add(end)
        points = sorted(boundaries)
        for start, end in zip(points, points[1:]):
            midpoint = (start + end) / 2
            zoom, camera = 1.0, None
            for event in events:
                if float(event["start"]) <= midpoint < float(event["end"]):
                    zoom = float(event.get("zoom", 1.0))
                    camera = event
            segment: dict[str, Any] = {"start": start, "end": end, "zoom": zoom}
            if camera is not None and (camera.get("move", "hold") != "hold" or "anchor" in camera):
                segment["camera"] = {k: camera[k] for k in ("start", "end", "move", "anchor", "from_anchor") if k in camera}
            result.append(segment)
    return result


def _smooth(u: str) -> str:
    c = f"clip({u},0,1)"
    return f"({c}*{c}*(3-2*{c}))"


def camera_filter(segment: dict[str, Any], width: int, height: int) -> str:
    """Zoom part of one timeline segment, after it is scaled and cropped to the canvas.

    A plain centre zoom keeps the old static filter exactly. A camera move is drawn over time
    (t counts from the segment start, so a cut inside the move carries on where it was): the
    frame is scaled by z(t) every frame and cropped at anchor * spare room, so the anchor point
    stays put while the picture grows around it."""
    zoom = float(segment["zoom"])
    camera = segment.get("camera")
    if camera is None:
        return f"scale=ceil(iw*{zoom:.4f}/2)*2:ceil(ih*{zoom:.4f}/2)*2,crop={width}:{height}"
    move = camera.get("move", "hold")
    length = float(camera["end"]) - float(camera["start"])
    u = f"(t+{float(segment['start']) - float(camera['start']):.3f})"      # time inside the event
    k = zoom - 1
    z = {"hold": f"{zoom:.4f}", "pan": f"{zoom:.4f}",
         "push": f"(1+{k:.4f}*{_smooth(f'{u}/{length:.3f}')})",
         "pull": f"({zoom:.4f}-{k:.4f}*{_smooth(f'{u}/{length:.3f}')})",
         "jerk": f"(1+{k:.4f}*(1-pow(1-clip({u}/{JERK_RAMP},0,1),3)))"}[move]
    ax, ay = _anchor(camera.get("anchor", {"x": 0.5, "y": 0.5}), "anchor")
    if move == "pan":
        fx, fy = _anchor(camera["from_anchor"], "from_anchor")
        s = _smooth(f"{u}/{length:.3f}")
        px, py = f"({fx:.4f}+{ax - fx:.4f}*{s})", f"({fy:.4f}+{ay - fy:.4f}*{s})"
    else:
        px, py = f"{ax:.4f}", f"{ay:.4f}"
    shake_x = shake_y = ""
    if move == "jerk":   # a short decaying shake as the camera lands on the detail
        env = f"{JERK_SHAKE_PX}*exp(-({u}-{JERK_RAMP})/0.12)*gte({u},{JERK_RAMP})*lt({u},{JERK_RAMP + JERK_SHAKE_S})"
        shake_x, shake_y = f"+{env}*sin(2*PI*13*{u})", f"+{env}*cos(2*PI*11*{u})"
    # spare room from z itself, not iw/ih: crop keeps the input size it saw on the first frame
    room_x, room_y = f"(trunc({width}*{z}/2)*2-{width})", f"(trunc({height}*{z}/2)*2-{height})"
    x = f"clip({px}*{room_x}{shake_x},0,{room_x})"
    y = f"clip({py}*{room_y}{shake_y},0,{room_y})"
    return (f"scale=w='trunc({width}*{z}/2)*2':h='trunc({height}*{z}/2)*2':eval=frame:flags=bicubic,"
            f"crop={width}:{height}:x='{x}':y='{y}'")


CHUNK_SECONDS = 4.0
_HASH_MEMO: dict[tuple[str, int, int], str] = {}
CHUNK_STATS = {"reused": 0, "rendered": 0}
DEFAULT_CHUNK_CACHE = Path(__file__).resolve().parents[1] / "job" / "render-cache"
CHUNK_CACHE_DIR = DEFAULT_CHUNK_CACHE   # --chunk-cache-dir: the studio keeps one folder per project


def window_timeline(timeline: list[dict[str, Any]], start: float, end: float) -> list[dict[str, Any]]:
    """The part of the timeline that fills output time [start, end): segments clipped, camera kept (camera_filter
    counts time from segment['start'], so a clipped segment carries on its move where it was)."""
    out, offset = [], 0.0
    for segment in timeline:
        length = segment["end"] - segment["start"]
        lo, hi = max(start, offset), min(end, offset + length)
        if hi - lo > 1e-6:
            piece = dict(segment)
            piece["start"], piece["end"] = segment["start"] + (lo - offset), segment["start"] + (hi - offset)
            out.append(piece)
        offset += length
    return out


def _ass_seconds(stamp: str) -> float:
    h, m, rest = stamp.strip().split(":")
    return int(h) * 3600 + int(m) * 60 + float(rest)


def ass_window(text: str, start: float, end: float) -> str:
    """Keep the header and only the subtitle lines on screen inside [start, end) of output time."""
    kept = []
    for line in text.splitlines():
        if line.startswith("Dialogue:"):
            fields = line[len("Dialogue:"):].split(",", 3)
            if not (_ass_seconds(fields[1]) < end and _ass_seconds(fields[2]) > start):
                continue
        kept.append(line)
    return "\n".join(kept) + "\n"


SHIFT_TOKEN = "@CHUNKSHIFT@"


def ass_shift(text: str, shift: float) -> str:
    """Subtitle lines with times counted from `shift` (used only for the cache key, may be negative)."""
    out = []
    for line in text.splitlines():
        if line.startswith("Dialogue:"):
            fields = line[len("Dialogue:"):].split(",", 3)
            fields[1] = f"{_ass_seconds(fields[1]) - shift:.2f}"
            fields[2] = f"{_ass_seconds(fields[2]) - shift:.2f}"
            line = "Dialogue:" + ",".join(fields)
        out.append(line)
    return "\n".join(out)


def _file_hash(path: Path) -> str:
    stat = path.stat()
    key = (str(path), stat.st_size, stat.st_mtime_ns)
    if key not in _HASH_MEMO:
        _HASH_MEMO[key] = sha256(path)
    return _HASH_MEMO[key]


def _ffmpeg_version() -> str:
    if "ffmpeg" not in _HASH_MEMO:
        _HASH_MEMO["ffmpeg"] = subprocess.run(["ffmpeg", "-version"], capture_output=True, text=True).stdout.split("\n")[0]  # type: ignore[index]
    return _HASH_MEMO["ffmpeg"]  # type: ignore[index]


def run_cached(command: list[str], output: Path, temp: Path, shift: float = 0.0) -> bool:
    """Run one chunk command, or copy its earlier result. The key is what the chunk is made of: the command with
    every input replaced by the hash of its content (only inputs the filter graph really uses), the files written
    for it (subtitles, title texts) and the FFmpeg build. Returns True when the cached file was reused."""
    filter_text = command[command.index("-filter_complex") + 1]
    used = {int(n) for n in re.findall(r"\[(\d+):[va]\]", filter_text)}
    normal, inputs = [], 0
    for i, arg in enumerate(command):
        if i and command[i - 1] == "-i":
            normal.append(f"#{inputs}:{_file_hash(Path(arg)) if inputs in used else 'unused'}")
            inputs += 1
        elif arg == str(output):
            normal.append("OUT")
        else:
            normal.append(arg.replace(str(temp), "TMP").replace(f"PTS+{shift:.6f}/TB", "PTS+SHIFT/TB")
                          .replace(f"PTS-{shift:.6f}/TB", "PTS-SHIFT/TB"))
    # what is drawn, not where: subtitle times count from the chunk start, so a chunk that only moved is reused
    written = {f.name: hashlib.sha256((ass_shift(f.read_text(encoding="utf-8"), shift) if f.suffix == ".ass"
                                       else f.read_text(encoding="utf-8", errors="replace")).encode()).hexdigest()
               for f in sorted(temp.iterdir()) if f.is_file()}
    key = hashlib.sha256(json.dumps([normal, written, _ffmpeg_version(), CACHE_FORMAT],
                                    ensure_ascii=False).encode()).hexdigest()[:32]
    cache = CHUNK_CACHE_DIR / f"{key}{output.suffix}"
    if cache.is_file():
        shutil.copyfile(cache, output)
        CHUNK_STATS["reused"] += 1
        return True
    run(command)
    cache.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(output, cache.with_suffix(".tmp"))
    cache.with_suffix(".tmp").replace(cache)
    CHUNK_STATS["rendered"] += 1
    return False


CACHE_FORMAT = "chunk-cache-v1"


def chunk_plan(timeline: list[dict[str, Any]], fps: int, seconds: float) -> list[tuple[tuple[int, int], list[dict[str, Any]]]]:
    """Chunks follow the RECORDING, not the finished reel: a chunk is everything kept from one stretch of `seconds`
    of source time. Changing a cut then touches only the chunk that holds it; the rest only move in time.
    Returns ((first frame, end frame) in output time, timeline pieces) per chunk."""
    pieces: list[tuple[int, dict[str, Any]]] = []
    for segment in timeline:
        start = segment["start"]
        while segment["end"] - start > 1e-6:
            bucket = int(math.floor(start / seconds + 1e-9))
            end = min(segment["end"], (bucket + 1) * seconds)
            pieces.append((bucket, {**segment, "start": start, "end": end}))
            start = end
    chunks, offset = [], 0.0
    for bucket in sorted({b for b, _ in pieces}, key=lambda b: next(i for i, (x, _) in enumerate(pieces) if x == b)):
        group = [piece for b, piece in pieces if b == bucket]
        length = sum(p["end"] - p["start"] for p in group)
        first, last = int(round(offset * fps)), int(round((offset + length) * fps))
        offset += length
        if last > first:
            chunks.append(((first, last), group))
    return chunks


def render_chunked(args: argparse.Namespace, output: Path, output_duration: float, fps: int,
                   timeline: list[dict[str, Any]]) -> None:
    """Render the reel in chunks of output time (video) plus one audio track, reusing every chunk whose content did
    not change since an earlier render (job/render-cache). The same subtitle lock and checks run for every part."""
    import contextlib
    import copy
    import io
    chunks = chunk_plan(timeline, fps, float(getattr(args, "chunk_seconds", None) or CHUNK_SECONDS))
    windows = [window for window, _ in chunks]
    global CHUNK_CACHE_DIR
    CHUNK_CACHE_DIR = Path(getattr(args, "chunk_cache_dir", None) or DEFAULT_CHUNK_CACHE)
    CHUNK_STATS.update(reused=0, rendered=0)
    progress = Path(args.progress_file) if getattr(args, "progress_file", None) else None

    def report(done: int) -> None:   # real progress for a caller (the studio shows "N of M parts")
        if progress:
            tmp = progress.with_suffix(".tmp")
            tmp.write_text(json.dumps({"total": len(windows) + 1, "done": done, "reused": CHUNK_STATS["reused"]}))
            tmp.replace(progress)
    with tempfile.TemporaryDirectory(prefix="video-chunks-") as work_name:
        work = Path(work_name)
        parts = []
        report(0)
        for n, window in enumerate([*windows, None]):
            sub = copy.copy(args)
            sub.chunk_cache, sub.target_lufs = False, None
            sub._window, sub._part = (window, "video") if window else (None, "audio")
            sub._pieces = chunks[n][1] if window else None
            sub.output = str(work / (f"v{n:04d}.mp4" if window else "audio.m4a"))
            with contextlib.redirect_stdout(io.StringIO()):
                command_render(sub)
            parts.append(Path(sub.output))
            report(len(parts))
        listing = work / "chunks.txt"
        listing.write_text("".join(f"file '{p}'\n" for p in parts[:-1]), encoding="utf-8")
        run(["ffmpeg", "-hide_banner", "-y", "-f", "concat", "-safe", "0", "-i", str(listing), "-i", str(parts[-1]),
             "-map", "0:v", "-map", "1:a", "-c", "copy", "-fflags", "+bitexact", "-map_metadata", "-1",
             "-movflags", "+faststart", str(output)])
    target = getattr(args, "target_lufs", None)
    if target is not None:
        preview = bool(getattr(args, "preview", False))
        loud = normalize_loudness(output, float(target), float(getattr(args, "true_peak", -1.0)), "96k" if preview else "192k")
        print(f"Loudness: {loud['before_lufs']} → {loud['after_lufs']} LUFS (target {loud['target_lufs']}), "
              f"true peak {loud['after_true_peak_db']} dBTP")
    print(f"Rendered{' PREVIEW (540x960, not for delivery)' if getattr(args, 'preview', False) else ''}: {output}")
    print(f"Chunks: {len(windows)} video + 1 audio; reused {CHUNK_STATS['reused']}, rendered {CHUNK_STATS['rendered']} "
          f"(cache {CHUNK_CACHE_DIR})")
    print(f"Duration after cuts: {output_duration:.2f}s")
    print("Next: run the validate command, then send the MP4 as an attachment in this same Claude Code chat.")


def ffmpeg_escape_path(path: Path) -> str:
    return str(path.resolve()).replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")


def check_render_lock(source: Path, approval_path: Path, subtitle_path: Path | None) -> dict[str, Any] | None:
    """Hard Render Lock shared by every command that writes video (render, motion effects).

    Returns the approved subtitle data, or None for an explicit NO_SUBTITLES_APPROVED decision.
    Raises ToolkitError unless the approval matches the exact source and subtitle SHA-256.
    """
    if not approval_path.is_file():
        raise ToolkitError(
            f"Hard Render Lock: no subtitle approval found at {approval_path}. "
            "Approve the exact subtitle version (or no subtitles) in chat and run 'approve' first."
        )
    approval = load_json(approval_path)
    if approval.get("source_sha256") != sha256(source):
        raise ToolkitError("Subtitle approval is for a different source video. Reconfirm before rendering.")
    status = approval.get("status")
    if status == "SUBTITLES_APPROVED":
        if not subtitle_path or not subtitle_path.is_file():
            raise ToolkitError("Approved subtitles are missing")
        if approval.get("subtitle_sha256") != sha256(subtitle_path):
            raise ToolkitError("Approved subtitles have changed. Re-approve the exact current version before rendering.")
        subtitles = load_json(subtitle_path)
        validate_subtitle_data(subtitles)
        return subtitles
    if status == "NO_SUBTITLES_APPROVED":
        if subtitle_path:
            raise ToolkitError("Approval says NO_SUBTITLES_APPROVED; do not pass a subtitle file")
        return None
    raise ToolkitError("Hard Render Lock: rendering requires SUBTITLES_APPROVED or NO_SUBTITLES_APPROVED")


SFX_LIMIT = 0.95
# «Чистий голос» (plan "voice": {"clean": true}): rumble cut, a gentle de-esser, less boxiness, a little presence,
# a soft compressor. Same EQ and compressor as V2 look.VOICE_CLEAN plus the de-esser. Speed and length never change;
# loudness is set afterwards by --target-lufs (two-pass loudnorm), so the compressor's makeup gain is not the level.
VOICE_CLEAN = ("highpass=f=80,deesser=i=0.4:m=0.5:f=0.5,equalizer=f=250:t=q:w=1.2:g=-2.5,"
               "equalizer=f=3500:t=q:w=1.0:g=2,acompressor=threshold=-20dB:ratio=2.5:attack=8:release=120:makeup=2")


def _graphics_module():
    import importlib.util
    spec = importlib.util.spec_from_file_location("motion_graphics", Path(__file__).resolve().parent / "motion_graphics.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def prepare_graphics(plan: dict[str, Any], output_duration: float, fps: int) -> tuple[list[dict[str, Any]], list[Path]]:
    """Check plan.graphics and render (or reuse) their transparent clips before the main render starts."""
    if not plan.get("graphics"):
        return [], []
    gfx = _graphics_module()
    try:
        checked = gfx.validate(plan["graphics"], output_duration, fps)
        clips = gfx.render_clips(checked, Path(__file__).resolve().parents[1] / "job" / "graphics-cache")
    except gfx.GraphicsError as exc:
        raise ToolkitError(f"Animated graphics: {exc}") from exc
    for item in checked:
        print(f"Graphic: {gfx.NAMES[item['type']]} {item['start']:.2f}–{item['end']:.2f}s")
    return checked, clips


def graphics_matte(source: Path, graphics: list[dict[str, Any]]) -> Path | None:
    """The person matte file of this exact source when a graphic goes behind the speaker (computed beforehand by
    `motion_effects.py matte --input <source>`, with its QA sheet checked by eye)."""
    if not any(g.get("behind_person") or g.get("type") == "orbit" for g in graphics):
        return None
    try:
        pm = _media_module("person_matte")
        meta = pm.require_matte(source, Path(__file__).resolve().parents[1] / "job")
    except Exception as exc:   # person_matte raises its own copy of ToolkitError
        raise ToolkitError(f"Animated graphics behind the person: {exc}") from exc
    print(f"Person matte: {meta['dir']} ({meta.get('model', '?')}); check its QA sheet by eye")
    return Path(meta["dir"]) / meta.get("file", "matte.mkv")


def check_voice(plan: dict[str, Any]) -> bool:
    voice = plan.get("voice", {})
    if not isinstance(voice, dict) or set(voice) - {"clean"} or not isinstance(voice.get("clean", False), bool):
        raise ToolkitError('"voice" must be {"clean": true|false}')
    return voice.get("clean", False)


def build_audio_filter(sfx_events: list[dict[str, Any]], sfx_input_indices: list[int]) -> list[str]:
    """Return the audio filter_complex parts that turn [acat] into [aout].

    Only the concatenated original audio ([acat]) and the explicitly listed SFX
    inputs are mixed. No other input (e.g. a future audio-less overlay) can
    reach the audio graph.

    Loudness contract: the original voice keeps its level before, during and
    after every SFX. amix runs with normalize=0, because the default
    normalize=1 scales every input by 1/(number of active inputs); adelay keeps
    each SFX "active" from t=0, which ducked the voice by ~6 dB per SFX and
    then jumped back when the SFX ended. Each SFX keeps its explicit plan
    volume. alimiter only catches peaks above SFX_LIMIT: level=0 disables its
    auto-level gain (1/limit, +0.45 dB) and latency=1 removes its 5 ms delay.
    """
    if len(sfx_events) != len(sfx_input_indices):
        raise ToolkitError("Every SFX event needs exactly one SFX input index")
    if not sfx_events:
        return ["[acat]aresample=48000[aout]"]
    if any(index < 1 for index in sfx_input_indices) or len(set(sfx_input_indices)) != len(sfx_input_indices):
        raise ToolkitError("SFX input indices must be unique and must not reference the source input 0")
    parts = ["[acat]aresample=48000[abase]"]
    mix_labels = ["[abase]"]
    for number, (event, input_index) in enumerate(zip(sfx_events, sfx_input_indices), start=1):
        delay = max(0, int(round(float(event["at"]) * 1000)))
        volume = min(1.0, max(0.0, float(event.get("volume", 0.18))))
        label = f"sfx{number}"
        parts.append(
            f"[{input_index}:a]aresample=48000,asetpts=PTS-STARTPTS,volume={volume:.3f},adelay={delay}|{delay}[{label}]"
        )
        mix_labels.append(f"[{label}]")
    parts.append(
        "".join(mix_labels)
        + f"amix=inputs={len(mix_labels)}:duration=first:dropout_transition=0:normalize=0,"
        + f"alimiter=limit={SFX_LIMIT}:level=0:latency=1[aout]"
    )
    return parts


LOUDNESS_TOLERANCE_LU = 1.5   # validate --target-lufs: integrated loudness within ±1.5 LU of the target


def measure_loudness(path: Path) -> dict[str, float]:
    """EBU R128 integrated loudness (LUFS), true peak (dBTP), loudness range and threshold of the audio track."""
    result = run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-map", "0:a:0",
                  "-af", "loudnorm=print_format=json", "-f", "null", "-"], capture=True)
    text = result.stderr or ""
    start = text.rfind("{")
    if start < 0:
        raise ToolkitError("Could not measure loudness (FFmpeg loudnorm printed no report)")
    data = json.loads(text[start:text.rfind("}") + 1])
    return {k: float(data[k]) for k in ("input_i", "input_tp", "input_lra", "input_thresh")}


def normalize_loudness(path: Path, target_lufs: float, true_peak: float = -1.0, bitrate: str = "192k") -> dict[str, float]:
    """Two-pass EBU R128 loudness normalisation of a rendered MP4, in place. The picture is copied untouched;
    only the audio is re-encoded (AAC). Instagram does not publish a loudness spec; -14 LUFS / -1 dBTP is the
    level most guides give for Reels, so a reel neither sounds quiet next to others nor gets turned down."""
    before = measure_loudness(path)
    if before["input_i"] == float("-inf") or before["input_i"] < -70:
        raise ToolkitError("The audio is silent: nothing to normalise")
    lra = max(7.0, min(20.0, before["input_lra"] + 1.0))
    af = (f"loudnorm=I={target_lufs}:TP={true_peak}:LRA={lra}:measured_I={before['input_i']}:"
          f"measured_TP={before['input_tp']}:measured_LRA={before['input_lra']}:measured_thresh={before['input_thresh']}:"
          f"linear=true:print_format=summary,aresample=48000,aformat=channel_layouts=mono|stereo")  # FFmpeg 5.1 needs the layout named
    temp = path.with_name(path.stem + ".loudnorm.tmp.mp4")
    run(["ffmpeg", "-hide_banner", "-y", "-i", str(path), "-map", "0:v:0", "-map", "0:a:0", "-c:v", "copy",
         "-af", af, "-c:a", "aac", "-b:a", bitrate, "-movflags", "+faststart", str(temp)], capture=True)
    temp.replace(path)
    after = measure_loudness(path)
    return {"before_lufs": round(before["input_i"], 1), "after_lufs": round(after["input_i"], 1),
            "after_true_peak_db": round(after["input_tp"], 1), "target_lufs": target_lufs}


def _kept_ranges(duration: float, cuts: list[dict[str, Any]]) -> list[tuple[float, float]]:
    out, cursor = [], 0.0
    for c in sorted(cuts, key=lambda c: float(c["start"])):
        if float(c["start"]) > cursor:
            out.append((cursor, float(c["start"])))
        cursor = max(cursor, float(c["end"]))
    if cursor < duration:
        out.append((cursor, duration))
    return out


def _out_to_src(t: float, duration: float, cuts: list[dict[str, Any]]) -> float:
    acc = 0.0
    for a, b in _kept_ranges(duration, cuts):
        if t <= acc + (b - a) + 1e-9:
            return a + (t - acc)
        acc += b - a
    return duration


def _src_to_out(t: float, cuts: list[dict[str, Any]], after: bool) -> float:
    """Output time of source time t; inside a cut it moves to the cut's far (after) or near edge."""
    removed = 0.0
    for c in sorted(cuts, key=lambda c: float(c["start"])):
        a, b = float(c["start"]), float(c["end"])
        if a < t < b:
            t = b if after else a
        if b <= t:
            removed += b - a
    return t - removed


def retime_plan(plan: dict[str, Any], duration: float, new_cuts: list[dict[str, Any]]) -> dict[str, Any]:
    """The plan with new cuts and its titles, animated graphics and SFX moved with the speech: each output-time
    item goes back to source time under the old cuts and forward under the new ones, so it stays on the same words.
    An edge inside a new cut moves to the cut's edge; a title or graphic left shorter than 1 s keeps 1 s."""
    old = plan.get("cuts", [])
    out = json.loads(json.dumps(plan))
    out["cuts"] = sorted(new_cuts, key=lambda c: float(c["start"]))
    total = sum(b - a for a, b in _kept_ranges(duration, out["cuts"]))
    for key in ("titles", "graphics"):
        for item in out.get(key, []):
            a = _src_to_out(_out_to_src(float(item["start"]), duration, old), out["cuts"], True)
            b = _src_to_out(_out_to_src(float(item["end"]), duration, old), out["cuts"], False)
            if b - a < 1.0:
                b = min(total, a + 1.0)
                a = max(0.0, b - 1.0)
            item["start"], item["end"] = round(a, 3), round(b, 3)
    for event in out.get("sfx", []):
        at = _src_to_out(_out_to_src(float(event["at"]), duration, old), out["cuts"], True)
        event["at"] = round(min(at, max(0.0, total - 0.05)), 3)
    return out


def command_retime(args: argparse.Namespace) -> None:
    source_info = probe_video(Path(args.input).expanduser().resolve())
    plan = load_json(Path(args.plan).expanduser().resolve())
    cuts = load_json(Path(args.cuts).expanduser().resolve())
    cuts = cuts.get("cuts", cuts) if isinstance(cuts, dict) else cuts
    out = retime_plan(plan, float(source_info["duration_seconds"]), cuts)
    write_json(Path(args.output).expanduser().resolve(), out)
    print(f"Plan with new cuts: {args.output}; titles {len(out.get('titles', []))}, graphics "
          f"{len(out.get('graphics', []))}, SFX {len(out.get('sfx', []))} moved with the speech")


def command_render(args: argparse.Namespace) -> None:
    global ALLOW_CUTS_INSIDE_SUBTITLES
    ALLOW_CUTS_INSIDE_SUBTITLES = bool(getattr(args, "cuts_inside_subtitles", False))
    require_tool("ffmpeg")
    source = Path(args.input).expanduser().resolve()
    source_info = probe_video(source)
    if not source_info["has_audio"]:
        raise ToolkitError("V1 requires an original audio stream so that speech is preserved")
    plan_path = Path(args.plan).expanduser().resolve()
    plan = load_json(plan_path)
    if plan.get("version") not in (1, 2):
        raise ToolkitError("edit_plan.json must have version: 1 (or 2 for a plan with approved overlays)")
    if plan.get("version") == 1 and "overlays" in plan:
        raise ToolkitError("Overlays need \"version\": 2 in edit_plan.json")
    approval_path = Path(args.approval).expanduser().resolve()
    subtitle_path = Path(args.subtitles).expanduser().resolve() if args.subtitles else None
    subtitles = check_render_lock(source, approval_path, subtitle_path)

    cuts = plan.get("cuts", [])
    zoom_events = plan.get("zoom_events", [])
    timeline = make_timeline(float(source_info["duration_seconds"]), cuts, zoom_events)
    output_duration = sum(segment["end"] - segment["start"] for segment in timeline)
    for index, title in enumerate(plan.get("titles", []), start=1):
        start, end = float(title.get("start", -1)), float(title.get("end", -1))
        if start < 0 or end <= start or end > output_duration:
            raise ToolkitError(f"Title event {index} has invalid output-timeline times")
        if title.get("position", "top") not in {"top", "center", "bottom"}:
            raise ToolkitError(f"Title event {index} has an unsupported position")
        if title.get("font", "title") not in {"title", "script"}:
            raise ToolkitError(f"Title event {index} font must be 'title' or 'script'")
        if "y" in title and (isinstance(title["y"], bool) or not isinstance(title["y"], int) or not 100 <= title["y"] <= 1700):
            raise ToolkitError(f"Title event {index} y must be an integer between 100 and 1700 (pixels from the top)")
    for index, event in enumerate(plan.get("sfx", []), start=1):
        at = float(event.get("at", -1))
        volume = float(event.get("volume", 0.18))
        if at < 0 or at >= output_duration or not 0 <= volume <= 1:
            raise ToolkitError(f"SFX event {index} has invalid output-timeline time or volume")
    voice_clean = check_voice(plan)
    fps = int(plan.get("fps", 30))
    config = load_style_config(args.config)
    width, height = config.get("canvas", {}).get("width", 1080), config.get("canvas", {}).get("height", 1920)
    if (width, height) != (1080, 1920):
        raise ToolkitError("V1 currently supports the approved 1080x1920 vertical 9:16 canvas")

    output = Path(args.output).expanduser().resolve()
    if output == source:
        raise ToolkitError("Output path must not overwrite the source video")
    cover_job = check_cover_for_render(plan, args, subtitles, cuts, output_duration)
    overlay_job = None
    if plan.get("version") == 2:
        overlay_job = prepare_overlays(plan, source, args, config, (width, height), output_duration, output)
    graphics, graphic_clips = prepare_graphics(plan, output_duration, fps)
    graphic_matte = graphics_matte(source, graphics)
    window = getattr(args, "_window", None)   # (first frame, end frame) of one chunk: render only those frames
    part = getattr(args, "_part", "all")      # all | video | audio (parts of a chunked render)
    if getattr(args, "chunk_cache", False) and part == "all":
        if overlay_job and overlay_job["overlays"]:
            print("Chunk cache: not used for plans with V2 overlays; rendering in one pass")
        else:
            render_chunked(args, output, output_duration, fps, timeline)
            return
    want_video, want_audio = part in ("all", "video"), part in ("all", "audio")
    segments = timeline
    shift = 0.0    # output time of this chunk's first frame: everything timed below is drawn relative to it
    seek = 0.0     # the chunk reads the recording from here (only its own stretch, not from the start)
    if window is not None:   # only what this chunk shows: its stretch of the timeline and the items inside it
        start_s, end_s = window[0] / fps, window[1] / fps
        shift = start_s
        segments = getattr(args, "_pieces", None) or window_timeline(timeline, start_s, end_s)
        seek = max(0.0, math.floor(min(seg["start"] for seg in segments) * 1000) / 1000)
        if graphics:
            gfx = _graphics_module()
            flat, keep, keep_clips = list(graphic_clips), [], []
            for item in graphics:
                clips = [flat.pop(0) for _ in gfx.layers(item)]
                if item["start"] < end_s and item["end"] > start_s:
                    keep.append({**item, "start": item["start"] - shift, "end": item["end"] - shift})
                    keep_clips.extend(clips)
            graphics, graphic_clips = keep, keep_clips
            if not any(gfx.needs_person(g) for g in graphics):
                graphic_matte = None
        if cover_job and cover_job["duration"] <= start_s:
            cover_job = None
    if not want_video:
        graphics, graphic_clips, graphic_matte, cover_job = [], [], None, None
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="video-toolkit-") as temp_name:
        temp = Path(temp_name)
        filter_parts = []
        concat_labels = []
        for index, segment in enumerate(segments):
            start, end = segment["start"], segment["end"]
            if want_video:
                filter_parts.append(
                    f"[0:v]trim=start={start - seek:.3f}:end={end - seek:.3f},setpts=PTS-STARTPTS,"
                    f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},"
                    f"{camera_filter(segment, width, height)},"
                    f"fps={fps},setsar=1[v{index}]"
                )
                concat_labels.append(f"[v{index}]")
            if want_audio:
                filter_parts.append(
                    f"[0:a]atrim=start={start:.3f}:end={end:.3f},asetpts=PTS-STARTPTS[a{index}]"
                )
                concat_labels.append(f"[a{index}]")
        vcat = "vcatraw" if window is not None else "vcat"
        outs = ((f"[{vcat}]" if want_video else "") + (("[avoice]" if voice_clean else "[acat]") if want_audio else ""))
        filter_parts.append("".join(concat_labels) + f"concat=n={len(segments)}:v={int(want_video)}:a={int(want_audio)}{outs}")
        if want_audio and voice_clean:   # the source file is never changed: the chain runs on the cut voice only
            filter_parts.append(f"[avoice]{VOICE_CLEAN}[acat]")
        if window is not None:
            filter_parts.append("[vcatraw]null[vcat]")

        video_label = "vcat"
        person_label = None
        if graphic_matte is not None:   # the speaker cut out of the same cut/zoomed frames, for behind_person graphics
            mlabels = []   # the matte's input number is known only once all inputs are listed: filled in below
            for index, segment in enumerate(segments):
                filter_parts.append(
                    f"[MATTE_INPUT:v]trim=start={segment['start'] - seek:.3f}:end={segment['end'] - seek:.3f},setpts=PTS-STARTPTS,"
                    f"scale={width}:{height}:flags=bilinear,{camera_filter(segment, width, height)},"
                    f"fps={fps},setsar=1,format=gray[m{index}]")
                mlabels.append(f"[m{index}]")
            filter_parts.append("".join(mlabels) + f"concat=n={len(segments)}:v=1:a=0[mcat]")
            filter_parts.append("[vcat]split=2[vcatmain][vcatperson]")
            filter_parts.append("[vcatperson][mcat]alphamerge,format=yuva420p[vperson]")
            video_label, person_label = "vcatmain", "vperson"
        overlay_inputs: list[str] = []
        if overlay_job and overlay_job["overlays"] and want_video:
            overlay_inputs, overlay_parts, video_label = overlay_job["module"].build_graph(
                overlay_job["overlays"], overlay_job["verified"], first_input=1 + len(plan.get("sfx", [])),
                video_label=video_label, width=width, height=height, fps=fps)
            filter_parts.extend(overlay_parts)
        if graphics:   # animated graphics (Remotion clips) under titles and subtitles
            gfx = _graphics_module()
            first = 1 + len(plan.get("sfx", [])) + overlay_inputs.count("-i")
            parts, video_label = gfx.overlay_parts(graphics, first, video_label, person_label)
            filter_parts.extend(parts)
        title_events = plan.get("titles", []) if want_video else []
        if window is not None:
            # same frames as the one-pass render, which compares t with the times rounded to 1 ms
            title_events = [{**t, "start": round(float(t["start"]), 3) - shift - 1e-6,
                             "end": round(float(t["end"]), 3) - shift + 1e-6} for t in title_events
                            if float(t["start"]) < window[1] / fps and float(t["end"]) > window[0] / fps]
        title_font = config.get("graphics", {}).get("font_file", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")
        tfmt = ".7f" if window is not None else ".3f"
        for index, title in enumerate(title_events):
            text_path = temp / f"title-{index}.txt"
            text_path.write_text(str(title.get("text", "")), encoding="utf-8")
            if not text_path.read_text(encoding="utf-8").strip():
                continue
            position = title.get("position", "top")
            y_expr = {"top": "220", "center": "(h-text_h)/2", "bottom": "h-text_h-560"}.get(position)
            if y_expr is None:
                raise ToolkitError(f"Unsupported title position: {position}")
            if "y" in title:
                y_expr = str(int(title["y"]))
            title_color = str(title.get("color", "white"))
            if not all(ch.isalnum() or ch in "#@" for ch in title_color):
                raise ToolkitError(f"Unsafe title color value: {title_color}")
            font_path = Path(title_font)
            if title.get("font", "title") == "script":
                font_path = Path(config.get("graphics", {}).get(
                    "script_font_file", "~/.local/share/fonts/GreatVibes-Regular.ttf")).expanduser()
            if not font_path.is_file():
                raise ToolkitError(f"Title font file is missing: {font_path}")
            next_label = f"vtitle{index}"
            filter_parts.append(
                f"[{video_label}]drawtext=textfile='{ffmpeg_escape_path(text_path)}':"
                f"fontfile='{ffmpeg_escape_path(font_path)}':fontsize={int(title.get('font_size', 70))}:"
                f"fontcolor={title_color}:borderw=4:bordercolor=black@0.75:line_spacing=12:"
                f"x=(w-text_w)/2:y={y_expr}:enable='between(t,{float(title['start']):{tfmt}},{float(title['end']):{tfmt}})'[{next_label}]"
            )
            video_label = next_label

        if subtitles is not None and want_video:
            ass_path = temp / "captions.ass"
            ass_text = subtitle_ass(subtitles, config, cuts)
            if window is not None:
                ass_text = ass_window(ass_text, window[0] / fps, window[1] / fps)
            ass_path.write_text(ass_text, encoding="utf-8")
            next_label = "vsubtitles"
            if window is not None:   # subtitle times stay as in the whole reel: frames get their output time just for this step
                filter_parts.append(f"[{video_label}]setpts=PTS+{SHIFT_TOKEN}/TB,ass='{ffmpeg_escape_path(ass_path)}',"
                                    f"setpts=PTS-{SHIFT_TOKEN}/TB[{next_label}]")
            else:
                filter_parts.append(f"[{video_label}]ass='{ffmpeg_escape_path(ass_path)}'[{next_label}]")
            video_label = next_label

        sfx_events = plan.get("sfx", [])
        inputs = [*(["-ss", f"{seek:.3f}"] if seek else []), "-i", str(source)]
        for event in sfx_events:
            sfx_path = Path(event["path"]).expanduser().resolve()
            if not sfx_path.is_file():
                raise ToolkitError(f"SFX file not found: {sfx_path}")
            inputs.extend(["-i", str(sfx_path)])
        # SFX inputs follow the source (input 0) in order. Any future visual-only
        # input must be appended after these and must never be passed here.
        sfx_input_indices = list(range(1, 1 + len(sfx_events)))
        filter_parts.extend(build_audio_filter(sfx_events, sfx_input_indices))

        inputs.extend(overlay_inputs)  # after the SFX inputs, so SFX input numbers stay unchanged
        for clip in graphic_clips:
            inputs.extend(["-i", str(clip)])
        if graphic_matte is not None:
            matte_input = inputs.count("-i")
            inputs.extend([*(["-ss", f"{seek:.3f}"] if seek else []), "-i", str(graphic_matte)])
            filter_parts = [part.replace("[MATTE_INPUT:v]", f"[{matte_input}:v]") for part in filter_parts]
        if cover_job:
            # Approved cover on top of everything for the first seconds (it never hides a subtitle: checked above).
            cover_index = (1 + len(sfx_events) + overlay_inputs.count("-i") + len(graphic_clips)
                           + (1 if graphic_matte is not None else 0))
            inputs.extend(["-loop", "1", "-t", f"{cover_job['duration'] - shift:.3f}", "-i", str(cover_job["image"])])
            filter_parts.append(f"[{cover_index}:v]scale={width}:{height}:force_original_aspect_ratio=increase,"
                                f"crop={width}:{height},fps={fps},setsar=1,format=yuva420p[coverimg]")
            filter_parts.append(f"[{video_label}][coverimg]overlay=0:0:eof_action=pass[vcover]")
            video_label = "vcover"
        preview = bool(getattr(args, "preview", False))
        if preview and want_video:
            # Fast low-cost preview: the same composition (cuts, zoom, titles, subtitles, SFX) scaled to
            # half size at the very end, so layout matches the final; cheaper encoder settings. Not for delivery.
            filter_parts.append(f"[{video_label}]scale={PREVIEW_SIZE[0]}:{PREVIEW_SIZE[1]}:flags=bilinear[vpreview]")
            video_label = "vpreview"
        video_codec = (["-c:v", "libx264", "-preset", "veryfast", "-crf", "30", "-pix_fmt", "yuv420p"] if preview else
                       ["-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p"])
        if window is not None:   # exactly this chunk's frames (a last frame is repeated if rounding left one short)
            frames = window[1] - window[0]
            filter_parts.append(f"[{video_label}]setpts=PTS-STARTPTS,tpad=stop_mode=clone:stop_duration=1,"
                                f"trim=end_frame={frames}[vchunk]")
            video_label = "vchunk"
        if not want_audio:
            filter_parts = [p for p in filter_parts if "[acat]" not in p and "[aout]" not in p and ":a]" not in p]
        filter_complex = ";".join(filter_parts)
        audio_codec = ["-c:a", "aac", "-b:a", "96k" if preview else "192k"]
        if part == "all":
            command = ["ffmpeg", "-hide_banner", "-y", *inputs,
                       "-filter_complex", filter_complex,
                       "-map", f"[{video_label}]", "-map", "[aout]",
                       *(["-t", f"{output_duration:.3f}"] if overlay_inputs or cover_job else []),
                       *video_codec, *audio_codec, "-movflags", "+faststart", str(output)]
            run(command)
        else:
            maps = (["-map", f"[{video_label}]", *video_codec, "-an"] if part == "video" else
                    ["-map", "[aout]", "-t", f"{output_duration:.3f}", *audio_codec, "-vn"])
            command = ["ffmpeg", "-hide_banner", "-y", *inputs, "-filter_complex", filter_complex, *maps,
                       "-fflags", "+bitexact", "-flags:v", "+bitexact", "-flags:a", "+bitexact",
                       "-map_metadata", "-1", str(output)]
            if window is not None:
                command = [arg.replace(SHIFT_TOKEN, f"{shift:.6f}") for arg in command]
            run_cached(command, output, temp, shift)
            return
        target = getattr(args, "target_lufs", None)
        if target is not None:
            loud = normalize_loudness(output, float(target), float(getattr(args, "true_peak", -1.0)),
                                      "96k" if preview else "192k")
            print(f"Loudness: {loud['before_lufs']} → {loud['after_lufs']} LUFS (target {loud['target_lufs']}), "
                  f"true peak {loud['after_true_peak_db']} dBTP")

    print(f"Rendered{' PREVIEW (540x960, not for delivery)' if getattr(args, 'preview', False) else ''}: {output}")
    print(f"Duration after cuts: {sum(s['end'] - s['start'] for s in timeline):.2f}s")
    if overlay_job and overlay_job["overlays"]:
        print(f"Overlays: {len(overlay_job['overlays'])} (approved composition {overlay_job['composition_sha256'][:12]})")
        for note in overlay_job["module"].license_notes(overlay_job["verified"]):
            print(f"Note: {note}")
    if getattr(args, "preview", False):
        print("Next: show this preview only to check the edit; render again without --preview for the final MP4.")
    else:
        print("Next: run the validate command, then send the MP4 as an attachment in this same Claude Code chat.")


def command_assemble_voiceover(args: argparse.Namespace) -> None:
    """Clips + voiceover (or expert video + hook/B-roll) -> one intermediate MP4 for `render`.

    Runs only after: the exact subtitle version of the voice is approved (Hard Render Lock),
    the participant approved the montage table in chat (--confirm-montage-approval) and
    confirmed the clips are theirs or used with permission (--confirm-rights).
    """
    require_tool("ffmpeg")
    assembly = _media_module("voiceover_assembly")
    voice = Path(args.voice).expanduser().resolve()
    voice_info = probe_video(voice, allow_audio_only=True)
    # The subtitle lock is checked first and is never relaxed by the montage step.
    approval_path = Path(args.approval).expanduser().resolve()
    subtitle_path = Path(args.subtitles).expanduser().resolve() if args.subtitles else None
    check_render_lock(voice, approval_path, subtitle_path)
    if not args.confirm_montage_approval:
        raise CodedToolkitError("E_MONTAGE_NOT_APPROVED",
                                "Refusing to assemble without --confirm-montage-approval after the participant "
                                "approved this exact montage table in chat")
    if not args.confirm_rights:
        raise CodedToolkitError("E_RIGHTS_NOT_CONFIRMED",
                                "Refusing to assemble without --confirm-rights: the participant must say in chat "
                                "that the clips are their own or used with permission")
    plan_path = Path(args.montage).expanduser().resolve()
    plan = load_json(plan_path)
    try:
        normalised = assembly.validate_plan(plan, voice_info, probe_video,
                                            lambda clip: Path(clip).expanduser().resolve())
    except assembly.AssemblyError as exc:
        raise CodedToolkitError("E_MONTAGE_PLAN", str(exc)) from exc
    output = Path(args.output).expanduser().resolve()
    if output == voice or str(output) in normalised["clips"]:
        raise ToolkitError("Output path must not overwrite the voice or a clip")
    output.parent.mkdir(parents=True, exist_ok=True)
    run(assembly.build_command(voice, normalised, output))
    produced = probe_video(output)
    if abs(float(produced["duration_seconds"]) - normalised["duration"]) > 0.15:
        raise ToolkitError(f"Assembled duration {produced['duration_seconds']}s does not match the voice "
                           f"({normalised['duration']:.3f}s); do not use this file")
    record = assembly.derived_approval(
        load_json(approval_path), voice_sha256=sha256(voice), output_name=output.name,
        output_sha256=sha256(output), montage_sha256=assembly.plan_sha256(plan),
        approved_at=datetime.now(timezone.utc).isoformat())
    derived_path = Path(args.derived_approval).expanduser().resolve()
    write_json(derived_path, record)
    print(f"Assembled: {output} ({produced['duration_seconds']}s, {len(normalised['segments'])} segments)")
    print(f"Derived approval: {derived_path} (status {record['status']})")
    print("This is an intermediate file, not the deliverable. Next: Graphic Plan + check-graphic-plan, then "
          f"render --input {output.name} --approval {derived_path.name} (same subtitles file).")


# ---------- Cover Studio ----------

def _cover_module():
    try:
        return _media_module("cover_studio")
    except ImportError as exc:
        raise ToolkitError("Pillow is not installed. Run scripts/setup_cloud_environment.sh") from exc


def extract_frame(video: Path, at: float, output: Path) -> Path:
    require_tool("ffmpeg")
    info = probe_video(video)
    if not 0 <= at < float(info["duration_seconds"]):
        raise ToolkitError(f"Frame time {at}s is outside the video (0–{info['duration_seconds']}s)")
    output.parent.mkdir(parents=True, exist_ok=True)
    run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{at:.3f}", "-i", str(video),
         "-frames:v", "1", str(output)])
    if not output.is_file():
        raise ToolkitError(f"Could not extract a frame at {at}s")
    return output


def command_cover_frames(args: argparse.Namespace) -> None:
    """Suggest the sharpest, well-lit frames for a cover. A proposal: the participant chooses."""
    cover = _cover_module()
    from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageStat
    video = Path(args.input).expanduser().resolve()
    duration = float(probe_video(video)["duration_seconds"])
    count = max(1, min(12, args.count))
    samples = max(count * 3, 9)
    out_dir = Path(args.output_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    candidates = []
    with tempfile.TemporaryDirectory(prefix="cover-frames-") as temp_name:
        for index in range(samples):
            at = round(duration * (0.04 + 0.92 * index / max(1, samples - 1)), 2)
            frame = extract_frame(video, min(at, duration - 0.05), Path(temp_name) / f"f{index:03d}.png")
            with Image.open(frame) as image:
                small = image.convert("L").resize((270, 480))
                sharpness = ImageStat.Stat(small.filter(ImageFilter.FIND_EDGES)).var[0]
                brightness = ImageStat.Stat(small).mean[0]
            score = sharpness * (0.4 if brightness < 40 or brightness > 225 else 1.0)
            candidates.append({"at": at, "score": score, "frame": frame, "brightness": round(brightness)})
        min_gap = duration / (count * 2)
        chosen: list[dict[str, Any]] = []
        for item in sorted(candidates, key=lambda c: c["score"], reverse=True):
            if all(abs(item["at"] - c["at"]) >= min_gap for c in chosen):
                chosen.append(item)
            if len(chosen) == count:
                break
        chosen.sort(key=lambda c: c["at"])
        thumbs = []
        font = ImageFont.truetype(cover.BUILTIN_FONTS["title"], 30)
        for number, item in enumerate(chosen, start=1):
            target = out_dir / f"frame-{number:02d}.png"
            shutil.copyfile(item["frame"], target)
            item["file"] = str(target)
            with Image.open(target) as image:
                thumb = image.convert("RGB")
                thumb.thumbnail((270, 480))
                canvas = Image.new("RGB", (270, 480 + 44), (20, 20, 20))
                canvas.paste(thumb, ((270 - thumb.width) // 2, 0))
                ImageDraw.Draw(canvas).text((10, 486), f"{number}  ·  {item['at']:.1f} с", font=font, fill=(255, 255, 255))
                thumbs.append(canvas)
    sheet = Image.new("RGB", (len(thumbs) * 280 + 10, 534), (245, 245, 245))
    for number, thumb in enumerate(thumbs):
        sheet.paste(thumb, (10 + number * 280, 5))
    sheet_path = Path(args.sheet).expanduser().resolve()
    sheet_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(sheet_path)
    print(json.dumps({"sheet": str(sheet_path), "frames": [
        {"number": n, "at": c["at"], "file": c["file"], "brightness": c["brightness"]}
        for n, c in enumerate(chosen, start=1)]}, ensure_ascii=False, indent=2))
    print("Proposal only: chosen by sharpness and brightness, not by meaning. Show the sheet; the participant picks.")


def _load_cover_spec(path: Path) -> dict[str, Any]:
    cover = _cover_module()
    spec = load_json(path)
    try:
        cover.validate_spec(spec)
    except cover.CoverError as exc:
        raise CodedToolkitError("E_COVER_SPEC", str(exc)) from exc
    return spec


def command_cover(args: argparse.Namespace) -> int:
    cover = _cover_module()
    spec_path = Path(args.spec).expanduser().resolve()
    spec = _load_cover_spec(spec_path)
    try:
        tokens = cover.load_tokens(Path(args.tokens).expanduser().resolve() if args.tokens else None)
        with tempfile.TemporaryDirectory(prefix="cover-") as temp_name:
            background = spec["background"]
            image_path = None
            if background["type"] == "video_frame":
                image_path = extract_frame(Path(background["video"]).expanduser().resolve(), float(background["at"]),
                                           Path(temp_name) / "frame.png")
            elif background["type"] == "image":
                image_path = Path(background["path"]).expanduser().resolve()
                if not image_path.is_file():
                    raise cover.CoverError(f"photo not found: {background['path']}")
            image, bg, layouts = cover.render(spec, Path.cwd(), image_path, tokens)
    except cover.CoverError as exc:
        raise CodedToolkitError("E_COVER", str(exc)) from exc
    output = Path(args.output).expanduser().resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    image.save(output)
    results = cover.check_layout(spec, bg, layouts)
    guides = Path(args.guides).expanduser().resolve()
    cover.guides_image(image, spec, layouts).save(guides)
    report = Path(args.report).expanduser().resolve()
    report.write_text(cover.report_markdown(results, spec_path.name), encoding="utf-8")
    fails = [r for r in results if r["status"] == "FAIL"]
    warns = [r for r in results if r["status"] == "WARN"]
    print(f"Cover: {output}")
    print(f"Guides + grid preview: {guides}")
    print(f"Report: {report} (FAIL {len(fails)}, WARN {len(warns)})")
    for item in fails + warns:
        print(f"{item['status']}: {item['check']} — {item['detail']}")
    if fails:
        print("Fix every FAIL (cover-edit) before showing the cover.")
        return 1
    print("Show the cover and the guides sheet in chat; change anything with cover-edit, then run cover again.")
    return 0


def command_cover_edit(args: argparse.Namespace) -> None:
    cover = _cover_module()
    spec_path = Path(args.spec).expanduser().resolve()
    backup = spec_path.with_name(spec_path.stem + ".prev.json")
    if args.undo:
        if not backup.is_file():
            raise ToolkitError("Nothing to undo: no previous version of the cover spec")
        current = spec_path.read_text(encoding="utf-8")
        spec_path.write_text(backup.read_text(encoding="utf-8"), encoding="utf-8")
        backup.write_text(current, encoding="utf-8")
        print("Undone: the previous version is back (run undo again to redo).")
        return
    spec = load_json(spec_path) if spec_path.is_file() else None
    if spec is None:
        raise ToolkitError(f"Cover spec not found: {spec_path}")
    original = json.dumps(spec, ensure_ascii=False, indent=2) + "\n"
    try:
        tokens = cover.load_tokens(Path(args.tokens).expanduser().resolve() if args.tokens else None)
        changes = cover.apply_edits(spec, args.text, add=args.add, remove=args.remove, text=args.set_text,
                                    move=args.move, place=args.place, halign=args.align, size=args.size,
                                    font=args.font, color=args.color, outline=args.outline, box=args.box,
                                    width=args.width, base_dir=Path.cwd(), tokens=tokens, weight=getattr(args, "weight", None))
    except cover.CoverError as exc:
        raise CodedToolkitError("E_COVER_EDIT", str(exc)) from exc
    if not changes:
        raise ToolkitError("No change requested")
    backup.write_text(original, encoding="utf-8")
    write_json(spec_path, spec)
    print("Changed: " + "; ".join(changes))
    print("Run the cover command again to see the new preview (cover-edit --undo returns the previous version).")


def command_cover_fonts(args: argparse.Namespace) -> None:
    cover = _cover_module()
    tokens = cover.load_tokens(Path(args.tokens).expanduser().resolve() if args.tokens else None)
    rows = []
    for name, raw in sorted(cover.font_choices(tokens).items()):
        path = Path(raw).expanduser()
        rows.append({"name": name, "file": raw, "installed": path.is_file()})
    print(json.dumps(rows, ensure_ascii=False, indent=2))
    print("Library fonts (montserrat, lora, caveat, ...) take --weight 100–900; list: fonts/font_library.py list.")
    print("A participant's own .ttf/.otf file (e.g. from their design system) can be used by its path in job/.")


def command_cover_approve(args: argparse.Namespace) -> None:
    if not args.confirm_user_approval:
        raise ToolkitError("Refusing to save cover approval without --confirm-user-approval after explicit approval in chat")
    image = Path(args.cover).expanduser().resolve()
    if not image.is_file():
        raise ToolkitError(f"Cover image not found: {image}")
    record = {"version": 1, "status": "COVER_APPROVED", "cover_file": image.name, "cover_sha256": sha256(image),
              "approved_at": datetime.now(timezone.utc).isoformat(),
              "approval_basis": "explicit_user_decision_in_current_Claude_Code_chat"}
    approval = Path(args.approval).expanduser().resolve()
    write_json(approval, record)
    print(f"Cover approval saved: {approval}")


def check_cover_for_render(plan: dict[str, Any], args: argparse.Namespace, subtitles: dict[str, Any] | None,
                           cuts: list[dict[str, Any]], output_duration: float) -> dict[str, Any] | None:
    """The approved cover as the first frames of the reel: exact PNG approval, never hides subtitles."""
    cover = plan.get("cover")
    if cover is None:
        return None
    if not isinstance(cover, dict) or set(cover) - {"image", "duration"}:
        raise ToolkitError('plan "cover" must be {"image": ..., "duration": seconds}')
    duration = float(cover.get("duration", 0.6))
    if not 0.1 <= duration <= 3.0 or duration >= output_duration:
        raise ToolkitError("Cover duration must be 0.1–3.0 s and shorter than the video")
    image = Path(str(cover.get("image", ""))).expanduser().resolve()
    approval_path = Path(args.cover_approval).expanduser().resolve() if getattr(args, "cover_approval", None) else None
    if not image.is_file():
        raise ToolkitError(f"Cover image not found: {image}")
    if approval_path is None or not approval_path.is_file():
        raise ToolkitError("The cover is not approved: run cover-approve after the participant approves it in chat")
    approval = load_json(approval_path)
    if approval.get("status") != "COVER_APPROVED" or approval.get("cover_sha256") != sha256(image):
        raise ToolkitError("The cover image changed after approval. Show it again and re-approve.")
    if subtitles is not None:
        mapped = map_subtitles(subtitles, cuts)
        if mapped and float(mapped[0]["start"]) < duration - 1e-6:
            raise ToolkitError(f"The cover ({duration:.2f}s) would hide the first approved subtitle, which starts at "
                               f"{float(mapped[0]['start']):.2f}s. Shorten the cover to at most that.")
    return {"image": image, "duration": duration}


BLACK_TAIL_SECONDS = 0.5      # a black run reaching the end longer than this is a black tail
SILENT_AUDIO_DB = -50.0       # peak below this: the audio track is there but carries no voice
DURATION_TOLERANCE = 0.25     # seconds between the file and the duration the plan expects


def black_tail_seconds(path: Path, duration: float) -> float:
    """Length of the black run that reaches the very end of the video (0 when the end is not black)."""
    window = min(duration, 3.0)
    result = run(["ffmpeg", "-hide_banner", "-nostats", "-ss", f"{max(0.0, duration - window):.3f}", "-i", str(path),
                  "-an", "-vf", "blackdetect=d=0.1:pic_th=0.98:pix_th=0.02", "-f", "null", "-"], capture=True)
    tail = 0.0
    for match in re.finditer(r"black_start:([\d.]+)\s+black_end:([\d.]+)", result.stderr or ""):
        start, end = float(match.group(1)), float(match.group(2))
        if end >= window - 0.15:
            tail = max(tail, end - start)
    return round(tail, 2)


def audio_peak_db(path: Path) -> float | None:
    result = run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-vn", "-af", "volumedetect",
                  "-f", "null", "-"], capture=True)
    match = re.search(r"max_volume:\s*(-?[\d.]+|-inf) dB", result.stderr or "")
    if not match:
        return None
    return float("-inf") if match.group(1) == "-inf" else float(match.group(1))


def command_validate(args: argparse.Namespace) -> None:
    path = Path(args.input).expanduser().resolve()
    info = probe_video(path)
    video = info["video"]
    audio = info["audio"]
    duration = float(info["duration_seconds"])
    tail = black_tail_seconds(path, duration) if duration > 0 else 0.0
    peak = audio_peak_db(path) if audio is not None else None
    expected = getattr(args, "expected_duration", None)
    checks = {
        "video_stream_present": True,
        "audio_stream_present": audio is not None,
        "vertical_9_16": int(video.get("width", 0)) == 1080 and int(video.get("height", 0)) == 1920,
        "h264_video": video.get("codec_name") == "h264",
        "pixel_format_yuv420p": video.get("pix_fmt") == "yuv420p",
        "aac_audio": audio is not None and audio.get("codec_name") == "aac",
        "positive_duration": info["duration_seconds"] > 0,
        "file_nonempty": path.stat().st_size > 0,
        "no_black_tail": tail <= BLACK_TAIL_SECONDS,
        "audio_not_silent": peak is not None and peak > SILENT_AUDIO_DB,
    }
    if expected is not None:
        checks["duration_matches_plan"] = abs(duration - float(expected)) <= DURATION_TOLERANCE
    target = getattr(args, "target_lufs", None)
    loudness = measure_loudness(path) if (target is not None and audio is not None) else None
    if target is not None:
        checks["loudness_on_target"] = loudness is not None and abs(loudness["input_i"] - float(target)) <= LOUDNESS_TOLERANCE_LU
    report = {
        "file": str(path),
        "duration_seconds": info["duration_seconds"],
        "file_size_bytes": path.stat().st_size,
        "video": {
            "codec": video.get("codec_name"),
            "width": video.get("width"),
            "height": video.get("height"),
            "pixel_format": video.get("pix_fmt"),
            "frame_rate": video.get("avg_frame_rate") or video.get("r_frame_rate"),
        },
        "audio": None if audio is None else {
            "codec": audio.get("codec_name"),
            "sample_rate": audio.get("sample_rate"),
            "channels": audio.get("channels"),
        },
        "black_tail_seconds": tail,
        "audio_peak_db": None if peak is None or peak == float("-inf") else peak,
        **({"expected_duration_seconds": float(expected)} if expected is not None else {}),
        **({"loudness": {"integrated_lufs": round(loudness["input_i"], 1), "true_peak_db": round(loudness["input_tp"], 1),
                         "target_lufs": float(target)}} if loudness else {}),
        "checks": checks,
        "status": "PASS" if all(checks.values()) else "FAIL",
    }
    if args.output:
        write_json(Path(args.output), report)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if not all(checks.values()):
        raise ToolkitError("Final MP4 validation failed. Do not deliver it as finished.")


# ---------------------------------------------------------------------------
# Draft cut plan: silence detection + filler / repeat candidates
# ---------------------------------------------------------------------------

FILLERS = {
    "uk": {"е", "ее", "еее", "ееее", "м", "мм", "ммм", "емм", "ем", "еем", "а-а", "ну-у"},
    "en": {"um", "umm", "uh", "uhh", "er", "erm", "hmm", "mm", "ah"},
    "pl": {"yyy", "eee", "ym", "hmm"},
}
ALL_FILLERS = set().union(*FILLERS.values())


def parse_silencedetect(stderr: str) -> list[tuple[float, float]]:
    silences: list[tuple[float, float]] = []
    start: float | None = None
    for line in stderr.splitlines():
        m = re.search(r"silence_start:\s*(-?[\d.]+)", line)
        if m:
            start = max(0.0, float(m.group(1)))
            continue
        m = re.search(r"silence_end:\s*([\d.]+)", line)
        if m and start is not None:
            silences.append((start, float(m.group(1))))
            start = None
    if start is not None:
        silences.append((start, float("inf")))
    return silences


def tighten_segments(segments: list[dict[str, Any]], *, split_gap: float = 0.35) -> list[dict[str, Any]]:
    """Draft phrases that hug the voice, so pauses can be cut between them.

    Whisper segments often start early and end late (they swallow the silence around words), and
    one segment can hold a long pause mid-sentence. Both keep pauses out of reach of suggest-cuts,
    which never cuts inside a phrase. Here every segment with word timings is trimmed to its first
    and last word and split where the gap between two words is at least `split_gap` seconds.
    This only shapes the draft: the person still approves the subtitles. split_gap <= 0 keeps the
    original segmentation (only the bounds are trimmed).
    """
    result: list[dict[str, Any]] = []
    for segment in segments:
        words = [w for w in (segment.get("words") or []) if str(w.get("text", "")).strip()]
        if not words:
            result.append(segment)
            continue
        groups = [[words[0]]]
        for word in words[1:]:
            filler_edge = split_gap > 0 and (_is_filler(word) or _is_filler(groups[-1][-1]))
            if split_gap > 0 and float(word["start"]) - float(groups[-1][-1]["end"]) >= split_gap or filler_edge:
                groups.append([word])
            else:
                groups[-1].append(word)
        for group in groups:
            text = "".join(str(w["text"]) for w in group).strip() if len(groups) > 1 else str(segment.get("text", "")).strip()
            result.append({**segment, "start": float(group[0]["start"]), "end": float(group[-1]["end"]),
                           "text": text, "words": group})
    return result


def _is_filler(word: dict[str, Any]) -> bool:
    return _norm_word(str(word.get("text", ""))) in ALL_FILLERS


def removed_filler_spans(transcript: dict[str, Any] | None, subtitles: dict[str, Any] | None) -> list[tuple[float, float]]:
    """Filler words («еее», «um») the person deleted from the approved subtitles: their sound can go.

    tighten_segments drafts every filler as its own phrase, so deleting it at approval is one step.
    A filler still inside an approved subtitle is never touched.
    """
    if not transcript or not subtitles:
        return []
    kept = speech_segments(subtitles)
    spans = []
    for segment in transcript.get("segments", []):
        for word in segment.get("words") or []:
            if _is_filler(word):
                a, b = float(word["start"]), float(word["end"])
                if not any(x < b and y > a for x, y in kept):
                    spans.append((a, b))
    return spans


def word_gap_silences(data: dict[str, Any] | None, min_gap: float) -> list[tuple[float, float]]:
    """Pauses between phrases taken from word timings: found even when room noise hides the silence."""
    if not data:
        return []
    bounds = []
    for segment in data.get("segments", []):
        words = segment.get("words") or []
        first = float(words[0]["start"]) if words else float(segment["start"])
        last = float(words[-1]["end"]) if words else float(segment["end"])
        bounds.append((max(first, float(segment["start"])), min(last, float(segment["end"]))))
    bounds.sort()
    gaps = []
    if bounds and bounds[0][0] >= min_gap:
        gaps.append((0.0, bounds[0][0]))
    for (_, end), (start, _) in zip(bounds, bounds[1:]):
        if start - end >= min_gap:
            gaps.append((end, start))
    return gaps


def union_spans(spans: list[tuple[float, float]]) -> list[tuple[float, float]]:
    merged: list[tuple[float, float]] = []
    for a, b in sorted(spans):
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    return merged


def measure_noise_floor(source: Path) -> dict[str, float]:
    """Room noise and voice level of a recording, from 50 ms windows of its audio.

    Noise = the 10th percentile window loudness (the quietest moments), voice = the 90th.
    The silence threshold sits 8 dB above the noise and at least 12 dB below the voice,
    clamped to -55…-25 dB, so pauses are found on quiet and on noisy recordings alike.
    """
    import array
    import math
    rate = 16000
    proc = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(source), "-map", "0:a:0",
                           "-ac", "1", "-ar", str(rate), "-f", "s16le", "-"], capture_output=True)
    if proc.returncode != 0:
        raise ToolkitError(f"Could not read the audio to measure room noise: {proc.stderr.decode(errors='replace')[-800:]}")
    samples = array.array("h")
    samples.frombytes(proc.stdout[: len(proc.stdout) // 2 * 2])
    if sys.byteorder == "big":
        samples.byteswap()
    step = rate // 20
    levels = []
    for i in range(0, len(samples) - step + 1, step):
        window = samples[i:i + step]
        rms = math.sqrt(sum(v * v for v in window) / step) / 32768.0
        levels.append(20 * math.log10(rms) if rms > 1e-6 else -120.0)
    if not levels:
        raise ToolkitError("The audio is empty: cannot measure the room noise")
    levels.sort()
    noise = levels[int(len(levels) * 0.10)]
    voice = levels[min(len(levels) - 1, int(len(levels) * 0.90))]
    threshold = max(-55.0, min(-25.0, noise + 8.0, voice - 12.0))
    return {"noise_db": round(noise, 1), "voice_db": round(voice, 1), "threshold_db": round(threshold, 1)}


def resolve_noise_db(value: str | float, source: Path) -> tuple[float, str]:
    """--noise-db: a number in dB, or 'auto' to measure this recording's room noise."""
    if str(value).strip().lower() != "auto":
        return float(value), f"{float(value)} dB (задано вручну)"
    m = measure_noise_floor(source)
    return m["threshold_db"], (f"{m['threshold_db']} dB (авто: шум кімнати {m['noise_db']} dB, "
                               f"голос {m['voice_db']} dB)")


def find_pauses(source: Path, noise_db: float, min_pause: float) -> list[tuple[float, float]]:
    result = run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(source), "-map", "0:a:0",
                  "-af", f"silencedetect=noise={noise_db}dB:d={min_pause}", "-f", "null", "-"], capture=True)
    return parse_silencedetect(result.stderr or "")


def command_check_pace(args: argparse.Namespace) -> None:
    """Listen to a rendered reel and list every pause longer than the limit, before delivery."""
    require_tool("ffmpeg")
    video = Path(args.video).expanduser().resolve()
    info = probe_video(video)
    if not info["has_audio"]:
        raise ToolkitError("The video has no audio: the pace check listens to the sound")
    duration = float(info["duration_seconds"])
    noise_db, noise_note = resolve_noise_db(args.noise_db, video)
    rows = []
    for start, end in find_pauses(video, noise_db, args.max_pause):
        end = min(end, duration)
        if end >= duration - 0.05:
            if end - start <= args.max_tail:
                continue
            where = "кінець"
        elif start <= 0.05:
            where = "початок"
        else:
            where = "між фразами"
        rows.append({"start": round(start, 2), "end": round(end, 2), "length": round(end - start, 2), "where": where})
    lines = [f"# Перевірка темпу: {video.name}", "",
             f"Ліміт паузи: {args.max_pause} с. Поріг тиші: {noise_note}.", ""]
    if rows:
        lines += ["| # | Час | Довжина | Де |", "|---|---|---|---|"]
        lines += [f"| {i} | {fmt_time(r['start'])}–{fmt_time(r['end'])} | {r['length']:.2f} с | {r['where']} |"
                  for i, r in enumerate(rows, 1)]
        lines += ["", f"FAIL: {len(rows)} пауз(и) довші за {args.max_pause} с. Прибери їх у плані (cuts) і перерендери до показу."]
    else:
        lines.append(f"PASS: пауз довших за {args.max_pause} с немає.")
    text = "\n".join(lines) + "\n"
    if args.report:
        Path(args.report).expanduser().resolve().write_text(text, encoding="utf-8")
    if args.json:
        write_json(Path(args.json), {"video": video.name, "max_pause": args.max_pause, "noise_db": noise_db, "pauses": rows})
    print(text)
    if rows:
        raise SystemExit(1)


def speech_segments(data: dict[str, Any] | None) -> list[tuple[float, float]]:
    if not data:
        return []
    return [(float(s["start"]), float(s["end"])) for s in data.get("segments", [])]


def silences_to_cuts(silences: list[tuple[float, float]], duration: float, *, padding: float = 0.15,
                     min_cut: float = 0.4, protect: list[tuple[float, float]] | None = None,
                     keep_head: float = 0.0, keep_tail: float = 0.3) -> list[dict[str, Any]]:
    """Turn detected silences into cut intervals that never touch speech segments.

    Each silence is shrunk by `padding` on both sides so breaths and word endings survive.
    Any part that overlaps a protected (subtitle/transcript) segment is removed, so the
    renderer's subtitle-intersection check will accept the plan.
    """
    protect = sorted(protect or [])
    cuts: list[dict[str, Any]] = []
    for raw_start, raw_end in silences:
        start = max(raw_start + padding, keep_head)
        end = min(raw_end, duration) - padding
        if raw_end >= duration - 0.05:
            end = min(end, duration - keep_tail)
        for a, b in carve_protected(start, end, protect, padding):
            if b - a >= min_cut:
                cuts.append({"start": round(a, 3), "end": round(b, 3), "reason": "pause"})
    return merge_cuts(cuts)


def carve_protected(start: float, end: float, protect: list[tuple[float, float]],
                    padding: float) -> list[tuple[float, float]]:
    """Remove every protected (speech/subtitle) interval, plus `padding`, from [start, end]."""
    pieces = [(start, end)]
    for p_start, p_end in sorted(protect):
        next_pieces = []
        for a, b in pieces:
            if p_end <= a or p_start >= b:
                next_pieces.append((a, b))
                continue
            if p_start > a:
                next_pieces.append((a, p_start - padding))
            if p_end < b:
                next_pieces.append((p_end + padding, b))
        pieces = next_pieces
    return [(a, b) for a, b in pieces if b > a]


def merge_cuts(cuts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Sort and merge overlapping cut intervals; reasons of merged cuts are joined."""
    merged: list[dict[str, Any]] = []
    for cut in sorted(cuts, key=lambda c: c["start"]):
        if merged and cut["start"] <= merged[-1]["end"]:
            merged[-1]["end"] = max(merged[-1]["end"], cut["end"])
            reasons = merged[-1]["reason"].split("+")
            if cut["reason"] not in reasons:
                merged[-1]["reason"] = "+".join(reasons + [cut["reason"]])
        else:
            merged.append(dict(cut))
    return merged


def find_word_candidates(transcript: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Filler words and immediate repeats ("я я", "the the"): suggestions only, never auto-cut."""
    if not transcript:
        return []
    candidates = []
    previous = None
    for segment in transcript.get("segments", []):
        for word in segment.get("words") or []:
            norm = _norm_word(str(word.get("text", "")))
            if not norm:
                continue
            item = {"start": float(word["start"]), "end": float(word["end"]), "word": str(word["text"]).strip()}
            if norm in ALL_FILLERS:
                candidates.append({**item, "kind": "filler"})
            elif previous and norm == previous[0] and item["start"] - previous[1] < 1.0:
                candidates.append({**item, "kind": "repeat"})
            previous = (norm, item["end"])
    return candidates


def take_cut_proposals(analysis: dict[str, Any], subtitles: dict[str, Any] | None, duration: float, *,
                       padding: float = 0.15, min_cut: float = 0.3) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Cooperate with Take Selector (take_selector.py): turn dropped takes into draft cuts.

    A take becomes a draft cut only when the user has already removed its text from the APPROVED
    subtitles (no overlap with any approved segment) while another take of the same group is still
    subtitled. Everything else stays a listed candidate. Cuts are carved away from every approved
    subtitle segment, so the renderer's subtitle-intersection check still holds. Nothing is approved here.
    """
    segments = speech_segments(subtitles)
    cuts: list[dict[str, Any]] = []
    rows: list[dict[str, Any]] = []
    for group in analysis.get("groups", []):
        takes = group.get("takes", [])
        covered = {t["take_id"]: any(s < float(t["source_end"]) and e > float(t["source_start"]) for s, e in segments)
                   for t in takes}
        kept_elsewhere = any(covered.values())
        for take in takes:
            start, end = float(take["source_start"]), min(float(take["source_end"]), duration)
            row = {"group_id": group.get("group_id"), "take_id": take["take_id"], "start": start, "end": end,
                   "proposed_action": take.get("proposed_action", "compare"), "status": "candidate"}
            if subtitles and covered[take["take_id"]]:
                row["status"] = "in_subtitles"
            elif subtitles and kept_elsewhere:
                pieces = [(a, b) for a, b in carve_protected(start, end, segments, padding) if b - a >= min_cut]
                if pieces:
                    row["status"] = "draft_cut"
                    cuts += [{"start": round(a, 3), "end": round(b, 3), "reason": "take"} for a, b in pieces]
            rows.append(row)
    return cuts, rows


def command_suggest_cuts(args: argparse.Namespace) -> None:
    require_tool("ffmpeg")
    source = Path(args.input).expanduser().resolve()
    info = probe_video(source)
    if not info["has_audio"]:
        raise ToolkitError("The input video has no audio stream; silence detection needs audio")
    duration = float(info["duration_seconds"])
    noise_db, noise_note = resolve_noise_db(args.noise_db, source)
    silences = find_pauses(source, noise_db, args.min_silence)
    transcript = load_json(Path(args.transcript).expanduser().resolve()) if args.transcript else None
    subtitles = load_json(Path(args.subtitles).expanduser().resolve()) if args.subtitles else None
    protect = speech_segments(subtitles) or speech_segments(transcript)
    # Gaps between words of the full transcript are real silence (every spoken word is in it),
    # unlike gaps between approved subtitles, which can hide a removed take.
    fillers = removed_filler_spans(transcript, subtitles)
    silences = union_spans(silences + word_gap_silences(transcript, args.min_silence) + fillers)
    cuts = silences_to_cuts(silences, duration, padding=args.padding, min_cut=args.min_cut, protect=protect)
    take_rows: list[dict[str, Any]] = []
    if args.take_analysis:
        analysis = load_json(Path(args.take_analysis).expanduser().resolve())
        if analysis.get("analysis_type") != "transcript_based_repeated_take_detection":
            raise ToolkitError("--take-analysis expects the JSON written by take_selector.py")
        if analysis.get("source_sha256") and analysis["source_sha256"] != sha256(source):
            raise ToolkitError("Take analysis was made for a different source video. Re-run transcribe and take_selector.py.")
        take_cuts, take_rows = take_cut_proposals(analysis, subtitles, duration, padding=args.padding, min_cut=args.min_cut)
        cuts = merge_cuts(cuts + take_cuts)
    mistake_rows: list[dict[str, Any]] = []
    if args.mistakes:
        import mistake_finder  # lazy: mistake_finder imports this module
        mistakes = load_json(Path(args.mistakes).expanduser().resolve())
        if mistakes.get("analysis_type") != mistake_finder.ANALYSIS_TYPE:
            raise ToolkitError("--mistakes expects the JSON written by mistake_finder.py")
        if mistakes.get("source_sha256") and mistakes["source_sha256"] != sha256(source):
            raise ToolkitError("Mistake analysis was made for a different source video. Re-run transcribe and mistake_finder.py.")
        mistake_cuts, mistake_rows = mistake_finder.mistake_cut_proposals(mistakes, subtitles)
        cuts = merge_cuts(cuts + mistake_cuts)
    candidates = find_word_candidates(transcript)
    removed = sum(c["end"] - c["start"] for c in cuts)
    plan = {"version": 1, "fps": 30,
            "cuts": [{"start": c["start"], "end": c["end"]} for c in cuts],
            "zoom_events": [], "titles": [], "sfx": []}
    write_json(Path(args.output), plan)
    report_path = Path(args.report) if args.report else Path(args.output).with_suffix(".report.md")
    lines = [
        "# Чернетка плану склейок",
        "",
        "Автоматична пропозиція, а не погоджений монтаж. Покажи її людині й зміни за її правками.",
        f"Вихідна тривалість: {duration:.2f} с → після склейок ≈ {duration - removed:.2f} с (−{removed:.2f} с).",
        f"Параметри: тиша тихіша за {noise_note}, довше {args.min_silence} с; запас біля слів {args.padding} с.",
        (f"Слова-паразити, видалені з погоджених субтитрів, вирізаються разом із паузою навколо: {len(fillers)}." if fillers else "Слова-паразити: у погоджених субтитрах не видалено жодного (у чернетці кожне «еее» — окрема фраза)."),
        "Склейки не перетинають сегменти субтитрів" + (" (погоджені субтитри)." if subtitles else " (транскрипція)." if transcript else ": субтитрів/транскрипції не передано — перевір вручну."),
        "",
        "| # | Вирізати | Тривалість | Причина |",
        "|---|---|---|---|",
    ]
    reason_ua = {"pause": "пауза", "take": "дубль, прибраний із погоджених субтитрів",
                 "mistake": "запинка / хибний початок, прибрані з погоджених субтитрів"}
    for i, c in enumerate(cuts, start=1):
        reason = " + ".join(reason_ua.get(r, r) for r in c["reason"].split("+"))
        lines.append(f"| {i} | {fmt_time(c['start'])}–{fmt_time(c['end'])} | {c['end'] - c['start']:.2f} с | {reason} |")
    if not cuts:
        lines.append("| — | Пауз для вирізання не знайдено | — | — |")
    lines += ["", "## Слова-паразити й повтори (лише кандидати)", "",
              "Ці місця не вирізаються автоматично: вони всередині мовлення. Щоб прибрати їх, спершу зміни сегментацію субтитрів і отримай нове погодження.", ""]
    if candidates:
        for c in candidates:
            kind = "паразит" if c["kind"] == "filler" else "повтор"
            lines.append(f"- {fmt_time(c['start'])}: «{c['word']}» — {kind}")
    else:
        lines.append("- Не знайдено" + ("." if transcript else " (транскрипцію не передано)."))
    if args.take_analysis:
        status_ua = {"draft_cut": "у чернетці склейок (текст уже прибрано з погоджених субтитрів)",
                     "in_subtitles": "залишається: текст є в погоджених субтитрах",
                     "candidate": "лише кандидат (немає погоджених субтитрів або іншого дубля з субтитрами)"}
        lines += ["", "## Повторні дублі (Take Selector, лише пропозиція)", "",
                  "Дубль потрапляє в чернетку склейок лише тоді, коли людина вже прибрала його текст із субтитрів "
                  "і погодила нову версію, а інший дубль цієї групи лишився. Межі — за таймкодами слів; перевір на слух.", ""]
        if take_rows:
            for r in take_rows:
                lines.append(f"- {r['group_id']} / {r['take_id']} {fmt_time(r['start'])}–{fmt_time(r['end'])}: "
                             f"{status_ua[r['status']]}")
        else:
            lines.append("- Повторних дублів в аналізі немає.")
    if args.mistakes:
        status_ua = {"draft_cut": "у чернетці склейок (час уже поза погодженими субтитрами)",
                     "in_subtitles": "залишається: місце всередині погодженого сегмента субтитрів",
                     "candidate": "лише кандидат (погоджених субтитрів не передано)"}
        lines += ["", "## Запинки й хибні початки (Mistake Finder, лише пропозиція)", "",
                  "Місце потрапляє в чернетку склейок лише тоді, коли людина погодила його прибрати, "
                  "сегмент субтитрів поділено так, що це місце поза ним, і нову версію субтитрів погоджено.", ""]
        if mistake_rows:
            for r in mistake_rows:
                lines.append(f"- {r['id']} {fmt_time(r['start'])}–{fmt_time(r['end'])} «{r['removes']}»: {status_ua[r['status']]}")
        else:
            lines.append("- Запинок і хибних початків в аналізі немає.")
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Draft edit plan: {args.output}")
    print(f"Report for the chat: {report_path}")
    print(f"Cuts: {len(cuts)} (−{removed:.2f}s); word candidates: {len(candidates)}")


# ---------------------------------------------------------------------------
# Graphic Plan check ("План графіки «По секундах»")
# ---------------------------------------------------------------------------

FIRST_SECONDS_RE = re.compile(r"Причина[ \t]+додивитися[ \t]*[:：][ \t]*[^\s|]", re.IGNORECASE)
GRAPHIC_PLAN_HEADER = ["#", "Час", "Субтитри (золотим = виділено голосом, курсивом = Great Vibes)", "Камера / ефект"]


def parse_timecode(value: str) -> float:
    value = value.strip().replace(",", ".")
    parts = value.split(":")
    try:
        if len(parts) == 1:
            return float(parts[0])
        if len(parts) == 2:
            return int(parts[0]) * 60 + float(parts[1])
        if len(parts) == 3:
            return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
    except ValueError:
        pass
    raise ToolkitError(f"Unreadable timecode: {value!r}")


def split_md_row(line: str) -> list[str]:
    body = line.strip()
    if body.startswith("|"):
        body = body[1:]
    if body.endswith("|") and not body.endswith("\\|"):
        body = body[:-1]
    cells = re.split(r"(?<!\\)\|", body)
    return [c.strip().replace("\\|", "|") for c in cells]


def parse_graphic_plan(markdown: str) -> dict[str, Any]:
    lines = markdown.splitlines()
    for i, line in enumerate(lines):
        if line.strip().startswith("|") and i + 1 < len(lines) and re.match(r"^\s*\|?\s*:?-{2,}", lines[i + 1]):
            header = split_md_row(line)
            if header and header[0] == "#":
                rows = []
                for row_line in lines[i + 2:]:
                    if not row_line.strip().startswith("|"):
                        break
                    rows.append(split_md_row(row_line))
                return {"header": header, "rows": rows}
    raise ToolkitError("No Markdown table starting with a '#' column was found in the Graphic Plan")


def subtitle_words(text: str) -> list[str]:
    text = re.sub(r"<[^>]+>", " ", text)          # <span>, <br>
    text = re.sub(r"[*_`~]", "", text)              # bold / italic markers
    text = text.replace("—", " ").replace("–", " ")
    return [w for w in (_norm_word(t) for t in text.split()) if w]


def approved_words(data: dict[str, Any]) -> list[str]:
    words: list[str] = []
    for segment in data.get("segments", []):
        text = segment.get("text") if "text" in segment else "".join(p.get("text", "") for p in segment.get("parts", []))
        words += subtitle_words(text)
    return words


def check_graphic_plan(markdown: str, *, duration: float | None = None, subtitles: dict[str, Any] | None = None,
                       max_static: float = 4.0, hard_static: float = 6.0, tolerance: float = 0.15) -> dict[str, Any]:
    results: list[dict[str, str]] = []

    def add(level: str, message: str) -> None:
        results.append({"level": level, "message": message})

    table = parse_graphic_plan(markdown)
    header = table["header"]
    if len(header) != 4:
        add("FAIL", f"Таблиця має {len(header)} колонок, потрібно рівно 4: {' | '.join(GRAPHIC_PLAN_HEADER)}")
    elif header != GRAPHIC_PLAN_HEADER:
        add("FAIL", "Назви колонок відрізняються від стандарту: " + " | ".join(GRAPHIC_PLAN_HEADER))
    rows = table["rows"]
    if not rows:
        add("FAIL", "У таблиці немає рядків")
    intervals: list[tuple[float, float]] = []
    plan_words: list[str] = []
    for n, row in enumerate(rows, start=1):
        if len(row) != 4:
            add("FAIL", f"Рядок {n}: {len(row)} клітинок замість 4")
            continue
        number, time_cell, subtitle_cell, effect_cell = row
        if number.strip() != str(n):
            add("FAIL", f"Рядок {n}: номер «{number}», очікувався {n}")
        m = re.match(r"^\s*([\d:.,]+)\s*[–—-]\s*([\d:.,]+)\s*$", time_cell)
        if not m:
            add("FAIL", f"Рядок {n}: час «{time_cell}» не у форматі 0:00–0:03")
            continue
        start, end = parse_timecode(m.group(1)), parse_timecode(m.group(2))
        if end <= start:
            add("FAIL", f"Рядок {n}: кінець {time_cell} не пізніше за початок")
            continue
        intervals.append((start, end))
        length = end - start
        if length > hard_static + tolerance:
            add("FAIL", f"Рядок {n} ({time_cell}): {length:.1f} с без візуальної зміни (максимум {hard_static:.0f} с)")
        elif length > max_static + tolerance:
            add("WARN", f"Рядок {n} ({time_cell}): {length:.1f} с — рекомендовано зміну кожні 3–4 с")
        if not effect_cell.strip() or effect_cell.strip() in {"—", "-"}:
            add("FAIL", f"Рядок {n} ({time_cell}): не вказано камеру / ефект")
        plan_words += subtitle_words(subtitle_cell)
    if intervals:
        if intervals[0][0] > tolerance:
            add("FAIL", f"План починається з {fmt_time(intervals[0][0])}, а не з 0:00")
        for (a_start, a_end), (b_start, _), idx in zip(intervals, intervals[1:], range(2, len(intervals) + 1)):
            if b_start > a_end + tolerance:
                add("FAIL", f"Розрив між рядками {idx - 1} і {idx}: {fmt_time(a_end)}–{fmt_time(b_start)}")
            elif b_start < a_end - tolerance:
                add("FAIL", f"Рядки {idx - 1} і {idx} перекриваються: {fmt_time(b_start)} < {fmt_time(a_end)}")
        if duration is not None and abs(intervals[-1][1] - duration) > max(0.5, tolerance):
            add("FAIL", f"План закінчується на {fmt_time(intervals[-1][1])}, а відео триває {fmt_time(duration)}")
    if not FIRST_SECONDS_RE.search(markdown):
        add("WARN", "Немає блоку «Перші 3 секунди» з рядком «Причина додивитися:» — чому глядач має досидіти до кінця "
                    "і де в ролику відповідь (див. references/graphic-and-sound-plans.md)")
    if subtitles is not None:
        expected = approved_words(subtitles)
        if plan_words != expected:
            pos = next((i for i, (a, b) in enumerate(zip(plan_words, expected)) if a != b), min(len(plan_words), len(expected)))
            got = " ".join(plan_words[max(0, pos - 3):pos + 4]) or "—"
            want = " ".join(expected[max(0, pos - 3):pos + 4]) or "—"
            add("FAIL", f"Текст субтитрів у плані не збігається з погодженими (слово {pos + 1}): у плані «{got}», погоджено «{want}»")
    status = "FAIL" if any(r["level"] == "FAIL" for r in results) else "WARN" if results else "PASS"
    return {"status": status, "rows": len(rows), "intervals": intervals, "results": results}


def command_font_check(args: argparse.Namespace) -> int:
    import video_language
    try:
        language, source = video_language.resolve(args.language)
        reports = [video_language.check_font(font, language) for font in args.font]
    except video_language.VideoLanguageError as exc:
        raise ToolkitError(str(exc)) from exc
    print(f"Video language: {language} ({source}); sample: {video_language.sample_for(language)}")
    for r in reports:
        print(f"{r['status']}: {r['message']}")
    if args.output:
        write_json(Path(args.output), {"language": language, "language_source": source, "fonts": reports})
    return 1 if any(r["status"] == "FAIL" for r in reports) else 0


def output_duration(source_duration: float, plan: dict[str, Any] | None) -> float:
    if not plan:
        return source_duration
    return sum(b - a for a, b in remove_intervals(source_duration, plan.get("cuts", [])))


def command_check_graphic_plan(args: argparse.Namespace) -> int:
    markdown = Path(args.plan_md).expanduser().resolve().read_text(encoding="utf-8")
    duration = None
    if args.video:
        info = probe_video(Path(args.video).expanduser().resolve())
        plan = load_json(Path(args.edit_plan).expanduser().resolve()) if args.edit_plan else None
        # A rendered MP4 already has the cuts applied; a source video needs the edit plan.
        duration = output_duration(float(info["duration_seconds"]), plan)
    elif args.duration:
        duration = float(args.duration)
    subtitles = None
    if args.subtitles:
        subtitles = load_json(Path(args.subtitles).expanduser().resolve())
        validate_subtitle_data(subtitles)
    report = check_graphic_plan(markdown, duration=duration, subtitles=subtitles, max_static=args.max_static)
    lines = [f"# Перевірка Плану графіки: {report['status']}", "", f"Рядків: {report['rows']}" + (f"; тривалість відео: {fmt_time(duration)}" if duration else ""), ""]
    lines += [f"- {r['level']}: {r['message']}" for r in report["results"]] or ["- Усі перевірки пройдено."]
    lines += ["", "Не перевіряється автоматично: чи доречні ефекти, чи збігаються золоті слова з наголосами голосу, загальне враження."]
    text = "\n".join(lines) + "\n"
    if args.output:
        Path(args.output).parent.mkdir(parents=True, exist_ok=True)
        Path(args.output).write_text(text, encoding="utf-8")
    print(text)
    return 1 if report["status"] == "FAIL" else 0


# ---------------------------------------------------------------------------
# Contact sheet of frames
# ---------------------------------------------------------------------------

def contact_sheet_times(duration: float, intervals: list[tuple[float, float]] | None = None, every: float = 3.0) -> list[float]:
    if intervals:
        times = [(a + b) / 2 for a, b in intervals]
    else:
        if every <= 0:
            raise ToolkitError("--every must be positive")
        times = [t + every / 2 for t in _frange(0.0, duration, every)]
    return [round(min(max(0.0, t), max(0.0, duration - 0.05)), 3) for t in times]


def _frange(start: float, stop: float, step: float) -> list[float]:
    values, value = [], start
    while value < stop - 1e-9:
        values.append(value)
        value += step
    return values


def command_contact_sheet(args: argparse.Namespace) -> None:
    require_tool("ffmpeg")
    source = Path(args.input).expanduser().resolve()
    info = probe_video(source)
    duration = float(info["duration_seconds"])
    intervals = None
    if args.graphic_plan:
        markdown = Path(args.graphic_plan).expanduser().resolve().read_text(encoding="utf-8")
        intervals = check_graphic_plan(markdown)["intervals"]
    times = contact_sheet_times(duration, intervals, args.every)
    if not times:
        raise ToolkitError("No frames to extract")
    columns = max(1, min(args.columns, len(times)))
    rows = math.ceil(len(times) / columns)
    width = args.thumb_width - args.thumb_width % 2
    height = int(round(width * 16 / 9)) // 2 * 2
    font = Path(args.font)
    output = Path(args.output).expanduser().resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="contact-sheet-") as temp_name:
        temp = Path(temp_name)
        for i in range(rows * columns):
            frame = temp / f"f{i:04d}.png"
            if i < len(times):
                label = f"{i + 1}  {fmt_time(times[i])}" if intervals else fmt_time(times[i])
                vf = f"scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black"
                if font.is_file():
                    label_file = temp / f"l{i:04d}.txt"
                    label_file.write_text(label, encoding="utf-8")
                    vf += (f",drawbox=x=0:y=ih-44:w=iw:h=44:color=black@0.65:t=fill,"
                           f"drawtext=fontfile='{ffmpeg_escape_path(font)}':textfile='{ffmpeg_escape_path(label_file)}':"
                           f"fontsize=26:fontcolor=white:x=12:y=h-36")
                run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{times[i]:.3f}", "-i", str(source),
                     "-frames:v", "1", "-vf", vf, str(frame)])
            else:
                run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                     f"color=c=0x202020:s={width}x{height}", "-frames:v", "1", str(frame)])
        run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-framerate", "1", "-i", str(temp / "f%04d.png"),
             "-vf", f"tile={columns}x{rows}:padding=6:margin=6:color=0x202020", "-frames:v", "1", str(output)])
    print(f"Contact sheet: {output} ({len(times)} frames, {columns}×{rows})")
    print("Show it in the chat together with the Graphic Plan; it is a preview, not the final MP4.")


def command_fetch_drive(args: argparse.Namespace) -> int:
    try:
        return drive_fetch.run(args)
    except drive_fetch.DriveError as exc:
        raise ToolkitError(f"[{exc.code}] {exc}") from None


# ---------------------------------------------------------------------------
# Meme & GIF Studio: search, import, overlays (lazy imports; plain V1 jobs never load them)
# ---------------------------------------------------------------------------

DEFAULT_MANIFEST = ROOT / "job" / "assets" / "manifest.json"
DEFAULT_OVERLAY_APPROVAL = ROOT / "job" / "overlay-approval.json"


def _title_font_sha256(config: dict[str, Any]) -> str:
    font = Path(config.get("graphics", {}).get("font_file", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"))
    return sha256(font) if font.is_file() else "missing"


def _plan_output_duration(source: Path, plan: dict[str, Any]) -> float:
    info = probe_video(source)
    timeline = make_timeline(float(info["duration_seconds"]), plan.get("cuts", []), plan.get("zoom_events", []))
    return sum(segment["end"] - segment["start"] for segment in timeline)


@_media_errors_as_toolkit_errors
def describe_overlays(plan: dict[str, Any], source: Path, manifest: Path, config: dict[str, Any],
                      canvas: tuple[int, int], output_duration: float) -> dict[str, Any]:
    overlays = _media_module("media_overlays")
    current = overlays.describe(plan, manifest, output_duration, source_sha256=sha256(source), canvas=canvas,
                                font_sha256=_title_font_sha256(config))
    current["module"] = overlays
    return current


@_media_errors_as_toolkit_errors
def prepare_overlays(plan: dict[str, Any], source: Path, args: argparse.Namespace, config: dict[str, Any],
                     canvas: tuple[int, int], output_duration: float, output: Path) -> dict[str, Any] | None:
    """Second lock for plans with overlays; runs after the subtitle Hard Render Lock passed."""
    if not plan.get("overlays"):
        return None
    assets = _media_module("media_assets")
    assets.ensure_ignored_output(output)
    manifest = Path(getattr(args, "assets", None) or DEFAULT_MANIFEST).expanduser().resolve()
    approval = Path(getattr(args, "overlay_approval", None) or DEFAULT_OVERLAY_APPROVAL).expanduser().resolve()
    current = describe_overlays(plan, source, manifest, config, canvas, output_duration)
    current["module"].check(approval, current)
    return current


def _load_config(args: argparse.Namespace) -> dict[str, Any]:
    return load_style_config(getattr(args, "config", None))


@_media_errors_as_toolkit_errors
def command_meme_queries(args: argparse.Namespace) -> None:
    tools = _media_module("meme_tools")
    result = tools.expand_queries(args.text, emotion=args.emotion or None, lang=args.lang or None,
                                  max_variants=args.max_variants)
    print(json.dumps(result, ensure_ascii=False, indent=2))


@_media_errors_as_toolkit_errors
def command_media_providers(args: argparse.Namespace) -> None:
    providers = _media_module("media_providers")
    print(json.dumps({"providers": providers.provider_status(),
                      "note": ("GIF search needs the participant's own GIPHY key in GIPHY_API_KEY. "
                               "Without it, the participant's own files still work (asset-import).")},
                     ensure_ascii=False, indent=2))


@_media_errors_as_toolkit_errors
def command_media_search(args: argparse.Namespace) -> None:
    tools = _media_module("meme_tools")
    providers = _media_module("media_providers")
    assets = _media_module("media_assets")
    output = assets.ensure_ignored_output(Path(args.output))
    rating = args.rating or providers.default_rating()
    query_info = tools.expand_queries(args.query, emotion=args.emotion or None, lang=args.lang or None,
                                      max_variants=args.max_variants)
    registry = providers.PROVIDERS
    if args.provider:
        if args.provider not in registry:
            known = ", ".join(sorted(registry)) or "none registered"
            raise CodedToolkitError("E_PROVIDER_UNAVAILABLE", f"Unknown provider '{args.provider}' (available: {known})")
        selected = [registry[args.provider]()]
    else:
        selected = [cls() for _, cls in sorted(registry.items())]
    document = providers.search(query_info, selected, limit=args.limit, rating=rating)
    write_json(output, document)
    print(f"Search results saved: {output}")
    print(f"Results: {len(document['results'])}; provider errors: {len(document['errors'])}; rating: {rating}")
    for note in document["policy_notes"]:
        print(f"Note: {note}")


@_media_errors_as_toolkit_errors
def command_media_fetch(args: argparse.Namespace) -> None:
    fetch = _media_module("media_fetch")
    entry, duplicate = fetch.fetch_result(Path(args.results).expanduser(), args.pick, Path(args.manifest).expanduser(),
                                          confirm_user_approval=args.confirm_user_approval)
    print(json.dumps({"status": "DUPLICATE" if duplicate else "FETCHED", "asset": entry}, ensure_ascii=False, indent=2))
    print(f"Note: {entry.get('attribution') or 'no attribution'}; kept only for this job - delete with asset-cleanup.")


@_media_errors_as_toolkit_errors
def command_asset_import(args: argparse.Namespace) -> None:
    assets = _media_module("media_assets")
    entry, duplicate = assets.import_file(Path(args.file).expanduser(), Path(args.manifest).expanduser(),
                                          license_status=args.license_status, confirm_rights=args.confirm_rights,
                                          source_url=args.source_url or None, attribution=args.attribution or None)
    print(json.dumps({"status": "DUPLICATE" if duplicate else "IMPORTED", "asset": entry}, ensure_ascii=False, indent=2))
    if entry["license_status"] in {"unknown", "restricted"}:
        print("Note: rights are not confirmed for public/commercial use; confirm with the user before export.")


@_media_errors_as_toolkit_errors
def command_asset_add(args: argparse.Namespace) -> None:
    sources = _media_module("asset_sources")
    result = sources.add_asset(args.source, Path(args.manifest).expanduser(), confirm_rights=args.confirm_rights,
                               license_status=args.license_status, attribution=args.attribution or None,
                               start=args.start, end=args.end,
                               max_bytes=int(args.max_size_mb * 1024 * 1024) if args.max_size_mb else None,
                               max_seconds=args.max_duration or None)
    notes = result.pop("notes")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    for note in notes:
        print(f"Note: {note}")


@_media_errors_as_toolkit_errors
def command_asset_trim(args: argparse.Namespace) -> None:
    assets = _media_module("media_assets")
    entry, duplicate = assets.trim_asset(Path(args.manifest).expanduser(), args.asset, args.start, args.end)
    print(json.dumps({"status": "DUPLICATE" if duplicate else "TRIMMED", "asset": entry}, ensure_ascii=False, indent=2))


@_media_errors_as_toolkit_errors
def command_asset_list(args: argparse.Namespace) -> None:
    assets = _media_module("media_assets")
    report = assets.list_assets(Path(args.manifest).expanduser(), verify=args.verify)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    changed = [a["asset_id"] for a in report["assets"] if a.get("verified") is False]
    if changed:
        raise CodedToolkitError("E_ASSET_CHANGED", f"Asset files changed or missing: {', '.join(changed)}")


@_media_errors_as_toolkit_errors
def command_asset_preview(args: argparse.Namespace) -> None:
    assets = _media_module("media_assets")
    print(json.dumps(assets.preview_sheet(Path(args.manifest).expanduser(), args.asset, Path(args.output),
                                          frames=args.frames), ensure_ascii=False, indent=2))


@_media_errors_as_toolkit_errors
def command_asset_cleanup(args: argparse.Namespace) -> None:
    assets = _media_module("media_assets")
    plan = assets.cleanup_assets(Path(args.manifest).expanduser(), asset_ids=args.asset or None,
                                 all_assets=args.all, confirm_delete=args.confirm_delete)
    print(json.dumps(plan, ensure_ascii=False, indent=2))
    if plan["dry_run"]:
        print("Dry run only. Nothing was deleted. Re-run with --confirm-delete after the user agrees.")


@_media_errors_as_toolkit_errors
def command_link_check(args: argparse.Namespace) -> None:
    assets = _media_module("media_assets")
    print(json.dumps(assets.link_check(args.url), ensure_ascii=False, indent=2))


def _overlay_context(args: argparse.Namespace) -> tuple[dict[str, Any], dict[str, Any]]:
    source = Path(args.input).expanduser().resolve()
    plan = load_json(Path(args.plan).expanduser().resolve())
    if not plan.get("overlays"):
        raise CodedToolkitError("E_SCHEMA", "The edit plan has no overlays")
    config = _load_config(args)
    canvas = (config.get("canvas", {}).get("width", 1080), config.get("canvas", {}).get("height", 1920))
    current = describe_overlays(plan, source, Path(args.assets).expanduser().resolve(), config, canvas,
                                _plan_output_duration(source, plan))
    return plan, current


@_media_errors_as_toolkit_errors
def command_approve_overlays(args: argparse.Namespace) -> None:
    _, current = _overlay_context(args)
    ids = [part.strip() for part in (args.approve_ids or "").split(",") if part.strip()]
    record = current["module"].approve(Path(args.approval).expanduser().resolve(), current, ids,
                                       confirm_user_approval=args.confirm_user_approval)
    print(json.dumps({k: record[k] for k in ("status", "approved_overlay_ids", "composition_sha256", "approved_at")},
                     ensure_ascii=False, indent=2))


@_media_errors_as_toolkit_errors
def command_overlay_status(args: argparse.Namespace) -> int:
    _, current = _overlay_context(args)
    try:
        current["module"].check(Path(args.approval).expanduser().resolve(), current)
    except _media_module("media_errors").MediaError as exc:
        print(json.dumps({"status": "NOT_APPROVED", "code": exc.code, "message": exc.message,
                          "overlay_ids": current["overlay_ids"]}, ensure_ascii=False, indent=2))
        return 1
    print(json.dumps({"status": "OVERLAYS_APPROVED", "overlay_ids": current["overlay_ids"],
                      "composition_sha256": current["composition_sha256"]}, ensure_ascii=False, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Claude Code Video Editing Toolkit V1")
    sub = parser.add_subparsers(dest="command", required=True)
    fetch = sub.add_parser("fetch-drive", help="Download a video from a Google Drive 'Anyone with the link' share link")
    drive_fetch.add_arguments(fetch)
    fetch.set_defaults(func=command_fetch_drive)

    inspect = sub.add_parser("inspect", help="Read video metadata using ffprobe")
    inspect.add_argument("--input", required=True)
    inspect.add_argument("--output")
    inspect.set_defaults(func=command_inspect)

    transcribe = sub.add_parser("transcribe", help="Create a multilingual transcript with word timestamps")
    transcribe.add_argument("--input", required=True)
    transcribe.add_argument("--output", required=True)
    transcribe.add_argument("--model", default=DEFAULT_MODEL, choices=TRANSCRIBE_MODELS,
                            help=f"Default {DEFAULT_MODEL} (most accurate, ~1.6 GB on first use); "
                                 f"falls back to {FALLBACK_MODEL} if it cannot be loaded")
    transcribe.add_argument("--language", default="",
                            help="Language code (uk, en, pl...) or 'auto'. Blank: VIDEO_LANGUAGE, then the profile's "
                                 "video_language, then auto-detection")
    transcribe.add_argument("--glossary", help="Plain-text glossary: terms/names, and 'wrong -> Right' replacements")
    transcribe.add_argument("--uncertain-threshold", type=float, default=0.6, help="Words below this probability are shown [in brackets]")
    transcribe.add_argument("--review", help="Where to write the Markdown review table (default: <output>.review.md)")
    transcribe.add_argument("--split-gap", type=float, default=0.35,
                            help="Split a draft phrase where words are this far apart, so the pause can be cut (0: never split)")
    transcribe.add_argument("--whole-file", action="store_true",
                            help="One Whisper pass over the whole file (old behaviour). Default: each speech region on its "
                                 "own, so identical retakes are all kept")
    transcribe.set_defaults(func=command_transcribe)

    review = sub.add_parser("review", help="Rebuild the subtitle review table from an existing transcript")
    review.add_argument("--transcript", required=True)
    review.add_argument("--output", required=True)
    review.add_argument("--glossary")
    review.add_argument("--uncertain-threshold", type=float, default=0.6)
    review.set_defaults(func=command_review)

    suggest = sub.add_parser("suggest-cuts", help="Draft cut plan from silences (never auto-approved)")
    suggest.add_argument("--input", required=True)
    suggest.add_argument("--output", required=True, help="Draft edit plan JSON")
    suggest.add_argument("--report", help="Markdown report (default: <output>.report.md)")
    suggest.add_argument("--transcript", help="Transcript JSON: protects speech and finds filler/repeat candidates")
    suggest.add_argument("--subtitles", help="Approved subtitles JSON: cuts never intersect these segments")
    suggest.add_argument("--take-analysis", help="take_selector.py JSON: dropped takes absent from approved subtitles become draft cuts")
    suggest.add_argument("--mistakes", help="mistake_finder.py JSON: stutters/false starts outside approved subtitles become draft cuts")
    suggest.add_argument("--noise-db", default="auto",
                         help="Silence threshold in dB, or 'auto' (default): measured from this recording's room noise")
    suggest.add_argument("--min-silence", type=float, default=0.3,
                         help="Pauses from this length are cut (default 0.3 s: tight pace, nothing longer stays)")
    suggest.add_argument("--padding", type=float, default=0.15)
    suggest.add_argument("--min-cut", type=float, default=0.1)
    suggest.set_defaults(func=command_suggest_cuts)

    graphic = sub.add_parser("check-graphic-plan", help="Validate the 4-column Graphic Plan table")
    graphic.add_argument("--plan-md", required=True)
    graphic.add_argument("--subtitles", help="Approved subtitles JSON to compare the text with")
    graphic.add_argument("--video", help="Rendered MP4, or source video together with --edit-plan")
    graphic.add_argument("--edit-plan", help="Edit plan whose cuts shorten the source video")
    graphic.add_argument("--duration", type=float, help="Final duration in seconds if no video is given")
    graphic.add_argument("--max-static", type=float, default=4.0)
    graphic.add_argument("--output")
    graphic.set_defaults(func=command_check_graphic_plan)

    font_check = sub.add_parser("font-check", help="Check that installed fonts draw every letter of the video language")
    font_check.add_argument("--font", action="append", required=True, help="Font family; repeat for several fonts")
    font_check.add_argument("--language", default="", help="Language code; blank: VIDEO_LANGUAGE, then the profile's video_language")
    font_check.add_argument("--output")
    font_check.set_defaults(func=command_font_check)

    sheet = sub.add_parser("contact-sheet", help="One image with frames: one per Graphic Plan row or every N seconds")
    sheet.add_argument("--input", required=True)
    sheet.add_argument("--output", required=True)
    sheet.add_argument("--graphic-plan", help="Take one frame from the middle of each Graphic Plan row")
    sheet.add_argument("--every", type=float, default=3.0)
    sheet.add_argument("--columns", type=int, default=6)
    sheet.add_argument("--thumb-width", type=int, default=270)
    sheet.add_argument("--font", default="/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")
    sheet.set_defaults(func=command_contact_sheet)

    approve = sub.add_parser("approve", help="Store explicit approval for the exact subtitle file")
    approve.add_argument("--source", required=True)
    approve.add_argument("--subtitles")
    approve.add_argument("--approval", default="job/subtitle-approval.json")
    approve.add_argument("--no-subtitles", action="store_true")
    approve.add_argument("--confirm-user-approval", action="store_true")
    approve.add_argument("--approval-source", choices=["claude_code_chat", "video_studio_ui"], default="claude_code_chat",
                         help="Where the explicit approval was collected; default preserves Claude Code chat behavior")
    approve.set_defaults(func=command_approve)

    retime = sub.add_parser("retime", help="Change the cuts of a plan and move titles, graphics and SFX with the speech")
    retime.add_argument("--input", required=True, help="Source video (for its duration)")
    retime.add_argument("--plan", required=True)
    retime.add_argument("--cuts", required=True, help="JSON list of the new cuts (or a plan whose cuts to take)")
    retime.add_argument("--output", required=True)
    retime.set_defaults(func=command_retime)

    render = sub.add_parser("render", help="Render approved edit plan to vertical MP4")
    render.add_argument("--input", required=True)
    render.add_argument("--plan", required=True)
    render.add_argument("--subtitles")
    render.add_argument("--approval", default="job/subtitle-approval.json")
    render.add_argument("--output", required=True)
    render.add_argument("--config")
    render.add_argument("--target-lufs", type=float,
                        help="Normalise loudness after rendering (two-pass EBU R128), e.g. -14 for Instagram Reels")
    render.add_argument("--true-peak", type=float, default=-1.0, help="True-peak ceiling for --target-lufs, dBTP")
    render.add_argument("--cuts-inside-subtitles", action="store_true",
                        help="Allow cuts inside approved subtitle segments (pauses between words of one phrase). "
                             "Only together with a word check of every cut (V2 check-words on the source audio).")
    render.add_argument("--chunk-cache", action="store_true",
                        help="Render in chunks of output time and reuse unchanged chunks from job/render-cache (M9)")
    render.add_argument("--progress-file", help="With --chunk-cache: keep {total, done, reused} parts in this JSON file")
    render.add_argument("--chunk-cache-dir", help="Folder for --chunk-cache (default VIDEO-EDITING-TOOLKIT/job/render-cache)")
    render.add_argument("--chunk-seconds", type=float, default=CHUNK_SECONDS, help="Chunk length for --chunk-cache")
    render.add_argument("--preview", action="store_true",
                        help="Fast low-cost preview: same edit at 540x960, faster encoder; never a deliverable (validate refuses it)")
    render.add_argument("--assets", help="Media manifest (only for version 2 plans with overlays)")
    render.add_argument("--overlay-approval", help="Overlay approval (only for version 2 plans with overlays)")
    render.add_argument("--cover-approval", default="job/cover-approval.json",
                        help="Cover approval (only when the plan has a cover as the first frames)")
    render.set_defaults(func=command_render)

    assemble = sub.add_parser("assemble-voiceover",
                              help="Clips + approved voice (voiceover file or expert video) -> intermediate MP4 for render")
    assemble.add_argument("--voice", required=True, help="Voiceover audio file or expert video (the approved source)")
    assemble.add_argument("--montage", required=True, help="Montage plan JSON (schemas/montage-plan.schema.json)")
    assemble.add_argument("--subtitles", help="The approved subtitles file (omit for NO_SUBTITLES_APPROVED)")
    assemble.add_argument("--approval", default="job/subtitle-approval.json", help="Subtitle approval of the voice")
    assemble.add_argument("--output", default="job/assembled.mp4")
    assemble.add_argument("--derived-approval", default="job/assembled-approval.json")
    assemble.add_argument("--confirm-montage-approval", action="store_true")
    assemble.add_argument("--confirm-rights", action="store_true")
    assemble.set_defaults(func=command_assemble_voiceover)

    frames = sub.add_parser("cover-frames", help="Suggest sharp, well-lit frames for a cover (a proposal)")
    frames.add_argument("--input", required=True)
    frames.add_argument("--count", type=int, default=6)
    frames.add_argument("--output-dir", default="job/cover-frames")
    frames.add_argument("--sheet", default="job/cover-frames.png")
    frames.set_defaults(func=command_cover_frames)

    cover_cmd = sub.add_parser("cover", help="Render a Reels cover PNG from a cover spec, with guides and checks")
    cover_cmd.add_argument("--spec", default="job/cover.json")
    cover_cmd.add_argument("--output", default="job/cover.png")
    cover_cmd.add_argument("--guides", default="job/cover-guides.png")
    cover_cmd.add_argument("--report", default="job/cover-report.md")
    cover_cmd.add_argument("--tokens", help="Approved design tokens (.user-profile/design-tokens.json)")
    cover_cmd.set_defaults(func=command_cover)

    edit = sub.add_parser("cover-edit", help="Move, resize, re-font or re-colour one cover text block")
    edit.add_argument("--spec", default="job/cover.json")
    edit.add_argument("--text", help="Text block id")
    edit.add_argument("--add", help="Add a new text block with this text")
    edit.add_argument("--remove", action="store_true")
    edit.add_argument("--set-text", help="Replace the block text (\\n = new line)")
    edit.add_argument("--move", action="append", help="up|down|left|right:PIXELS, e.g. up:40 (repeatable)")
    edit.add_argument("--place", choices=["top", "middle", "bottom"], help="Inside the part visible in the grid")
    edit.add_argument("--align", choices=["left", "center", "right"])
    edit.add_argument("--size", help="120, +12, -12, x1.2 or 15%%")
    edit.add_argument("--font", help="Font name (cover-fonts) or a .ttf/.otf path")
    edit.add_argument("--weight", type=int, help="100–900: thickness for library fonts (300 thin, 600 medium, 900 bold)")
    edit.add_argument("--color", help="#RRGGBB or a design-token colour name")
    edit.add_argument("--outline", type=int)
    edit.add_argument("--box", help="Backing box colour, or off")
    edit.add_argument("--width", type=int, help="Max line width in pixels (wrapping)")
    edit.add_argument("--tokens")
    edit.add_argument("--undo", action="store_true", help="Return the previous version of the spec")
    edit.set_defaults(func=command_cover_edit)

    fonts = sub.add_parser("cover-fonts", help="List the fonts a cover can use")
    fonts.add_argument("--tokens")
    fonts.set_defaults(func=command_cover_fonts)

    cover_ok = sub.add_parser("cover-approve", help="Store explicit approval of the exact cover PNG")
    cover_ok.add_argument("--cover", default="job/cover.png")
    cover_ok.add_argument("--approval", default="job/cover-approval.json")
    cover_ok.add_argument("--confirm-user-approval", action="store_true")
    cover_ok.set_defaults(func=command_cover_approve)

    pace = sub.add_parser("check-pace", help="List pauses longer than the limit in a rendered reel (run before delivery)")
    pace.add_argument("--video", required=True)
    pace.add_argument("--max-pause", type=float, default=0.3, help="Longest pause allowed, seconds (default ~0.3)")
    pace.add_argument("--max-tail", type=float, default=0.6, help="Silence allowed at the very end, seconds")
    pace.add_argument("--noise-db", default="auto", help="Silence threshold in dB, or 'auto' (default)")
    pace.add_argument("--report", help="Markdown report path")
    pace.add_argument("--json", help="JSON with the pauses found")
    pace.set_defaults(func=command_check_pace)

    validate = sub.add_parser("validate", help="Validate final MP4 streams and format")
    validate.add_argument("--input", required=True)
    validate.add_argument("--output")
    validate.add_argument("--expected-duration", type=float,
                          help="Seconds the approved plan gives (render prints «duration after cuts»); checked ±0.25 s")
    validate.add_argument("--target-lufs", type=float, help="Check integrated loudness is within ±1.5 LU of this target")
    validate.set_defaults(func=command_validate)

    queries = sub.add_parser("meme-queries", help="Deterministic EN/UK search ideas for a reaction/emotion (no network)")
    queries.add_argument("--text", required=True)
    queries.add_argument("--emotion", default="")
    queries.add_argument("--lang", default="", choices=["", "en", "uk"])
    queries.add_argument("--max-variants", type=int, default=3)
    queries.set_defaults(func=command_meme_queries)

    provider_list = sub.add_parser("media-providers", help="Show whether GIF search is available and why")
    provider_list.set_defaults(func=command_media_providers)

    media_search = sub.add_parser("media-search", help="Search GIPHY with the participant's own key; never invents results")
    media_search.add_argument("--query", required=True)
    media_search.add_argument("--emotion", default="")
    media_search.add_argument("--lang", default="", choices=["", "en", "uk"])
    media_search.add_argument("--provider", default="")
    media_search.add_argument("--limit", type=int, default=10)
    media_search.add_argument("--rating", default="", choices=["", "g", "pg", "pg-13"],
                              help="Content rating; default from GIPHY_RATING or pg")
    media_search.add_argument("--max-variants", type=int, default=3)
    media_search.add_argument("--output", required=True, help="Inside the ignored job folder, e.g. job/search/x.json")
    media_search.set_defaults(func=command_media_search)

    media_fetch = sub.add_parser("media-fetch", help="Download ONE participant-approved search result into the job assets")
    media_fetch.add_argument("--results", required=True)
    media_fetch.add_argument("--pick", type=int, required=True, help="Rank of the approved result")
    media_fetch.add_argument("--manifest", default=str(DEFAULT_MANIFEST))
    media_fetch.add_argument("--confirm-user-approval", action="store_true",
                             help="Only after the participant saw the preview and approved this exact result")
    media_fetch.set_defaults(func=command_media_fetch)

    asset_import = sub.add_parser("asset-import", help="Validate and import a user-provided GIF/video/image into the asset store")
    asset_import.add_argument("--file", required=True)
    asset_import.add_argument("--manifest", default=str(DEFAULT_MANIFEST))
    asset_import.add_argument("--license-status", default="unknown", choices=["unknown", "restricted"])
    asset_import.add_argument("--confirm-rights", action="store_true",
                              help="Only after the user confirmed in chat that they may use this file")
    asset_import.add_argument("--source-url", default="", help="Optional https page the file came from (recorded, never fetched)")
    asset_import.add_argument("--attribution", default="")
    asset_import.set_defaults(func=command_asset_import)

    asset_add = sub.add_parser("asset-add", help=("Add an overlay asset from a local file, a Google Drive link, "
                                                  "a YouTube/TikTok video link or a direct https file link"))
    asset_add.add_argument("source", help="Local path, Drive link, YouTube/TikTok link or direct https file link")
    asset_add.add_argument("--manifest", default=str(DEFAULT_MANIFEST))
    asset_add.add_argument("--start", type=float, help="Optional: keep only from this second (with --end)")
    asset_add.add_argument("--end", type=float, help="Optional: keep only up to this second (with --start)")
    asset_add.add_argument("--license-status", default="unknown", choices=["unknown", "restricted"])
    asset_add.add_argument("--confirm-rights", action="store_true",
                           help="Only after the participant said in chat it is their own clip or they have permission")
    asset_add.add_argument("--attribution", default="")
    asset_add.add_argument("--max-size-mb", type=float, help="Download size cap (default AI_LAB_ASSET_MAX_MB or 200)")
    asset_add.add_argument("--max-duration", type=float,
                           help="YouTube/TikTok duration cap in seconds (default AI_LAB_ASSET_MAX_SECONDS or 300)")
    asset_add.set_defaults(func=command_asset_add)

    asset_trim = sub.add_parser("asset-trim", help="Create a trimmed copy of an imported GIF or video asset")
    asset_trim.add_argument("--manifest", default=str(DEFAULT_MANIFEST))
    asset_trim.add_argument("--asset", required=True)
    asset_trim.add_argument("--start", type=float, required=True)
    asset_trim.add_argument("--end", type=float, required=True)
    asset_trim.set_defaults(func=command_asset_trim)

    asset_list = sub.add_parser("asset-list", help="List imported assets, rights and attribution")
    asset_list.add_argument("--manifest", default=str(DEFAULT_MANIFEST))
    asset_list.add_argument("--verify", action="store_true", help="Re-hash files and fail if any changed")
    asset_list.set_defaults(func=command_asset_list)

    asset_preview = sub.add_parser("asset-preview", help="PNG strip of an asset's frames to show in chat before approval")
    asset_preview.add_argument("--manifest", default=str(DEFAULT_MANIFEST))
    asset_preview.add_argument("--asset", required=True)
    asset_preview.add_argument("--output", required=True)
    asset_preview.add_argument("--frames", type=int, default=4)
    asset_preview.set_defaults(func=command_asset_preview)

    asset_cleanup = sub.add_parser("asset-cleanup", help="Delete temporary asset files (dry run without --confirm-delete)")
    asset_cleanup.add_argument("--manifest", default=str(DEFAULT_MANIFEST))
    asset_cleanup.add_argument("--asset", action="append")
    asset_cleanup.add_argument("--all", action="store_true")
    asset_cleanup.add_argument("--confirm-delete", action="store_true")
    asset_cleanup.set_defaults(func=command_asset_cleanup)

    link = sub.add_parser("link-check", help="Classify a link and say whether asset-add can use it (never downloads)")
    link.add_argument("--url", required=True)
    link.set_defaults(func=command_link_check)

    for name, func, text in (("approve-overlays", command_approve_overlays,
                              "Record explicit approval of exactly the overlays in a version 2 plan"),
                             ("overlay-status", command_overlay_status,
                              "Check whether the overlay approval still matches the plan")):
        overlay = sub.add_parser(name, help=text)
        overlay.add_argument("--input", required=True, help="Source video")
        overlay.add_argument("--plan", required=True)
        overlay.add_argument("--assets", default=str(DEFAULT_MANIFEST))
        overlay.add_argument("--approval", default=str(DEFAULT_OVERLAY_APPROVAL))
        overlay.add_argument("--config")
        if name == "approve-overlays":
            overlay.add_argument("--approve-ids", required=True, help="Comma-separated overlay ids the participant approved")
            overlay.add_argument("--confirm-user-approval", action="store_true")
        overlay.set_defaults(func=func)
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    try:
        code = args.func(args)
        return int(code or 0)
    except ToolkitError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
