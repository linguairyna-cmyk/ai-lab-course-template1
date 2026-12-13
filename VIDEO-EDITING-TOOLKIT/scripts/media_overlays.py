"""GIF / video / picture overlays for the V1 renderer (Meme & GIF Studio).

Overlays live in an edit plan with `"version": 2` (= every V1 field with the same meaning plus
`overlays`). A version-1 plan never contains overlays, so an older renderer cannot silently drop
them.

Approval model (separate from, and in addition to, the subtitle Hard Render Lock):
- `approve-overlays` records an explicit participant decision for the CURRENT overlay
  composition. `--approve-ids` must equal exactly the set of overlay ids in the plan.
- The approval is bound to `composition_sha256`: overlays (all fields after defaults, in order),
  cuts, zoom events, fps, canvas, effective title parameters (incl. font file content),
  source SHA-256, the SHA-256 of every used asset and the overlay renderer version.
- Rendering refuses when ids differ (E_OVERLAY_NOT_APPROVED / E_APPROVAL_STALE) or the hash
  differs (E_APPROVAL_STALE, with the changed components named).
Subtitles are not part of this hash: they keep their own approval. Overlays are always muted.

This module never imports video_toolkit; the caller passes the data it needs.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import media_assets
from media_errors import E_SCHEMA, MediaError

E_OVERLAY_NOT_APPROVED = "E_OVERLAY_NOT_APPROVED"
E_OVERLAY_APPROVAL_INCOMPLETE = "E_OVERLAY_APPROVAL_INCOMPLETE"
E_APPROVAL_STALE = "E_APPROVAL_STALE"
E_OVERLAY_TIMING = "E_OVERLAY_TIMING"

OVERLAY_RENDERER = 1
TITLE_RENDERER = 1  # must change whenever video_toolkit.command_render changes how titles are drawn
MAX_OVERLAYS = 20
MAX_VISIBLE = 3
MAX_OVERLAY_SECONDS = 30.0
ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
MODES = ("picture_in_picture", "full_screen")
POSITIONS = ("top_left", "top_center", "top_right", "center_left", "center", "center_right",
             "bottom_left", "bottom_center", "bottom_right")
FIELDS = {"id", "asset_id", "start", "end", "mode", "position", "margin_px", "scale", "fit", "opacity",
          "loop", "asset_offset", "audio"}
TITLE_Y = {"top": "220", "center": "(h-text_h)/2", "bottom": "h-text_h-560"}
DEFAULT_FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"


def _r(value: float) -> float:
    return round(float(value) + 0.0, 3)


def _number(value: Any, name: str, index: int) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise MediaError(E_SCHEMA, f"Overlay {index}: '{name}' must be a number")
    return float(value)


def normalize_overlays(overlays: Any, entries: dict[str, dict[str, Any]], output_duration: float) -> list[dict[str, Any]]:
    """Validate overlay events (output timeline) and apply defaults. Order = z-order."""
    if not isinstance(overlays, list) or not overlays:
        raise MediaError(E_SCHEMA, "'overlays' must be a non-empty list in a version 2 edit plan")
    if len(overlays) > MAX_OVERLAYS:
        raise MediaError(E_SCHEMA, f"At most {MAX_OVERLAYS} overlays per plan")
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, raw in enumerate(overlays, start=1):
        if not isinstance(raw, dict):
            raise MediaError(E_SCHEMA, f"Overlay {index} must be an object")
        unknown = sorted(set(raw) - FIELDS)
        if unknown:
            raise MediaError(E_SCHEMA, f"Overlay {index}: unknown field(s) {', '.join(unknown)}")
        overlay_id = raw.get("id")
        if not isinstance(overlay_id, str) or not ID_RE.match(overlay_id):
            raise MediaError(E_SCHEMA, f"Overlay {index}: 'id' must match {ID_RE.pattern}")
        if overlay_id in seen:
            raise MediaError(E_SCHEMA, f"Duplicate overlay id: {overlay_id}")
        seen.add(overlay_id)
        asset_id = raw.get("asset_id")
        if asset_id not in entries:
            raise MediaError(media_assets.E_UNKNOWN_ASSET, f"Overlay {overlay_id}: asset {asset_id} is not an active asset")
        entry = entries[asset_id]
        start, end = _number(raw.get("start"), "start", index), _number(raw.get("end"), "end", index)
        if start < 0 or end <= start or end > output_duration + 1e-6:
            raise MediaError(E_OVERLAY_TIMING, f"Overlay {overlay_id}: needs 0 <= start < end <= {output_duration:.3f}s "
                                               "(output timeline, after cuts)")
        if end - start > MAX_OVERLAY_SECONDS:
            raise MediaError(E_OVERLAY_TIMING, f"Overlay {overlay_id}: longer than {MAX_OVERLAY_SECONDS:.0f}s")
        mode = raw.get("mode", "picture_in_picture")
        if mode not in MODES:
            raise MediaError(E_SCHEMA, f"Overlay {overlay_id}: mode must be one of {', '.join(MODES)}")
        position = raw.get("position", "bottom_right")
        if position not in POSITIONS:
            raise MediaError(E_SCHEMA, f"Overlay {overlay_id}: unsupported position '{position}'")
        margin = raw.get("margin_px", 40)
        if isinstance(margin, bool) or not isinstance(margin, int) or not 0 <= margin <= 300:
            raise MediaError(E_SCHEMA, f"Overlay {overlay_id}: margin_px must be an integer 0-300")
        scale = _number(raw.get("scale", 0.32), "scale", index)
        if not 0.10 <= scale <= 1.0:
            raise MediaError(E_SCHEMA, f"Overlay {overlay_id}: scale must be 0.10-1.00 (share of canvas width)")
        fit = raw.get("fit", "contain")
        if fit not in ("contain", "cover"):
            raise MediaError(E_SCHEMA, f"Overlay {overlay_id}: fit must be contain or cover")
        opacity = _number(raw.get("opacity", 1.0), "opacity", index)
        if not 0.10 <= opacity <= 1.0:
            raise MediaError(E_SCHEMA, f"Overlay {overlay_id}: opacity must be 0.10-1.00")
        media_type = entry["media_type"]
        loop = raw.get("loop", media_type == "gif")
        if not isinstance(loop, bool):
            raise MediaError(E_SCHEMA, f"Overlay {overlay_id}: loop must be true or false")
        offset = _number(raw.get("asset_offset", 0.0), "asset_offset", index)
        duration = entry.get("duration_seconds")
        if offset < 0 or (duration and offset >= float(duration)) or (media_type == "image" and offset):
            raise MediaError(E_SCHEMA, f"Overlay {overlay_id}: asset_offset must be >= 0 and inside the asset")
        if raw.get("audio", "muted") != "muted":
            raise MediaError(E_SCHEMA, f"Overlay {overlay_id}: only audio 'muted' is supported")
        result.append({
            "id": overlay_id, "asset_id": asset_id, "start": _r(start), "end": _r(end), "mode": mode,
            "position": position if mode == "picture_in_picture" else "center",
            "margin_px": margin if mode == "picture_in_picture" else 0,
            "scale": round(scale, 4) if mode == "picture_in_picture" else 1.0,
            "fit": fit if mode == "full_screen" else "contain",
            "opacity": round(opacity, 4), "loop": loop if media_type != "image" else True,
            "asset_offset": _r(offset), "audio": "muted",
        })
    for item in result:
        visible = sum(1 for other in result if other["start"] < item["end"] and item["start"] < other["end"])
        if visible > MAX_VISIBLE:
            raise MediaError(E_OVERLAY_TIMING, f"More than {MAX_VISIBLE} overlays visible at once around {item['start']}s")
    return result


def title_params(title: dict[str, Any], font_sha256: str) -> dict[str, Any] | None:
    """Effective title parameters as drawn by video_toolkit.command_render (defaults applied)."""
    text = str(title.get("text", ""))
    if not text.strip():
        return None
    position = title.get("position", "top")
    return {"text": text, "start": _r(title.get("start", 0)), "end": _r(title.get("end", 0)),
            "position": position, "x_expr": "(w-text_w)/2", "y_expr": TITLE_Y.get(position, "?"),
            "font_size": int(title.get("font_size", 70)), "font_color": str(title.get("color", "white")),
            "font_file_sha256": font_sha256, "border_w": 4, "border_color": "black@0.75", "box": "none"}


def _sorted_intervals(items: Any, keys: tuple[str, ...]) -> list[dict[str, Any]]:
    out = []
    for item in items or []:
        out.append({k: (_r(item[k]) if isinstance(item.get(k), (int, float)) else item.get(k)) for k in keys})
    return sorted(out, key=lambda x: (x.get("start") or 0, x.get("end") or 0))


def _zoom_events(items: Any) -> list[dict[str, Any]]:
    """Zoom events as the approval sees them. A camera move changes the picture under the overlays,
    so it is part of the digest; plain zooms keep exactly the old form (old approvals stay valid)."""
    out = _sorted_intervals(items, ("start", "end", "zoom"))
    for row, item in zip(out, sorted(items or [], key=lambda x: (x.get("start") or 0, x.get("end") or 0))):
        for key in ("move", "anchor", "from_anchor"):
            if key in item:
                row[key] = item[key]
    return out


def _digest(value: Any) -> str:
    text = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def composition(plan: dict[str, Any], overlays: list[dict[str, Any]], *, source_sha256: str,
                assets: dict[str, str], canvas: tuple[int, int], font_sha256: str) -> dict[str, Any]:
    """Canonical composition and its components. `assets`: asset_id -> sha256 for used assets."""
    titles = [t for t in (title_params(t, font_sha256) for t in plan.get("titles", []) or []) if t]
    used = sorted({o["asset_id"] for o in overlays})
    body = {
        "overlay_renderer": OVERLAY_RENDERER,
        "source_sha256": source_sha256,
        "canvas": {"width": canvas[0], "height": canvas[1]},
        "fps": int(plan.get("fps", 30)),
        "cuts": _sorted_intervals(plan.get("cuts"), ("start", "end")),
        "zoom_events": _zoom_events(plan.get("zoom_events")),
        "title_renderer": TITLE_RENDERER,
        "titles": titles,
        "overlays": overlays,
        "overlay_ids": sorted(o["id"] for o in overlays),
        "assets": [{"asset_id": a, "sha256": assets[a]} for a in used],
    }
    components = {
        "source_sha256": source_sha256,
        "canvas": body["canvas"],
        "fps": body["fps"],
        "cuts_sha256": _digest(body["cuts"]),
        "zoom_events_sha256": _digest(body["zoom_events"]),
        "title_renderer": TITLE_RENDERER,
        "titles_sha256": _digest(titles),
        "overlays_sha256": _digest(overlays),
        "assets": body["assets"],
        "overlay_renderer": OVERLAY_RENDERER,
    }
    return {"composition_sha256": _digest(body), "components": components, "overlay_ids": body["overlay_ids"]}


def resolve(plan: dict[str, Any], manifest_path: Path, output_duration: float) -> tuple[list[dict[str, Any]], dict[str, tuple[dict[str, Any], Path]]]:
    """Normalised overlays plus verified (entry, path) for every used asset (fresh hash check)."""
    if plan.get("version") != 2:
        raise MediaError(E_SCHEMA, "Overlays need an edit plan with \"version\": 2")
    manifest_path = Path(manifest_path)
    manifest = media_assets.load_manifest(manifest_path)
    entries = {e["asset_id"]: e for e in manifest["assets"] if e.get("status", "active") == "active"}
    overlays = normalize_overlays(plan.get("overlays"), entries, output_duration)
    verified = {}
    for asset_id in sorted({o["asset_id"] for o in overlays}):
        verified[asset_id] = media_assets.verified_asset(manifest_path, asset_id)
    return overlays, verified


def describe(plan: dict[str, Any], manifest_path: Path, output_duration: float, *, source_sha256: str,
             canvas: tuple[int, int], font_sha256: str) -> dict[str, Any]:
    overlays, verified = resolve(plan, manifest_path, output_duration)
    comp = composition(plan, overlays, source_sha256=source_sha256,
                       assets={a: v[0]["sha256"] for a, v in verified.items()}, canvas=canvas, font_sha256=font_sha256)
    return {"overlays": overlays, "verified": verified, **comp}


def approve(approval_path: Path, current: dict[str, Any], approve_ids: list[str], *, confirm_user_approval: bool) -> dict[str, Any]:
    if not confirm_user_approval:
        raise MediaError(media_assets.E_APPROVAL_REQUIRED, "Show every overlay (asset preview, time, position) to the "
                                                           "participant and get explicit approval, then pass "
                                                           "--confirm-user-approval")
    if len(set(approve_ids)) != len(approve_ids):
        raise MediaError(E_SCHEMA, "Duplicate ids in --approve-ids")
    wanted, have = set(current["overlay_ids"]), set(approve_ids)
    if wanted != have:
        missing, extra = sorted(wanted - have), sorted(have - wanted)
        raise MediaError(E_OVERLAY_APPROVAL_INCOMPLETE,
                         "Approval must list exactly the overlays in the plan. "
                         f"Not approved: {', '.join(missing) or '-'}; not in plan: {', '.join(extra) or '-'}. "
                         "Remove rejected overlays from the plan first. Nothing was written.")
    record = {
        "version": 1,
        "status": "OVERLAYS_APPROVED",
        "overlay_renderer": OVERLAY_RENDERER,
        "composition_sha256": current["composition_sha256"],
        "components": current["components"],
        "approved_overlay_ids": sorted(have),
        "approved_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "approval_basis": "explicit_participant_decision_in_current_Claude_Code_chat",
    }
    approval_path = Path(approval_path)
    approval_path.parent.mkdir(parents=True, exist_ok=True)
    approval_path.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return record


def stale_components(old: dict[str, Any], new: dict[str, Any]) -> list[str]:
    names = {"source_sha256": "source video", "canvas": "canvas", "fps": "fps", "cuts_sha256": "cuts",
             "zoom_events_sha256": "zoom events", "title_renderer": "title renderer", "titles_sha256": "titles",
             "overlays_sha256": "overlays", "assets": "asset files", "overlay_renderer": "overlay renderer"}
    return [label for key, label in names.items() if old.get(key) != new.get(key)]


def check(approval_path: Path, current: dict[str, Any]) -> dict[str, Any]:
    """Raise unless the stored approval matches the current composition exactly."""
    approval_path = Path(approval_path)
    if not approval_path.is_file():
        raise MediaError(E_OVERLAY_NOT_APPROVED, "The plan has overlays but no overlay approval exists. Show them to the "
                                                 "participant and run approve-overlays first.")
    try:
        record = json.loads(approval_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise MediaError(E_SCHEMA, f"Overlay approval is not valid JSON: {exc}") from exc
    if not isinstance(record, dict) or record.get("status") != "OVERLAYS_APPROVED":
        raise MediaError(E_OVERLAY_NOT_APPROVED, "Overlay approval has no OVERLAYS_APPROVED status")
    approved = record.get("approved_overlay_ids")
    if not isinstance(approved, list):
        raise MediaError(E_SCHEMA, "Overlay approval has no approved_overlay_ids list")
    plan_ids, approved_ids = set(current["overlay_ids"]), set(approved)
    if plan_ids - approved_ids:
        raise MediaError(E_OVERLAY_NOT_APPROVED, f"Overlay(s) not approved: {', '.join(sorted(plan_ids - approved_ids))}")
    if approved_ids - plan_ids:
        raise MediaError(E_APPROVAL_STALE, "The overlay set changed since approval; re-approve the overlays")
    if record.get("composition_sha256") != current["composition_sha256"]:
        changed = stale_components(record.get("components") or {}, current["components"])
        raise MediaError(E_APPROVAL_STALE, f"Overlay approval is stale ({', '.join(changed) or 'composition'} changed); "
                                           "show the new version and re-approve the overlays")
    return record


# ----------------------------------------------------------------------------- FFmpeg graph


def _position(item: dict[str, Any]) -> str:
    if item["mode"] == "full_screen":
        return "(W-w)/2:(H-h)/2"
    m = item["margin_px"]
    vertical, _, horizontal = item["position"].partition("_")
    if item["position"] == "center":
        vertical, horizontal = "center", "center"
    x = {"left": f"{m}", "center": "(W-w)/2", "right": f"W-w-{m}"}[horizontal]
    y = {"top": f"{m}", "center": "(H-h)/2", "bottom": f"H-h-{m}"}[vertical]
    return f"{x}:{y}"


def build_graph(overlays: list[dict[str, Any]], verified: dict[str, tuple[dict[str, Any], Path]], *,
                first_input: int, video_label: str, width: int, height: int, fps: int) -> tuple[list[str], list[str], str]:
    """Return (extra ffmpeg input args, filter chains, new video label). Video only: audio is untouched."""
    inputs: list[str] = []
    parts: list[str] = []
    label = video_label
    for number, item in enumerate(overlays):
        entry, path = verified[item["asset_id"]]
        index = first_input + number
        duration = item["end"] - item["start"]
        read_for = item["asset_offset"] + duration + 1.0
        if entry["media_type"] == "image":
            inputs += ["-loop", "1", "-t", f"{read_for:.3f}"]
        elif entry["media_type"] == "gif":
            inputs += (["-ignore_loop", "0", "-t", f"{read_for:.3f}"] if item["loop"] else [])
        else:
            inputs += (["-stream_loop", "-1", "-t", f"{read_for:.3f}"] if item["loop"] else [])
            if entry["container"] == "webm" and entry.get("codec") == "vp9" and entry.get("has_alpha"):
                inputs += ["-c:v", "libvpx-vp9"]
        inputs += ["-i", str(path)]
        if item["mode"] == "full_screen":
            if item["fit"] == "cover":
                size = f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height}"
            else:
                size = f"scale={width}:{height}:force_original_aspect_ratio=decrease"
        else:
            box_w = max(2, int(round(item["scale"] * width)) // 2 * 2)
            size = f"scale={box_w}:{height}:force_original_aspect_ratio=decrease"
        chain = (f"[{index}:v]trim=start={item['asset_offset']:.3f}:duration={duration:.3f},setpts=PTS-STARTPTS,"
                 f"fps={fps},format=rgba,{size},scale=trunc(iw/2)*2:trunc(ih/2)*2,setsar=1")
        if item["opacity"] < 1.0:
            chain += f",colorchannelmixer=aa={item['opacity']:.4f}"
        chain += f",setpts=PTS+{item['start']:.3f}/TB[ov{number}]"
        parts.append(chain)
        out = f"vov{number}"
        parts.append(f"[{label}][ov{number}]overlay={_position(item)}:eof_action=pass:format=auto:"
                     f"enable='between(t,{item['start']:.3f},{item['end']:.3f})'[{out}]")
        label = out
    return inputs, parts, label


def license_notes(verified: dict[str, tuple[dict[str, Any], Path]]) -> list[str]:
    notes = []
    for asset_id, (entry, _) in sorted(verified.items()):
        status = entry.get("license_status")
        if entry.get("attribution"):
            notes.append(f"{asset_id}: {entry['attribution']} ({entry.get('source_page_url') or 'no source page'})")
        if status in {"unknown", "restricted"}:
            notes.append(f"{asset_id}: rights status '{status}' - the participant decides on public/commercial use")
    return notes
