"""Montage assembly for the "clips + voiceover" reel type and for a hook clip at the start.

A montage plan places the participant's own clips on the timeline of ONE voice source:
- a separate voiceover file (audio only, e.g. m4a/mp3/wav), or
- an expert (talking-head) video, whose own picture can be used again with the
  special clip name "VOICE" (always synchronised with its voice).

The result is one intermediate 1080x1920 MP4 whose audio is the approved voice.
It is never a deliverable: it is the input for the normal `render` step (subtitles,
titles, overlays, SFX) under the same Hard Render Lock.

Rules enforced here (the CLI adds the subtitle lock and the explicit user confirmations):
- segments cover the voice timeline from 0 to its end without gaps or overlaps;
- every segment is at least MIN_SEGMENT seconds and fits inside its clip;
- "VOICE" segments must keep clip_in == start, so lips stay in sync with the voice;
- clip audio is muted, or kept quietly in the background (volume <= MAX_BACKGROUND_VOLUME);
- the voice level is never changed by the mix (amix normalize=0).

Pure functions only, except build_command (returns an ffmpeg argv, runs nothing).
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Callable

VOICE = "VOICE"
TOLERANCE = 0.05
MIN_SEGMENT = 0.5
MAX_SEGMENTS = 120
MAX_BACKGROUND_VOLUME = 0.3
DEFAULT_BACKGROUND_VOLUME = 0.12
CLIP_AUDIO_MODES = {"mute", "background"}

# Transitions between clips: participant-facing name -> FFmpeg xfade transition.
# "cut" (hard cut) is the default and uses no xfade. Every name below exists in FFmpeg >= 5.0.
TRANSITIONS = {
    "cut": None,
    "crossfade": "fade",          # плавне перетікання
    "dissolve": "dissolve",       # розчинення (зернисте)
    "flash_white": "fadewhite",   # білий спалах
    "dip_black": "fadeblack",     # через чорне
    "fade_grays": "fadegrays",    # через чорно-біле
    "slide_left": "slideleft",    # зсув вліво
    "slide_right": "slideright",
    "slide_up": "slideup",
    "slide_down": "slidedown",
    "smooth_left": "smoothleft",  # м'який зсув
    "smooth_right": "smoothright",
    "smooth_up": "smoothup",
    "smooth_down": "smoothdown",
    "wipe_left": "wipeleft",      # шторка
    "wipe_right": "wiperight",
    "wipe_up": "wipeup",
    "wipe_down": "wipedown",
    "circle_open": "circleopen",  # коло відкривається
    "circle_close": "circleclose",
    "zoom_in": "zoomin",          # перехід-наближення
    "blur": "hblur",              # розмиття
    "pixelize": "pixelize",       # пікселі
    "radial": "radial",           # радар
    "squeeze": "squeezev",        # стискання
}
DEFAULT_TRANSITION_SECONDS = 0.4
MIN_TRANSITION_SECONDS = 0.15
MAX_TRANSITION_SECONDS = 1.0
WIDTH, HEIGHT = 1080, 1920


class AssemblyError(ValueError):
    """Raised for an invalid montage plan; message is shown to the operator."""


def _stereo(channels: Any) -> str:
    """Filter that makes stereo WITHOUT changing the level.

    A plain mono->stereo aformat rematrixes at -3 dB; duplicating the channel keeps the voice level.
    """
    if channels == 1:
        return "pan=stereo|c0=c0|c1=c0,aformat=sample_fmts=fltp"
    return "aformat=sample_fmts=fltp:channel_layouts=stereo"


def _channels(info: dict[str, Any]) -> Any:
    audio = info.get("audio") or {}
    return audio.get("channels")


def _transition(value: Any, name: str) -> dict[str, Any]:
    """Normalise a transition: "crossfade", {"type": "crossfade", "duration": 0.4} or None (= cut)."""
    if value is None:
        return {"type": "cut", "duration": 0.0}
    if isinstance(value, str):
        value = {"type": value}
    if not isinstance(value, dict) or set(value) - {"type", "duration"}:
        raise AssemblyError(f'{name} must be a name or {{"type": ..., "duration": ...}}')
    kind = value.get("type")
    if kind not in TRANSITIONS:
        raise AssemblyError(f"{name}: unknown transition {kind!r}; use one of: {', '.join(TRANSITIONS)}")
    if kind == "cut":
        return {"type": "cut", "duration": 0.0}
    seconds = _num(value.get("duration", DEFAULT_TRANSITION_SECONDS), f"{name} duration")
    if not MIN_TRANSITION_SECONDS <= seconds <= MAX_TRANSITION_SECONDS:
        raise AssemblyError(f"{name} duration must be between {MIN_TRANSITION_SECONDS} and {MAX_TRANSITION_SECONDS}s")
    return {"type": kind, "duration": round(seconds, 3)}


def _check_transition_room(segments: list[dict[str, Any]]) -> None:
    """A transition is centred on the boundary: each side lends half of it.

    So the outgoing clip must continue d/2 past its end and the incoming clip must start d/2
    before its clip_in, and a transition may take at most half of each neighbouring segment.
    The voice timeline and every boundary stay exactly where the approved table put them.
    """
    for index, segment in enumerate(segments):
        d_in = segment["transition"]["duration"]
        d_out = segments[index + 1]["transition"]["duration"] if index + 1 < len(segments) else 0.0
        length = segment["end"] - segment["start"]
        for d, side in ((d_in, "incoming"), (d_out, "outgoing")):
            if d and d > length / 2 + 1e-9:
                raise AssemblyError(f"{segment['label']}: the {side} transition ({d:.2f}s) is longer than half "
                                    f"of this segment ({length:.2f}s); shorten it")
        if segment["clip_in"] - d_in / 2 < -1e-6:
            raise AssemblyError(f"{segment['label']}: a {d_in:.2f}s transition needs {d_in / 2:.2f}s of the clip "
                                f"before clip_in; set clip_in to at least {d_in / 2:.2f}")
        if segment["clip_in"] + length + d_out / 2 > segment["clip_duration"] + TOLERANCE:
            raise AssemblyError(f"{segment['label']}: the transition to the next clip needs {d_out / 2:.2f}s more "
                                f"of this clip than it has; pick an earlier clip_in or a shorter transition")


def _num(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise AssemblyError(f"{name} must be a number")
    return float(value)


def validate_plan(plan: dict[str, Any], voice_info: dict[str, Any],
                  probe: Callable[[Path], dict[str, Any]],
                  resolve: Callable[[str], Path]) -> dict[str, Any]:
    """Validate a montage plan against the voice source and the clip files.

    voice_info: probe result of the voice source ({duration_seconds, has_audio, video|None}).
    probe: function returning the same shape for a clip path.
    resolve: turns a clip string from the plan into a Path.
    Returns a normalised plan: {fps, clip_audio, clip_audio_volume, segments[], clips{path: info}}.
    """
    if not isinstance(plan, dict) or plan.get("version") != 1:
        raise AssemblyError('montage plan must be a JSON object with "version": 1')
    allowed = {"version", "mode", "fps", "clip_audio", "clip_audio_volume", "transition", "segments", "note"}
    unknown = set(plan) - allowed
    if unknown:
        raise AssemblyError(f"montage plan has unknown fields: {', '.join(sorted(unknown))}")
    if not voice_info.get("has_audio"):
        raise AssemblyError("the voice source has no audio stream")
    duration = float(voice_info["duration_seconds"])
    voice_has_video = bool(voice_info.get("video"))

    fps = plan.get("fps", 30)
    if isinstance(fps, bool) or not isinstance(fps, int) or not 24 <= fps <= 60:
        raise AssemblyError("fps must be an integer between 24 and 60")
    clip_audio = plan.get("clip_audio", "mute")
    if clip_audio not in CLIP_AUDIO_MODES:
        raise AssemblyError('clip_audio must be "mute" or "background"')
    volume = _num(plan.get("clip_audio_volume", DEFAULT_BACKGROUND_VOLUME), "clip_audio_volume")
    if not 0 <= volume <= MAX_BACKGROUND_VOLUME:
        raise AssemblyError(f"clip_audio_volume must be between 0 and {MAX_BACKGROUND_VOLUME} (the voice stays dominant)")

    default_transition = _transition(plan.get("transition"), "plan transition")

    segments = plan.get("segments")
    if not isinstance(segments, list) or not segments:
        raise AssemblyError("segments must be a non-empty array")
    if len(segments) > MAX_SEGMENTS:
        raise AssemblyError(f"too many segments (max {MAX_SEGMENTS})")

    clips: dict[str, dict[str, Any]] = {}
    normalised = []
    expected_start = 0.0
    ids: set[str] = set()
    for number, segment in enumerate(segments, start=1):
        label = f"segment {number}"
        if not isinstance(segment, dict):
            raise AssemblyError(f"{label} must be an object")
        extra = set(segment) - {"id", "start", "end", "clip", "clip_in", "zoom", "role", "transition", "note"}
        if extra:
            raise AssemblyError(f"{label} has unknown fields: {', '.join(sorted(extra))}")
        seg_id = str(segment.get("id", f"s{number}"))
        if seg_id in ids:
            raise AssemblyError(f"{label}: duplicate id {seg_id}")
        ids.add(seg_id)
        start = _num(segment.get("start"), f"{label} start")
        end = _num(segment.get("end"), f"{label} end")
        if abs(start - expected_start) > TOLERANCE:
            kind = "gap" if start > expected_start else "overlap"
            raise AssemblyError(f"{label} starts at {start:.2f}s but the previous one ends at {expected_start:.2f}s ({kind})")
        start = expected_start
        length = end - start
        if length < MIN_SEGMENT - 1e-9:
            raise AssemblyError(f"{label} is shorter than {MIN_SEGMENT}s")
        clip = segment.get("clip")
        if not isinstance(clip, str) or not clip.strip():
            raise AssemblyError(f"{label} needs a clip")
        clip_in = _num(segment.get("clip_in", 0.0), f"{label} clip_in")
        if clip_in < 0:
            raise AssemblyError(f"{label} clip_in must not be negative")
        zoom = _num(segment.get("zoom", 1.0), f"{label} zoom")
        if not 1.0 <= zoom <= 1.25:
            raise AssemblyError(f"{label} zoom must be between 1.0 and 1.25")
        role = segment.get("role", "main")
        if role not in {"hook", "main", "broll", "closing"}:
            raise AssemblyError(f"{label} role must be hook, main, broll or closing")

        if clip == VOICE:
            if not voice_has_video:
                raise AssemblyError(f'{label}: "VOICE" needs a voice source with a picture (an expert video)')
            if abs(clip_in - start) > 0.001:
                raise AssemblyError(f'{label}: "VOICE" must use clip_in == start ({start:.3f}) so lips stay in sync')
            clip_key = VOICE
            clip_duration = duration
        else:
            path = resolve(clip)
            clip_key = str(path)
            if clip_key not in clips:
                if not path.is_file():
                    raise AssemblyError(f"{label}: clip file not found: {clip}")
                info = probe(path)
                if not info.get("video"):
                    raise AssemblyError(f"{label}: {clip} has no video stream")
                clips[clip_key] = info
            clip_duration = float(clips[clip_key]["duration_seconds"])
        if clip_in + length > clip_duration + TOLERANCE:
            raise AssemblyError(
                f"{label}: needs {length:.2f}s from {clip_in:.2f}s, but the clip is only {clip_duration:.2f}s long")
        if "transition" in segment:
            if number == 1:
                raise AssemblyError(f"{label}: the first segment has no previous clip to transition from")
            transition = _transition(segment["transition"], f"{label} transition")
        else:
            transition = default_transition if number > 1 else {"type": "cut", "duration": 0.0}
        normalised.append({"id": seg_id, "start": round(start, 3), "end": round(end, 3), "clip": clip_key,
                           "clip_in": round(clip_in, 3), "zoom": zoom, "role": role, "transition": transition,
                           "clip_duration": clip_duration, "label": label})
        expected_start = end

    if abs(expected_start - duration) > TOLERANCE:
        raise AssemblyError(
            f"segments end at {expected_start:.2f}s but the voice is {duration:.2f}s long; cover the whole voice")
    normalised[-1]["end"] = round(duration, 3)
    _check_transition_room(normalised)
    for segment in normalised:
        segment.pop("clip_duration")
        segment.pop("label")
    return {"fps": fps, "clip_audio": clip_audio, "clip_audio_volume": volume,
            "duration": duration, "voice_channels": _channels(voice_info), "segments": normalised, "clips": clips}


def build_command(voice: Path, normalised: dict[str, Any], output: Path) -> list[str]:
    """Return the ffmpeg argv that assembles the montage. Input 0 is always the voice."""
    clip_paths = list(normalised["clips"].keys())
    index_of = {path: number for number, path in enumerate(clip_paths, start=1)}
    index_of[VOICE] = 0
    fps = normalised["fps"]
    duration = normalised["duration"]
    parts: list[str] = []
    video_labels = []
    background_labels = []
    segments = normalised["segments"]
    for number, segment in enumerate(segments):
        source = index_of[segment["clip"]]
        start = segment["clip_in"]
        length = segment["end"] - segment["start"]
        zoom = segment["zoom"]
        zoom_filter = (f",scale=ceil(iw*{zoom:.4f}/2)*2:ceil(ih*{zoom:.4f}/2)*2,crop={WIDTH}:{HEIGHT}"
                       if zoom > 1.0 else "")
        # Picture extends by half of each neighbouring transition (audio below does not).
        d_in = segment.get("transition", {}).get("duration", 0.0)
        d_out = segments[number + 1].get("transition", {}).get("duration", 0.0) if number + 1 < len(segments) else 0.0
        v_start = start - d_in / 2
        v_length = length + d_in / 2 + d_out / 2
        parts.append(
            f"[{source}:v]trim=start={v_start:.3f}:duration={v_length:.3f},setpts=PTS-STARTPTS,"
            f"scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=increase,crop={WIDTH}:{HEIGHT}{zoom_filter},"
            f"fps={fps},setsar=1,format=yuv420p[v{number}]")
        video_labels.append(f"[v{number}]")
        if normalised["clip_audio"] == "background":
            info = normalised["clips"].get(segment["clip"])
            if segment["clip"] != VOICE and info and info.get("has_audio"):
                parts.append(
                    f"[{source}:a]atrim=start={start:.3f}:duration={length:.3f},asetpts=PTS-STARTPTS,"
                    f"aresample=48000,{_stereo(_channels(info))},"
                    f"apad=whole_dur={length:.3f},volume={normalised['clip_audio_volume']:.3f}[b{number}]")
            else:
                parts.append(f"aevalsrc=0|0:s=48000:d={length:.3f},aformat=sample_fmts=fltp:channel_layouts=stereo[b{number}]")
            background_labels.append(f"[b{number}]")
    if all(segment.get("transition", {}).get("type", "cut") == "cut" for segment in segments):
        parts.append("".join(video_labels) + f"concat=n={len(video_labels)}:v=1:a=0[vout]")
    else:
        current = video_labels[0]
        for number in range(1, len(segments)):
            transition = segments[number]["transition"]
            label = "[vout]" if number == len(segments) - 1 else f"[x{number}]"
            if transition["type"] == "cut":
                parts.append(f"{current}{video_labels[number]}concat=n=2:v=1:a=0{label}")
            else:
                offset = segments[number]["start"] - transition["duration"] / 2
                parts.append(f"{current}{video_labels[number]}xfade=transition={TRANSITIONS[transition['type']]}:"
                             f"duration={transition['duration']:.3f}:offset={offset:.3f}{label}")
            current = label
    parts.append(f"[0:a]atrim=start=0:duration={duration:.3f},asetpts=PTS-STARTPTS,aresample=48000,"
                 f"{_stereo(normalised.get('voice_channels'))}[voice]")
    if background_labels:
        parts.append("".join(background_labels) + f"concat=n={len(background_labels)}:v=0:a=1[bg]")
        parts.append("[voice][bg]amix=inputs=2:duration=first:dropout_transition=0:normalize=0,"
                     "alimiter=limit=0.95:level=0:latency=1[aout]")
    else:
        parts.append("[voice]anull[aout]")
    inputs = ["-i", str(voice)]
    for path in clip_paths:
        inputs.extend(["-i", path])
    return ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *inputs,
            "-filter_complex", ";".join(parts), "-map", "[vout]", "-map", "[aout]",
            "-t", f"{duration:.3f}", "-r", str(fps),
            "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(output)]


def plan_sha256(plan: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(plan, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def derived_approval(voice_approval: dict[str, Any], *, voice_sha256: str, output_name: str,
                     output_sha256: str, montage_sha256: str, approved_at: str) -> dict[str, Any]:
    """Approval record for the assembled MP4, derived from the voice approval.

    The assembled file carries the approved voice unchanged, so the subtitle decision
    (SUBTITLES_APPROVED with the same subtitle file, or NO_SUBTITLES_APPROVED) carries over.
    """
    if voice_approval.get("status") not in {"SUBTITLES_APPROVED", "NO_SUBTITLES_APPROVED"}:
        raise AssemblyError("the voice approval has no valid status")
    if voice_approval.get("source_sha256") != voice_sha256:
        raise AssemblyError("the voice approval is for a different file")
    record = {
        "version": 1,
        "source_file": output_name,
        "source_sha256": output_sha256,
        "status": voice_approval["status"],
        "subtitle_sha256": voice_approval.get("subtitle_sha256"),
        "approved_at": approved_at,
        "approval_basis": "derived_from_explicit_user_approval_of_voice_subtitles_and_montage_table",
        "derived_from": {
            "kind": "voiceover_assembly",
            "voice_file": voice_approval.get("source_file"),
            "voice_sha256": voice_sha256,
            "voice_approved_at": voice_approval.get("approved_at"),
            "montage_plan_sha256": montage_sha256,
        },
    }
    if "subtitle_file" in voice_approval:
        record["subtitle_file"] = voice_approval["subtitle_file"]
    return record
