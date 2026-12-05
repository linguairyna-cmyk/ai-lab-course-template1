"""Media search provider adapters, a guarded HTTP client and the search service.

Design rules:
- provider-specific response shapes never leave the adapter: every result is normalised;
- each provider declares a ProviderPolicy taken from its published rules, and the search
  service obeys it (exact user query only, keep provider order, no mixing);
- no results are ever invented: an unavailable provider is an error, not an empty list;
- network access only over HTTPS to allow-listed hosts, every redirect re-validated,
  public IP addresses only, bounded response sizes, short timeouts, no secrets in errors.

GIPHY is the only registered provider. Every participant uses their OWN key from the
environment variable GIPHY_API_KEY (never committed, never pasted into chat). Without a key
search reports E_PROVIDER_UNAVAILABLE and the participant's own files still work.

GIPHY's published developer rules were reviewed on 2026-12-02 (see
08-VIDEO-STUDIO/MEME-GIF-STUDIO/GIPHY-TERMS-REVIEW.md). The adapter follows the rules that the
toolkit can follow (exact query, provider order, no mixing, rating filter, "Powered by GIPHY"
attribution). One conflict remains and is documented, not hidden: the workflow downloads one
participant-approved GIF into the ignored job folder for the duration of the edit, while
GIPHY's docs say not to store copies of its media. The full GIPHY Terms of Service could not be
read. This is a product decision of the course owner (2026-12-05), not a legal approval.
"""
from __future__ import annotations

import ipaddress
import json
import os
import socket
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

from media_errors import (E_DOWNLOAD_LIMIT, E_HOST_NOT_ALLOWED, E_PROVIDER_POLICY, E_PROVIDER_RATE_LIMIT,
                          E_PROVIDER_RESPONSE, E_PROVIDER_TIMEOUT, E_PROVIDER_UNAVAILABLE, E_SCHEMA, MediaError)
import meme_tools

DEFAULT_TIMEOUT = 10.0
MAX_JSON_BYTES = 2 * 1024 * 1024
MAX_MEDIA_BYTES = 50 * 1024 * 1024
MAX_REDIRECTS = 3
MAX_URL_LENGTH = 2048
MAX_RESULTS_PER_CALL = 50
REDIRECT_CODES = {301, 302, 303, 307, 308}
MEDIA_TYPES = {"gif", "video", "image"}
LICENSE_STATUSES = {"verified", "restricted", "unknown", "user_confirmed"}


# --------------------------------------------------------------------------- HTTP


def safe_url(url: str) -> str:
    """URL without query string or fragment, for messages and logs (keys live in queries)."""
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return "<invalid url>"
    host = parts.hostname or ""
    return f"{parts.scheme}://{host}{parts.path}"


def _default_resolver(host: str, port: int) -> list[str]:
    return [info[4][0] for info in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401 - urllib API
        return None  # surface 3xx as HTTPError so every hop is validated by SecureHttpClient


def _default_opener():
    return urllib.request.build_opener(_NoRedirect())


class SecureHttpClient:
    def __init__(self, allowed_hosts: Iterable[str] | None, *, timeout: float = DEFAULT_TIMEOUT,
                 max_redirects: int = MAX_REDIRECTS,
                 resolver: Callable[[str, int], list[str]] | None = None,
                 opener: Any = None, user_agent: str = "ai-lab-video-toolkit/1"):
        # None = any host name (used for participant-provided direct links); the public-IP,
        # HTTPS, port and redirect checks still apply to every hop.
        self.allowed_hosts = None if allowed_hosts is None else {h.lower() for h in allowed_hosts}
        self.timeout = timeout
        self.max_redirects = max_redirects
        self.resolver = resolver or _default_resolver
        self.opener = opener or _default_opener()
        self.user_agent = user_agent

    def validate_url(self, url: str) -> urllib.parse.SplitResult:
        if not isinstance(url, str) or len(url) > MAX_URL_LENGTH:
            raise MediaError(E_HOST_NOT_ALLOWED, "URL is missing or too long")
        try:
            parts = urllib.parse.urlsplit(url)
            port = parts.port
        except ValueError as exc:
            raise MediaError(E_HOST_NOT_ALLOWED, "URL could not be parsed") from exc
        if parts.scheme != "https":
            raise MediaError(E_HOST_NOT_ALLOWED, f"Only HTTPS is allowed: {safe_url(url)}")
        if parts.username or parts.password:
            raise MediaError(E_HOST_NOT_ALLOWED, "Credentials in URLs are not allowed")
        if port not in (None, 443):
            raise MediaError(E_HOST_NOT_ALLOWED, f"Port {port} is not allowed")
        host = (parts.hostname or "").lower()
        if not host:
            raise MediaError(E_HOST_NOT_ALLOWED, "URL has no host")
        if self.allowed_hosts is not None and host not in self.allowed_hosts:
            raise MediaError(E_HOST_NOT_ALLOWED, f"Host is not on the provider allowlist: {host or '<none>'}")
        self._check_public_address(host)
        return parts

    def _check_public_address(self, host: str) -> None:
        try:
            addresses = self.resolver(host, 443)
        except (OSError, UnicodeError) as exc:
            raise MediaError(E_PROVIDER_UNAVAILABLE, f"Could not resolve {host}") from exc
        if not addresses:
            raise MediaError(E_PROVIDER_UNAVAILABLE, f"Could not resolve {host}")
        for address in addresses:
            try:
                ip = ipaddress.ip_address(address.split("%", 1)[0])
            except ValueError as exc:
                raise MediaError(E_HOST_NOT_ALLOWED, f"{host} resolved to an invalid address") from exc
            if not ip.is_global or ip.is_multicast:
                raise MediaError(E_HOST_NOT_ALLOWED, f"{host} resolves to a non-public address; request blocked")

    def open(self, url: str, *, accept: str = "application/json, image/*, video/*",
             before_request: Callable[[str], None] | None = None):
        """Open a URL following validated redirects; returns (status, response, final_url).

        `before_request(url)` runs for every hop before it is requested and may raise to stop.
        """
        return self._open(url, accept=accept, before_request=before_request)

    def _open(self, url: str, *, accept: str = "application/json, image/*, video/*",
              before_request: Callable[[str], None] | None = None):
        current = url
        for _ in range(self.max_redirects + 1):
            self.validate_url(current)
            if before_request is not None:
                before_request(current)
            request = urllib.request.Request(current, headers={"User-Agent": self.user_agent, "Accept": accept})
            try:
                response = self.opener.open(request, timeout=self.timeout)
            except urllib.error.HTTPError as exc:
                response = exc
            except (TimeoutError, socket.timeout) as exc:
                raise MediaError(E_PROVIDER_TIMEOUT, f"Request timed out: {safe_url(current)}") from exc
            except urllib.error.URLError as exc:
                if isinstance(exc.reason, (TimeoutError, socket.timeout)):
                    raise MediaError(E_PROVIDER_TIMEOUT, f"Request timed out: {safe_url(current)}") from exc
                raise MediaError(E_PROVIDER_UNAVAILABLE, f"Network error for {safe_url(current)}") from exc
            status = int(getattr(response, "status", None) or getattr(response, "code", 0) or 0)
            if status in REDIRECT_CODES:
                location = response.headers.get("Location") if response.headers else None
                _close(response)
                if not location:
                    raise MediaError(E_PROVIDER_RESPONSE, f"Redirect without Location from {safe_url(current)}")
                current = urllib.parse.urljoin(current, location)
                continue
            return status, response, current
        raise MediaError(E_HOST_NOT_ALLOWED, f"Too many redirects (>{self.max_redirects})")

    @staticmethod
    def _raise_for_status(status: int, response: Any, url: str) -> None:
        if 200 <= status < 300:
            return
        headers = getattr(response, "headers", None) or {}
        _close(response)
        if status == 429:
            retry = headers.get("Retry-After") if hasattr(headers, "get") else None
            hint = f" Retry after {retry} s." if retry else ""
            raise MediaError(E_PROVIDER_RATE_LIMIT, f"Provider rate limit reached (HTTP 429).{hint}")
        if status in (401, 403):
            raise MediaError(E_PROVIDER_UNAVAILABLE, f"Provider refused the request (HTTP {status}); check the API key")
        raise MediaError(E_PROVIDER_RESPONSE, f"Unexpected HTTP {status} from {safe_url(url)}")

    @staticmethod
    def _read_limited(response: Any, max_bytes: int, url: str, sink=None) -> bytes:
        headers = getattr(response, "headers", None) or {}
        length = headers.get("Content-Length") if hasattr(headers, "get") else None
        if length is not None:
            try:
                if int(length) > max_bytes:
                    raise MediaError(E_DOWNLOAD_LIMIT, f"Response from {safe_url(url)} exceeds {max_bytes} bytes")
            except ValueError:
                pass
        chunks: list[bytes] = []
        total = 0
        try:
            while True:
                chunk = response.read(64 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise MediaError(E_DOWNLOAD_LIMIT, f"Response from {safe_url(url)} exceeds {max_bytes} bytes")
                if sink is not None:
                    sink.write(chunk)
                else:
                    chunks.append(chunk)
        except (TimeoutError, socket.timeout) as exc:
            raise MediaError(E_PROVIDER_TIMEOUT, f"Reading {safe_url(url)} timed out") from exc
        finally:
            _close(response)
        return b"".join(chunks)

    def get_json(self, url: str, params: dict[str, Any] | None = None, *, max_bytes: int = MAX_JSON_BYTES) -> Any:
        if params:
            url = f"{url}?{urllib.parse.urlencode(params)}"
        status, response, final_url = self._open(url)
        self._raise_for_status(status, response, final_url)
        body = self._read_limited(response, max_bytes, final_url)
        try:
            return json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise MediaError(E_PROVIDER_RESPONSE, f"Provider returned invalid JSON from {safe_url(final_url)}") from exc

    def download(self, url: str, destination: Path, *, max_bytes: int = MAX_MEDIA_BYTES) -> dict[str, Any]:
        """Stream to <destination>.part and rename only after the full body passed the limits.

        Used only for providers whose policy allows media storage (Phase 3 wires it to the
        asset manifest). A failed download leaves no partial file behind.
        """
        status, response, final_url = self._open(url)
        self._raise_for_status(status, response, final_url)
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        partial = destination.with_name(destination.name + ".part")
        try:
            with partial.open("wb") as sink:
                self._read_limited(response, max_bytes, final_url, sink=sink)
            os.replace(partial, destination)
        except BaseException:
            partial.unlink(missing_ok=True)
            raise
        content_type = ""
        headers = getattr(response, "headers", None)
        if headers is not None and hasattr(headers, "get"):
            content_type = headers.get("Content-Type") or ""
        return {"path": destination, "size_bytes": destination.stat().st_size, "content_type": content_type}


def _close(response: Any) -> None:
    close = getattr(response, "close", None)
    if callable(close):
        try:
            close()
        except Exception:
            pass


# ----------------------------------------------------------------------- providers


@dataclass(frozen=True)
class ProviderPolicy:
    """What the provider's verified terms allow. Defaults are the most restrictive."""
    terms_reviewed: bool = False
    terms_reference: str = ""
    allows_query_expansion: bool = False
    allows_reordering: bool = False
    allows_mixing_providers: bool = False
    allows_media_storage: bool = False
    # Download of one participant-approved asset into the job folder, deleted with the job.
    # Narrower than allows_media_storage (no library, no reuse across jobs).
    allows_job_scoped_download: bool = False
    attribution: str | None = None


class MediaProvider:
    """Adapter contract. Subclasses implement fetch_raw() and normalize()."""
    name = "abstract"
    env_key: str | None = None
    api_hosts: frozenset[str] = frozenset()
    media_hosts: frozenset[str] = frozenset()
    policy = ProviderPolicy()

    def __init__(self, *, api_key: str | None = None, client: SecureHttpClient | None = None):
        self._api_key = api_key if api_key is not None else (os.environ.get(self.env_key) if self.env_key else None)
        self.client = client or SecureHttpClient(self.api_hosts | self.media_hosts)

    def is_configured(self) -> bool:
        return (self.env_key is None or bool(self._api_key)) and self.policy.terms_reviewed

    def unavailable_reason(self) -> str:
        if not self.policy.terms_reviewed:
            return f"{self.name}: provider terms are not verified for this use"
        if self.env_key and not self._api_key:
            return f"{self.name}: environment variable {self.env_key} is not set"
        return ""

    def fetch_raw(self, query: str, *, lang: str, limit: int, rating: str) -> Any:
        raise NotImplementedError

    def normalize(self, raw: Any) -> list[dict[str, Any]]:
        raise NotImplementedError

    def search(self, query: str, *, lang: str, limit: int, rating: str) -> list[dict[str, Any]]:
        if not self.is_configured():
            raise MediaError(E_PROVIDER_UNAVAILABLE, self.unavailable_reason())
        raw = self.fetch_raw(query, lang=lang, limit=limit, rating=rating)
        return self.normalize(raw)

    # Helpers for subclasses -------------------------------------------------------

    def media_ref(self, url: Any, *, width: Any = None, height: Any = None, size: Any = None,
                  mime: str | None = None) -> dict[str, Any] | None:
        """A preview/media reference, or None if the URL is missing or not on the media allowlist."""
        if not isinstance(url, str) or not url:
            return None
        try:
            parts = urllib.parse.urlsplit(url)
        except ValueError:
            return None
        if parts.scheme != "https" or (parts.hostname or "").lower() not in self.media_hosts:
            return None
        return {"url": url, "width": _int_or_none(width), "height": _int_or_none(height),
                "size_bytes": _int_or_none(size), "mime": mime}

    def result(self, *, provider_asset_id: Any, title: Any, media_type: str, preview: dict | None,
               media: dict | None, source_page_url: Any, content_rating: Any = None,
               license_status: str = "unknown") -> dict[str, Any] | None:
        if not isinstance(provider_asset_id, (str, int)) or str(provider_asset_id).strip() == "":
            return None
        if media_type not in MEDIA_TYPES or license_status not in LICENSE_STATUSES:
            raise MediaError(E_SCHEMA, f"{self.name}: invalid media_type or license_status in adapter")
        page = source_page_url if isinstance(source_page_url, str) and source_page_url.startswith("https://") else None
        return {
            "provider": self.name,
            "provider_asset_id": str(provider_asset_id),
            "title": str(title or "")[:200],
            "media_type": media_type,
            "preview": preview,
            "media": media,
            "source_page_url": page,
            "attribution": self.policy.attribution,
            "license_status": license_status,
            "content_rating": str(content_rating) if content_rating else None,
            "warnings": [w for w, missing in (("missing_preview", preview is None),
                                              ("missing_media", media is None)) if missing],
        }


def _int_or_none(value: Any) -> int | None:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number >= 0 else None


GIPHY_ATTRIBUTION = "Powered by GIPHY"
RATINGS = ("g", "pg", "pg-13")  # "r" is refused: the studio is used in a course
DEFAULT_RATING = "pg"


def default_rating() -> str:
    """Rating from GIPHY_RATING (g, pg, pg-13); defaults to pg. Invalid values are an error."""
    value = (os.environ.get("GIPHY_RATING") or DEFAULT_RATING).strip().lower()
    if value not in RATINGS:
        raise MediaError(E_SCHEMA, f"GIPHY_RATING must be one of {', '.join(RATINGS)}")
    return value


class GiphyProvider(MediaProvider):
    """GIPHY search (GET https://api.giphy.com/v1/gifs/search) with the participant's own key."""
    name = "giphy"
    env_key = "GIPHY_API_KEY"
    endpoint = "https://api.giphy.com/v1/gifs/search"
    api_hosts = frozenset({"api.giphy.com"})
    media_hosts = frozenset({"media.giphy.com", "i.giphy.com", "media0.giphy.com", "media1.giphy.com",
                             "media2.giphy.com", "media3.giphy.com", "media4.giphy.com"})
    policy = ProviderPolicy(
        terms_reviewed=True,
        terms_reference="08-VIDEO-STUDIO/MEME-GIF-STUDIO/GIPHY-TERMS-REVIEW.md",
        allows_query_expansion=False,   # "exact terms the user searched for"
        allows_reordering=False,        # "do not reorder content or filter out our content"
        allows_mixing_providers=False,  # "do not mix GIPHY's content with content from other providers"
        allows_media_storage=False,     # no library or cache of GIPHY media
        allows_job_scoped_download=True,  # owner decision 2026-12-05; documented conflict
        attribution=GIPHY_ATTRIBUTION,
    )
    max_limit = 50  # beta keys: limit <= 50

    def fetch_raw(self, query: str, *, lang: str, limit: int, rating: str) -> Any:
        if rating not in RATINGS:
            raise MediaError(E_SCHEMA, f"GIPHY rating must be one of {', '.join(RATINGS)}")
        params = {"api_key": self._api_key, "q": query[:50], "limit": min(limit, self.max_limit),
                  "offset": 0, "rating": rating, "lang": lang if lang in {"en", "uk"} else "en"}
        return self.client.get_json(self.endpoint, params)

    def normalize(self, raw: Any) -> list[dict[str, Any]]:
        if not isinstance(raw, dict) or not isinstance(raw.get("data"), list):
            raise MediaError(E_PROVIDER_RESPONSE, "giphy: unexpected response shape (no 'data' list)")
        results = []
        for item in raw["data"]:
            if not isinstance(item, dict):
                continue
            images = item.get("images") if isinstance(item.get("images"), dict) else {}

            def rendition(*names: str) -> dict[str, Any] | None:
                for key in names:
                    data = images.get(key)
                    if isinstance(data, dict):
                        ref = self.media_ref(data.get("url"), width=data.get("width"), height=data.get("height"),
                                             size=data.get("size"), mime="image/gif")
                        if ref:
                            return ref
                return None

            preview = rendition("fixed_width", "fixed_width_downsampled", "preview_gif", "downsized_small")
            media = rendition("downsized_medium", "original", "downsized")
            entry = self.result(provider_asset_id=item.get("id"), title=item.get("title"), media_type="gif",
                                preview=preview, media=media, source_page_url=item.get("url"),
                                content_rating=item.get("rating"), license_status="restricted")
            if entry is not None:
                results.append(entry)
        return results


# Production registry. Each participant enables GIPHY with their own GIPHY_API_KEY.
PROVIDERS: dict[str, type[MediaProvider]] = {"giphy": GiphyProvider}


def provider_status(registry: dict[str, type[MediaProvider]] | None = None) -> list[dict[str, Any]]:
    registry = PROVIDERS if registry is None else registry
    statuses = []
    for name, cls in sorted(registry.items()):
        provider = cls()
        statuses.append({"provider": name, "configured": provider.is_configured(),
                         "reason": provider.unavailable_reason() or None,
                         "policy": provider.policy.__dict__})
    return statuses


# ---------------------------------------------------------------------- search


NO_PROVIDER_MESSAGE = (
    "GIF search is unavailable, so no search results were produced. "
    "Search needs your own GIPHY key in the GIPHY_API_KEY environment variable. "
    "You can still use GIF/video/image files you own or may use (asset-import)."
)


def search(query_info: dict[str, Any], providers: list[MediaProvider], *, limit: int = 10,
           rating: str = DEFAULT_RATING) -> dict[str, Any]:
    if not isinstance(limit, int) or not 1 <= limit <= MAX_RESULTS_PER_CALL:
        raise MediaError(E_SCHEMA, f"limit must be between 1 and {MAX_RESULTS_PER_CALL}")
    if rating not in RATINGS:
        raise MediaError(E_SCHEMA, f"rating must be one of {', '.join(RATINGS)}")
    available = [p for p in providers if p.is_configured()]
    if not available:
        reasons = "; ".join(p.unavailable_reason() for p in providers) or "no providers are registered"
        raise MediaError(E_PROVIDER_UNAVAILABLE, f"{NO_PROVIDER_MESSAGE} ({reasons})")
    if len(available) > 1 and not all(p.policy.allows_mixing_providers for p in available):
        names = ", ".join(p.name for p in available if not p.policy.allows_mixing_providers)
        raise MediaError(E_PROVIDER_POLICY, f"Terms of {names} forbid mixing results with other providers; choose one provider")

    collected: dict[tuple[str, str], dict[str, Any]] = {}
    errors: list[dict[str, str]] = []
    policy_notes: list[str] = []
    successful_calls = 0
    for provider in available:
        variants = query_info["variants"]
        if not provider.policy.allows_query_expansion:
            skipped = len(variants) - 1
            variants = [v for v in variants if v["source"] == "user"][:1]
            if skipped > 0:
                policy_notes.append(f"{provider.name}: only the user's exact query was sent (terms forbid query changes)")
        for variant_index, variant in enumerate(variants):
            try:
                items = provider.search(variant["query"], lang=variant["lang"], limit=limit, rating=rating)
            except MediaError as exc:
                errors.append({"provider": provider.name, "query": variant["query"], "code": exc.code,
                               "message": exc.message})
                continue
            successful_calls += 1
            for position, item in enumerate(items):
                if item is None:
                    continue
                key = (item["provider"], item["provider_asset_id"])
                if key in collected:
                    collected[key].setdefault("matched_queries", []).append(variant["query"])
                    continue
                entry = dict(item)
                entry.update({"provider_position": position, "variant_index": variant_index,
                              "matched_queries": [variant["query"]]})
                collected[key] = entry
    if successful_calls == 0:
        first = errors[0] if errors else {"code": E_PROVIDER_UNAVAILABLE, "message": NO_PROVIDER_MESSAGE}
        raise MediaError(first["code"], f"All provider calls failed; no results were produced. First error: {first['message']}")

    reorder = all(p.policy.allows_reordering for p in available)
    if not reorder:
        policy_notes.append("Provider order kept (terms forbid reordering); scores are shown for explanation only")
    ranked = meme_tools.rank_results(list(collected.values()), query_info["variants"], reorder=reorder)
    attributions = sorted({p.policy.attribution for p in available if p.policy.attribution})
    for attribution in attributions:
        policy_notes.append(f"Show '{attribution}' next to these results in the chat")
    return {
        "version": 1,
        "searched_at": datetime.now(timezone.utc).isoformat(),
        "query": query_info,
        "providers": [p.name for p in available],
        "rating": rating,
        "results": ranked,
        "errors": errors,
        "policy_notes": policy_notes,
        "attribution": attributions[0] if len(attributions) == 1 else None,
        "retention": "job",
        "note": ("Search results are candidates only. Nothing is added to a video without explicit approval. "
                 "Keep this file only inside the ignored job folder and delete it with the job."),
    }
