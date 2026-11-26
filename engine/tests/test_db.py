"""Checks for batched, retry-safe Supabase REST inserts."""

from __future__ import annotations

import httpx

from engine.db import RestDB


class _Response:
    status_code = 200
    text = ""

    def json(self) -> list:
        return []


def test_insert_batches_large_imports(monkeypatch) -> None:
    client = RestDB()
    batches: list[list[dict]] = []

    def fake_request(method, path, **kwargs):
        batches.append(kwargs["payload"])
        return _Response()

    monkeypatch.setattr(client, "request", fake_request)
    rows = [{"id": i} for i in range(2500)]
    assert client.insert("odds", rows, batch_size=1000) == []
    assert [len(batch) for batch in batches] == [1000, 1000, 500]


def test_insert_retries_dropped_connection(monkeypatch) -> None:
    client = RestDB()
    attempts: list[int] = []
    monkeypatch.setattr("engine.db.time.sleep", lambda _: None)

    def fake_request(method, path, **kwargs):
        attempts.append(1)
        if len(attempts) == 1:
            raise httpx.RemoteProtocolError("server disconnected")
        return _Response()

    monkeypatch.setattr(client, "request", fake_request)
    assert client.insert("odds", [{"id": 1}], batch_size=10) == []
    assert len(attempts) == 2
