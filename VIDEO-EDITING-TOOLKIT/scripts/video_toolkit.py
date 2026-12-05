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

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = ROOT / "config" / "default-style.json"


class ToolkitError(RuntimeError):
    pass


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


def probe_video(path: Path) -> dict[str, Any]:
    require_tool("ffprobe")
    if not path.is_file():
        raise ToolkitError(f"Input video does not exist: {path}")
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
    if not video:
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


def command_transcribe(args: argparse.Namespace) -> None:
    source = Path(args.input).expanduser().resolve()
    info = probe_video(source)
    if not info["has_audio"]:
        raise ToolkitError("The input video has no audio stream to transcribe")
    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:
        raise ToolkitError("faster-whisper is not installed. Run scripts/setup_cloud_environment.sh") from exc

    glossary = load_glossary(Path(args.glossary).expanduser().resolve()) if args.glossary else {"terms": [], "replacements": []}
    model = WhisperModel(args.model, device="cpu", compute_type="int8")
    options: dict[str, Any] = {
        "language": args.language or None,
        "word_timestamps": True,
        "vad_filter": True,
        "beam_size": 5,
    }
    prompt = glossary_prompt(glossary)
    if prompt:
        options["initial_prompt"] = prompt
        options["hotwords"] = prompt
    try:
        segments, language_info = model.transcribe(str(source), **options)
    except TypeError:
        # Older faster-whisper without hotwords support: keep the glossary as initial_prompt only.
        options.pop("hotwords", None)
        segments, language_info = model.transcribe(str(source), **options)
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
    result = {
        "source_file": source.name,
        "source_sha256": sha256(source),
        "duration_seconds": info["duration_seconds"],
        "language": language_info.language,
        "language_probability": round(float(language_info.language_probability), 4),
        "model": args.model,
        "segments": output_segments,
        "glossary_terms": glossary["terms"],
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
        raise ToolkitError("Refusing to save approval without --confirm-user-approval after explicit user approval in chat")
    source = Path(args.source).expanduser().resolve()
    source_info = probe_video(source)
    record: dict[str, Any] = {
        "version": 1,
        "source_file": source.name,
        "source_sha256": sha256(source),
        "approved_at": datetime.now(timezone.utc).isoformat(),
        "approval_basis": "explicit_user_decision_in_current_Claude_Code_chat",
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
                raise ToolkitError(f"Subtitle segment {index} extends beyond the source video duration")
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


def map_time_to_output(value: float, cuts: list[dict[str, Any]]) -> float:
    removed = 0.0
    for cut in sorted(cuts, key=lambda x: float(x["start"])):
        start, end = float(cut["start"]), float(cut["end"])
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
            if original_start < cut_end and original_end > cut_start:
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


def subtitle_ass(data: dict[str, Any], config: dict[str, Any], cuts: list[dict[str, Any]]) -> str:
    style = config["subtitles"]
    margin_v = int(style.get("margin_v", 500))
    font_size = int(style.get("font_size", 58))
    gold_size = int(style.get("gold_font_size", font_size))
    script_size = int(style.get("script_font_size", 72))
    gold = "&H005CC9FF"  # #FFC95C in ASS BGR order
    outline = "&H00151515"
    lines = [
        "[Script Info]", "ScriptType: v4.00+", "PlayResX: 1080", "PlayResY: 1920", "WrapStyle: 2", "ScaledBorderAndShadow: yes", "",
        "[V4+ Styles]", "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Default,{style.get('font_name','DejaVu Sans')},{font_size},&H00FFFFFF,&H000000FF,{outline},&H64000000,0,0,1,3,1,2,90,90,{margin_v},1",
        f"Style: Gold,{style.get('font_name','DejaVu Sans')},{gold_size},{gold},&H000000FF,{outline},&H64000000,1,0,1,3,1,2,90,90,{margin_v},1",
        f"Style: Script,{style.get('script_font_name','Great Vibes')},{script_size},&H00FFFFFF,&H000000FF,{outline},&H64000000,0,0,1,2,1,2,90,90,{margin_v},1",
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


def make_timeline(duration: float, cuts: list[dict[str, Any]], zoom_events: list[dict[str, Any]]) -> list[dict[str, float]]:
    kept = remove_intervals(duration, cuts)
    events = sorted(zoom_events, key=lambda x: float(x["start"]))
    for event in events:
        event_start, event_end = float(event["start"]), float(event["end"])
        if event_start < 0 or event_end <= event_start or event_end > duration:
            raise ToolkitError(f"Invalid zoom event interval: {event_start}–{event_end}")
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
            zoom = 1.0
            for event in events:
                if float(event["start"]) <= midpoint < float(event["end"]):
                    zoom = float(event.get("zoom", 1.0))
            result.append({"start": start, "end": end, "zoom": zoom})
    return result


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


def command_render(args: argparse.Namespace) -> None:
    require_tool("ffmpeg")
    source = Path(args.input).expanduser().resolve()
    source_info = probe_video(source)
    if not source_info["has_audio"]:
        raise ToolkitError("V1 requires an original audio stream so that speech is preserved")
    plan_path = Path(args.plan).expanduser().resolve()
    plan = load_json(plan_path)
    if plan.get("version") != 1:
        raise ToolkitError("edit_plan.json must have version: 1")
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
    for index, event in enumerate(plan.get("sfx", []), start=1):
        at = float(event.get("at", -1))
        volume = float(event.get("volume", 0.18))
        if at < 0 or at >= output_duration or not 0 <= volume <= 1:
            raise ToolkitError(f"SFX event {index} has invalid output-timeline time or volume")
    fps = int(plan.get("fps", 30))
    config = load_json(Path(args.config).expanduser().resolve()) if args.config else load_json(DEFAULT_CONFIG)
    width, height = config.get("canvas", {}).get("width", 1080), config.get("canvas", {}).get("height", 1920)
    if (width, height) != (1080, 1920):
        raise ToolkitError("V1 currently supports the approved 1080x1920 vertical 9:16 canvas")

    output = Path(args.output).expanduser().resolve()
    if output == source:
        raise ToolkitError("Output path must not overwrite the source video")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="video-toolkit-") as temp_name:
        temp = Path(temp_name)
        filter_parts = []
        concat_labels = []
        for index, segment in enumerate(timeline):
            start, end, zoom = segment["start"], segment["end"], segment["zoom"]
            filter_parts.append(
                f"[0:v]trim=start={start:.3f}:end={end:.3f},setpts=PTS-STARTPTS,"
                f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},"
                f"scale=ceil(iw*{zoom:.4f}/2)*2:ceil(ih*{zoom:.4f}/2)*2,crop={width}:{height},"
                f"fps={fps},setsar=1[v{index}]"
            )
            filter_parts.append(
                f"[0:a]atrim=start={start:.3f}:end={end:.3f},asetpts=PTS-STARTPTS[a{index}]"
            )
            concat_labels.extend([f"[v{index}]", f"[a{index}]"])
        filter_parts.append("".join(concat_labels) + f"concat=n={len(timeline)}:v=1:a=1[vcat][acat]")

        video_label = "vcat"
        title_events = plan.get("titles", [])
        title_font = config.get("graphics", {}).get("font_file", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")
        for index, title in enumerate(title_events):
            text_path = temp / f"title-{index}.txt"
            text_path.write_text(str(title.get("text", "")), encoding="utf-8")
            if not text_path.read_text(encoding="utf-8").strip():
                continue
            position = title.get("position", "top")
            y_expr = {"top": "220", "center": "(h-text_h)/2", "bottom": "h-text_h-560"}.get(position)
            if y_expr is None:
                raise ToolkitError(f"Unsupported title position: {position}")
            title_color = str(title.get("color", "white"))
            if not all(ch.isalnum() or ch in "#@" for ch in title_color):
                raise ToolkitError(f"Unsafe title color value: {title_color}")
            font_path = Path(title_font)
            if not font_path.is_file():
                raise ToolkitError(f"Title font file is missing: {font_path}")
            next_label = f"vtitle{index}"
            filter_parts.append(
                f"[{video_label}]drawtext=textfile='{ffmpeg_escape_path(text_path)}':"
                f"fontfile='{ffmpeg_escape_path(font_path)}':fontsize={int(title.get('font_size', 70))}:"
                f"fontcolor={title_color}:borderw=4:bordercolor=black@0.75:"
                f"x=(w-text_w)/2:y={y_expr}:enable='between(t,{float(title['start']):.3f},{float(title['end']):.3f})'[{next_label}]"
            )
            video_label = next_label

        if subtitles is not None:
            ass_path = temp / "captions.ass"
            ass_path.write_text(subtitle_ass(subtitles, config, cuts), encoding="utf-8")
            next_label = "vsubtitles"
            filter_parts.append(f"[{video_label}]ass='{ffmpeg_escape_path(ass_path)}'[{next_label}]")
            video_label = next_label

        sfx_events = plan.get("sfx", [])
        inputs = ["-i", str(source)]
        for event in sfx_events:
            sfx_path = Path(event["path"]).expanduser().resolve()
            if not sfx_path.is_file():
                raise ToolkitError(f"SFX file not found: {sfx_path}")
            inputs.extend(["-i", str(sfx_path)])
        # SFX inputs follow the source (input 0) in order. Any future visual-only
        # input must be appended after these and must never be passed here.
        sfx_input_indices = list(range(1, 1 + len(sfx_events)))
        filter_parts.extend(build_audio_filter(sfx_events, sfx_input_indices))

        filter_complex = ";".join(filter_parts)
        command = ["ffmpeg", "-hide_banner", "-y", *inputs,
                   "-filter_complex", filter_complex,
                   "-map", f"[{video_label}]", "-map", "[aout]",
                   "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
                   "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(output)]
        run(command)

    print(f"Rendered: {output}")
    print(f"Duration after cuts: {sum(s['end'] - s['start'] for s in timeline):.2f}s")
    print("Next: run the validate command, then send the MP4 as an attachment in this same Claude Code chat.")


def command_validate(args: argparse.Namespace) -> None:
    path = Path(args.input).expanduser().resolve()
    info = probe_video(path)
    video = info["video"]
    audio = info["audio"]
    checks = {
        "video_stream_present": True,
        "audio_stream_present": audio is not None,
        "vertical_9_16": int(video.get("width", 0)) == 1080 and int(video.get("height", 0)) == 1920,
        "h264_video": video.get("codec_name") == "h264",
        "pixel_format_yuv420p": video.get("pix_fmt") == "yuv420p",
        "aac_audio": audio is not None and audio.get("codec_name") == "aac",
        "positive_duration": info["duration_seconds"] > 0,
        "file_nonempty": path.stat().st_size > 0,
    }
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
        pieces = [(start, end)]
        for p_start, p_end in protect:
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
        for a, b in pieces:
            if b - a >= min_cut:
                cuts.append({"start": round(a, 3), "end": round(b, 3), "reason": "pause"})
    cuts.sort(key=lambda c: c["start"])
    merged: list[dict[str, Any]] = []
    for cut in cuts:
        if merged and cut["start"] <= merged[-1]["end"]:
            merged[-1]["end"] = max(merged[-1]["end"], cut["end"])
        else:
            merged.append(cut)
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


def command_suggest_cuts(args: argparse.Namespace) -> None:
    require_tool("ffmpeg")
    source = Path(args.input).expanduser().resolve()
    info = probe_video(source)
    if not info["has_audio"]:
        raise ToolkitError("The input video has no audio stream; silence detection needs audio")
    duration = float(info["duration_seconds"])
    result = run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(source), "-map", "0:a:0",
                  "-af", f"silencedetect=noise={args.noise_db}dB:d={args.min_silence}", "-f", "null", "-"], capture=True)
    silences = parse_silencedetect(result.stderr or "")
    transcript = load_json(Path(args.transcript).expanduser().resolve()) if args.transcript else None
    subtitles = load_json(Path(args.subtitles).expanduser().resolve()) if args.subtitles else None
    protect = speech_segments(subtitles) or speech_segments(transcript)
    cuts = silences_to_cuts(silences, duration, padding=args.padding, min_cut=args.min_cut, protect=protect)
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
        f"Параметри: тиша тихіша за {args.noise_db} dB довше {args.min_silence} с; запас біля слів {args.padding} с.",
        "Склейки не перетинають сегменти субтитрів" + (" (погоджені субтитри)." if subtitles else " (транскрипція)." if transcript else ": субтитрів/транскрипції не передано — перевір вручну."),
        "",
        "| # | Вирізати | Тривалість | Причина |",
        "|---|---|---|---|",
    ]
    for i, c in enumerate(cuts, start=1):
        lines.append(f"| {i} | {fmt_time(c['start'])}–{fmt_time(c['end'])} | {c['end'] - c['start']:.2f} с | пауза |")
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
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Draft edit plan: {args.output}")
    print(f"Report for the chat: {report_path}")
    print(f"Cuts: {len(cuts)} (−{removed:.2f}s); word candidates: {len(candidates)}")


# ---------------------------------------------------------------------------
# Graphic Plan check ("План графіки «По секундах»")
# ---------------------------------------------------------------------------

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
    if subtitles is not None:
        expected = approved_words(subtitles)
        if plan_words != expected:
            pos = next((i for i, (a, b) in enumerate(zip(plan_words, expected)) if a != b), min(len(plan_words), len(expected)))
            got = " ".join(plan_words[max(0, pos - 3):pos + 4]) or "—"
            want = " ".join(expected[max(0, pos - 3):pos + 4]) or "—"
            add("FAIL", f"Текст субтитрів у плані не збігається з погодженими (слово {pos + 1}): у плані «{got}», погоджено «{want}»")
    status = "FAIL" if any(r["level"] == "FAIL" for r in results) else "WARN" if results else "PASS"
    return {"status": status, "rows": len(rows), "intervals": intervals, "results": results}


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


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Claude Code Video Editing Toolkit V1")
    sub = parser.add_subparsers(dest="command", required=True)
    inspect = sub.add_parser("inspect", help="Read video metadata using ffprobe")
    inspect.add_argument("--input", required=True)
    inspect.add_argument("--output")
    inspect.set_defaults(func=command_inspect)

    transcribe = sub.add_parser("transcribe", help="Create a multilingual transcript with word timestamps")
    transcribe.add_argument("--input", required=True)
    transcribe.add_argument("--output", required=True)
    transcribe.add_argument("--model", default="small", choices=["tiny", "base", "small", "medium"])
    transcribe.add_argument("--language", default="", help="Optional language code, e.g. en, uk, pl; leave blank for auto-detection")
    transcribe.add_argument("--glossary", help="Plain-text glossary: terms/names, and 'wrong -> Right' replacements")
    transcribe.add_argument("--uncertain-threshold", type=float, default=0.6, help="Words below this probability are shown [in brackets]")
    transcribe.add_argument("--review", help="Where to write the Markdown review table (default: <output>.review.md)")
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
    suggest.add_argument("--noise-db", type=float, default=-35.0)
    suggest.add_argument("--min-silence", type=float, default=0.6)
    suggest.add_argument("--padding", type=float, default=0.15)
    suggest.add_argument("--min-cut", type=float, default=0.3)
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
    approve.set_defaults(func=command_approve)

    render = sub.add_parser("render", help="Render approved edit plan to vertical MP4")
    render.add_argument("--input", required=True)
    render.add_argument("--plan", required=True)
    render.add_argument("--subtitles")
    render.add_argument("--approval", default="job/subtitle-approval.json")
    render.add_argument("--output", required=True)
    render.add_argument("--config")
    render.set_defaults(func=command_render)

    validate = sub.add_parser("validate", help="Validate final MP4 streams and format")
    validate.add_argument("--input", required=True)
    validate.add_argument("--output")
    validate.set_defaults(func=command_validate)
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
