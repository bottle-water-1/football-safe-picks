"""Supabase data access over PostgREST (HTTPS), with no native DB driver.

The SQL schema lives in ``sql/schema.sql`` and must be applied once in the
Supabase SQL editor (the free project's REST endpoint cannot execute DDL).
The service key is used only by backend/job code; it is never logged.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Iterable, Mapping

import httpx

from engine.config import CONFIG, Config
from engine.logging_config import get_logger

log = get_logger(__name__)


class DatabaseError(RuntimeError):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(f"Supabase REST error {status} ({code}): {message}")
        self.status = status
        self.code = code


def _base_url(config: Config) -> str:
    url = config.supabase_url.rstrip("/")
    if url.endswith("/rest/v1"):
        url = url[: -len("/rest/v1")]
    if not url:
        raise RuntimeError("SUPABASE_URL is not set")
    return url + "/rest/v1"


def _error(response: httpx.Response) -> DatabaseError:
    try:
        body = response.json()
    except Exception:
        body = {}
    return DatabaseError(
        response.status_code,
        str(body.get("code", "")),
        str(body.get("message", response.text[:200])),
    )


@dataclass
class RestDB:
    config: Config | None = None

    def __post_init__(self) -> None:
        self.config = self.config or CONFIG
        import os

        self._service_key = os.getenv("SUPABASE_SERVICE_KEY", "")
        self._anon_key = os.getenv("SUPABASE_ANON_KEY", "")
        # Calibration tables are multi-megabyte JSON payloads; 30s was too short.
        self._client = httpx.Client(timeout=120.0)

    @property
    def _headers(self) -> dict[str, str]:
        key = self._service_key or self._anon_key
        return {
            "apikey": key,
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
        }

    def request(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        payload: Any = None,
        prefer: str | None = None,
        use_anon: bool = False,
    ) -> httpx.Response:
        headers = dict(self._headers)
        if use_anon and self._anon_key:
            headers["apikey"] = self._anon_key
            headers["Authorization"] = f"Bearer {self._anon_key}"
        if prefer:
            headers["Prefer"] = prefer
        url = _base_url(self.config) + path
        return self._client.request(
            method, url, params=dict(params or {}), json=payload, headers=headers
        )

    @staticmethod
    def _filters(filters: Mapping[str, Any] | None) -> dict[str, str]:
        encoded: dict[str, str] = {}
        for key, value in (filters or {}).items():
            if value is None:
                continue
            if isinstance(value, tuple) and len(value) == 2:
                operator, actual = value
                encoded[key] = f"{operator}.{actual}"
            elif isinstance(value, (list, tuple, set)):
                encoded[key] = "in.(" + ",".join(str(v) for v in value) + ")"
            else:
                encoded[key] = f"eq.{value}"
        return encoded

    def select(
        self,
        table: str,
        columns: str = "*",
        filters: Mapping[str, Any] | None = None,
        limit: int | None = None,
        offset: int | None = None,
        order: str | None = None,
        use_anon: bool = False,
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"select": columns, **self._filters(filters)}
        if limit is not None:
            params["limit"] = limit
        if offset:
            params["offset"] = offset
        if order:
            params["order"] = order
        response = self.request("GET", f"/{table}", params=params, use_anon=use_anon)
        if response.status_code >= 400:
            raise _error(response)
        return response.json()

    def insert(
        self,
        table: str,
        rows: Iterable[Mapping[str, Any]],
        *,
        upsert: bool = False,
        on_conflict: str | None = None,
        returning: bool = False,
        batch_size: int = 1000,
        retries: int = 3,
    ) -> list[dict[str, Any]]:
        rows = list(rows)
        if not rows:
            return []
        prefer = "resolution=merge-duplicates" if upsert else ""
        if returning:
            prefer += ",return=representation" if prefer else "return=representation"
        else:
            prefer += ",return=minimal" if prefer else "return=minimal"
        params = {"on_conflict": on_conflict} if on_conflict else None
        returned: list[dict[str, Any]] = []
        # A single history import has ~800k odds rows; PostgREST needs chunks.
        for start in range(0, len(rows), batch_size):
            batch = rows[start : start + batch_size]
            for attempt in range(retries + 1):
                try:
                    response = self.request(
                        "POST", f"/{table}", params=params, payload=batch, prefer=prefer
                    )
                    break
                except httpx.TransportError as exc:
                    if attempt == retries:
                        raise
                    log.warning(
                        "Supabase batch %s-%s dropped connection (%s); retrying",
                        start, start + len(batch), type(exc).__name__,
                    )
                    time.sleep(0.5 * (attempt + 1))
            if response.status_code >= 400:
                raise _error(response)
            if returning and response.text.strip():
                returned.extend(response.json())
        return returned

    def update(
        self, table: str, filters: Mapping[str, Any], values: Mapping[str, Any]
    ) -> list[dict[str, Any]]:
        response = self.request(
            "PATCH",
            f"/{table}",
            params=self._filters(filters),
            payload=dict(values),
            prefer="return=representation",
        )
        if response.status_code >= 400:
            raise _error(response)
        return response.json()

    def delete(self, table: str, filters: Mapping[str, Any]) -> None:
        response = self.request("DELETE", f"/{table}", params=self._filters(filters), prefer="return=minimal")
        if response.status_code >= 400:
            raise _error(response)

    def rpc(self, name: str, params: Mapping[str, Any] | None = None) -> Any:
        response = self.request("POST", f"/rpc/{name}", payload=dict(params or {}))
        if response.status_code >= 400:
            raise _error(response)
        return response.json()


_DB: RestDB | None = None


def db(config: Config | None = None) -> RestDB:
    global _DB
    if _DB is None or (config is not None and config is not _DB.config):
        _DB = RestDB(config)
    return _DB


def schema_ready(config: Config | None = None) -> bool:
    """True when sql/schema.sql has been applied in this Supabase project."""
    try:
        db(config).select("leagues", columns="id", limit=1)
        return True
    except DatabaseError as exc:
        if exc.code == "PGRST205":
            return False
        log.warning("Supabase schema check failed: %s", exc)
        return False
    except Exception as exc:
        log.warning("Supabase unreachable: %s", type(exc).__name__)
        return False


def is_available(config: Config | None = None) -> bool:
    return schema_ready(config)


def get_settings(config: Config | None = None) -> dict[str, str]:
    return {
        row["key"]: str(row["value"])
        for row in db(config).select("settings", columns="key,value")
    }


def set_setting(key: str, value: str, config: Config | None = None) -> None:
    db(config).insert("settings", [{"key": key, "value": str(value)}], upsert=True)
