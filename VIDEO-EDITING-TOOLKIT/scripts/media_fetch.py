"""Download ONE participant-approved search result into the job asset store.

Rules:
- only results from a search file written by `media-search` in this job, at most
  MAX_RESULT_AGE_SECONDS old (no long-lived cache of provider responses);
- only providers whose policy allows a job-scoped download (GIPHY: owner decision 2026-12-05,
  see 08-VIDEO-STUDIO/MEME-GIF-STUDIO/GIPHY-TERMS-REVIEW.md);
- only after the participant saw the preview and approved this exact result in chat
  (`confirm_user_approval=True`, recorded as `approved_at`);
- the media URL must be on the provider's media allowlist and is fetched through
  SecureHttpClient (HTTPS, public IPs, size limit, redirect checks);
- the file is validated like any user file and recorded with provider, source page,
  attribution, `license_status: restricted` and `retention: job`. Expiring media URLs are
  not stored in the manifest.
"""
from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


import media_assets
import media_providers
from media_errors import E_PROVIDER_POLICY, E_SCHEMA, MediaError

MAX_RESULT_AGE_SECONDS = 3600


def load_results(path: Path, *, now: datetime | None = None) -> dict[str, Any]:
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        raise MediaError(media_assets.E_INPUT_NOT_FOUND, f"Search results not found: {path.name}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise MediaError(E_SCHEMA, f"Search results are not valid JSON: {exc}") from exc
    if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("results"), list):
        raise MediaError(E_SCHEMA, "Search results must be a media-search file (version 1 with 'results')")
    try:
        searched = datetime.fromisoformat(str(data.get("searched_at")))
    except ValueError as exc:
        raise MediaError(E_SCHEMA, "Search results have no valid searched_at time") from exc
    if searched.tzinfo is None:
        searched = searched.replace(tzinfo=timezone.utc)
    age = ((now or datetime.now(timezone.utc)) - searched).total_seconds()
    if age > MAX_RESULT_AGE_SECONDS or age < -300:
        raise MediaError(media_assets.E_APPROVAL_REQUIRED,
                         "These search results are older than one hour; run media-search again and re-approve")
    return data


def pick_result(data: dict[str, Any], rank: int) -> dict[str, Any]:
    for item in data["results"]:
        if isinstance(item, dict) and item.get("rank") == rank:
            return item
    raise MediaError(E_SCHEMA, f"No result with rank {rank} in this search file")


def fetch_result(results_path: Path, rank: int, manifest_path: Path, *, confirm_user_approval: bool,
                 providers: dict[str, type[media_providers.MediaProvider]] | None = None,
                 provider_factory=None, now: datetime | None = None) -> tuple[dict[str, Any], bool]:
    if not confirm_user_approval:
        raise MediaError(media_assets.E_APPROVAL_REQUIRED,
                         "Show the preview to the participant and get explicit approval of this exact result "
                         "first, then pass --confirm-user-approval")
    data = load_results(results_path, now=now)
    item = pick_result(data, rank)
    registry = media_providers.PROVIDERS if providers is None else providers
    name = item.get("provider")
    if name not in registry:
        raise MediaError(E_PROVIDER_POLICY, f"Provider '{name}' is not registered; cannot download")
    provider = provider_factory(registry[name]) if provider_factory else registry[name]()
    if not provider.policy.allows_job_scoped_download and not provider.policy.allows_media_storage:
        raise MediaError(E_PROVIDER_POLICY, f"{name}: provider rules do not allow downloading media")
    media = item.get("media") or {}
    url = media.get("url")
    if not isinstance(url, str) or provider.media_ref(url) is None:
        raise MediaError(E_PROVIDER_POLICY, f"{name}: result has no media URL on the provider's media allowlist")
    if item.get("media_type") != "gif":
        raise MediaError(E_SCHEMA, "Only GIF results can be downloaded")

    manifest_path = Path(manifest_path)
    store = media_assets.ensure_store(manifest_path.parent)
    handle, staged_name = tempfile.mkstemp(prefix=".fetch-", suffix=".part", dir=str(store))
    os.close(handle)
    staged = Path(staged_name)
    staged.unlink()
    try:
        provider.client.download(url, staged, max_bytes=media_providers.MAX_MEDIA_BYTES)
        stamp = media_assets.now_iso()
        record = {
            "provider": name,
            "provider_asset_id": str(item.get("provider_asset_id"))[:100],
            "original_filename_sanitized": media_assets.sanitize_filename(f"{name}-{item.get('provider_asset_id')}.gif"),
            "source_page_url": item.get("source_page_url"),
            "attribution": provider.policy.attribution,
            "license_status": "restricted",
            "rights_confirmed_at": None,
            "content_rating": item.get("content_rating"),
            "retention": "job",
            "approved_at": stamp,
            "fetched_at": stamp,
        }
        return media_assets.register_download(staged, store / manifest_path.name, record, extension=".gif")
    finally:
        staged.unlink(missing_ok=True)
