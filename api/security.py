"""Shared-secret protection for owner-only API actions.

The key comes from ``API_ACCESS_KEY`` in the backend environment. It is never
returned by an endpoint and never written to logs. The browser reaches protected
endpoints through the Next.js server route, which adds the header server-side.
"""

from __future__ import annotations

import hmac
import os

from starlette.requests import Request

API_KEY_HEADER = "X-API-Key"
MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def configured_api_key() -> str:
    return os.getenv("API_ACCESS_KEY", "").strip()


def requires_api_key(method: str, path: str) -> bool:
    """Protect all writes plus both settings methods, including settings reads."""
    return method.upper() in MUTATING_METHODS or path.rstrip("/") == "/settings"


def api_key_is_valid(request: Request) -> bool:
    expected = configured_api_key()
    if not expected:
        return False
    supplied = request.headers.get(API_KEY_HEADER, "").strip()
    return hmac.compare_digest(supplied, expected)
