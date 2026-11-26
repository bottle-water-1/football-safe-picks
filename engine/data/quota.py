"""Tiny on-disk quota ledger for the two free live APIs.

The Odds API quota is monthly; API-Football is daily. Free-tier responses
usually include remaining quota in headers, but we also count requests so the
job stays safe if a header is missing.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from engine.config import PROCESSED_DIR
from engine.logging_config import get_logger

log = get_logger(__name__)

LIMITS = {"odds": 500, "football": 100}


def _period(source: str, now: datetime | None = None) -> str:
    moment = now or datetime.now(timezone.utc)
    return moment.strftime("%Y-%m" if source == "odds" else "%Y-%m-%d")


def quota_path(source: str) -> Path:
    return PROCESSED_DIR / f"{source}_quota.json"


def read_quota(source: str, now: datetime | None = None) -> dict[str, Any]:
    path = quota_path(source)
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if data.get("period") == _period(source, now):
                return data
        except (OSError, ValueError, AttributeError):
            pass
    return {"period": _period(source, now), "calls": 0, "remaining": None, "limit": LIMITS.get(source)}


def write_quota(source: str, data: dict[str, Any]) -> dict[str, Any]:
    path = quota_path(source)
    path.parent.mkdir(parents=True, exist_ok=True)
    data.setdefault("period", _period(source))
    data.setdefault("limit", LIMITS.get(source))
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return data


def remaining(source: str, fallback_limit: int | None = None, now: datetime | None = None) -> int:
    """Best available estimate of calls left in the current quota period."""
    data = read_quota(source, now)
    limit = int(data.get("remaining") if data.get("remaining") is not None else (
        fallback_limit if fallback_limit is not None else (data.get("limit") or LIMITS.get(source) or 0)
    ))
    calls = int(data.get("calls") or 0)
    if data.get("remaining") is None:
        limit = max(int(data.get("limit") or LIMITS.get(source) or fallback_limit or 0) - calls, 0)
    return max(limit, 0)


def record_call(
    source: str,
    *,
    remaining_header: int | None = None,
    limit_header: int | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    data = read_quota(source, now)
    data["calls"] = int(data.get("calls") or 0) + 1
    if remaining_header is not None:
        data["remaining"] = int(remaining_header)
    if limit_header is not None:
        data["limit"] = int(limit_header)
    data["updated_at"] = (now or datetime.now(timezone.utc)).isoformat()
    write_quota(source, data)
    remaining_estimate = data.get("remaining")
    if remaining_estimate is None:
        remaining_estimate = max(int(data.get("limit") or LIMITS.get(source) or 0) - data["calls"], 0)
    log.info("%s quota: %s calls this period, %s remaining", source, data["calls"], remaining_estimate)
    return data
