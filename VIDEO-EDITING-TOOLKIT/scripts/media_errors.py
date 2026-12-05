"""Coded errors for the Meme & GIF Studio modules.

These modules never import video_toolkit (it imports them lazily). The CLI converts
MediaError into a ToolkitError subclass so the exit code (2) and the
"ERROR: [CODE] message" format stay consistent.
"""
from __future__ import annotations


class MediaError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message

    def __str__(self) -> str:
        return f"[{self.code}] {self.message}"


E_SCHEMA = "E_SCHEMA"
E_INPUT_NOT_FOUND = "E_INPUT_NOT_FOUND"
E_PROVIDER_UNAVAILABLE = "E_PROVIDER_UNAVAILABLE"
E_PROVIDER_TIMEOUT = "E_PROVIDER_TIMEOUT"
E_PROVIDER_RATE_LIMIT = "E_PROVIDER_RATE_LIMIT"
E_PROVIDER_RESPONSE = "E_PROVIDER_RESPONSE"
E_PROVIDER_POLICY = "E_PROVIDER_POLICY"
E_HOST_NOT_ALLOWED = "E_HOST_NOT_ALLOWED"
E_DOWNLOAD_LIMIT = "E_DOWNLOAD_LIMIT"
