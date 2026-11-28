"""Snapshot source-of-truth checks for the Supabase-first API repository."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from api import repository


class FakeClient:
    def __init__(self, *, settings: list[dict[str, Any]] | None = None) -> None:
        self.settings = settings or []
        self.writes: list[tuple[str, list[dict[str, Any]], dict[str, Any]]] = []

    def select(
        self, table: str, columns: str = "*", **kwargs: Any
    ) -> list[dict[str, Any]]:
        if table == "teams":
            return [{"id": 1, "name": "Werder Bremen"}, {"id": 2, "name": "Borussia Monchengladbach"}]
        if table == "leagues":
            return [{"id": 1, "code": "D1", "name": "Bundesliga"}]
        if table == "matches":
            return [{
                "id": 10, "league_id": 1, "season": "2026-27",
                "kickoff": "2026-11-27T19:30:00+00:00",
                "home_team_id": 1, "away_team_id": 2, "status": "scheduled",
            }]
        if table == "settings":
            return self.settings
        return []

    def insert(
        self, table: str, rows: Any, *, upsert: bool = False,
        on_conflict: str | None = None, **kwargs: Any
    ) -> list[dict[str, Any]]:
        self.writes.append((
            table, [dict(row) for row in rows],
            {"upsert": upsert, "on_conflict": on_conflict},
        ))
        return []


def test_load_snapshot_prefers_supabase_and_maps_team_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    local = tmp_path / "snapshot.json"
    local.write_text(json.dumps({
        "generated_at": "2020-01-01T00:00:00+00:00",
        "source": "stale-local", "matches": [], "predictions": [], "odds": [],
    }), encoding="utf-8")
    monkeypatch.setattr(repository, "SNAPSHOT_PATH", local)
    monkeypatch.setattr(repository, "MARKET_STATUS_PATH", tmp_path / "market_status.json")
    monkeypatch.setattr(repository, "is_available", lambda *a, **k: True)
    client = FakeClient(settings=[
        {"key": "snapshot_generated_at", "value": "2026-11-27T04:00:00+00:00"},
    ])
    monkeypatch.setattr(repository, "db", lambda *a, **k: client)

    snapshot = repository.load_snapshot()
    assert snapshot["source"] == "supabase"
    assert snapshot["generated_at"] == "2026-11-27T04:00:00+00:00"
    match = snapshot["matches"][0]
    assert match["home_team"] == "Werder Bremen"
    assert match["away_team"] == "Borussia Monchengladbach"
    assert match["league"] == "D1"


def test_load_snapshot_falls_back_to_local_file_when_supabase_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    local = tmp_path / "snapshot.json"
    local.write_text(json.dumps({
        "generated_at": "2026-11-27T04:00:00+00:00",
        "source": "local-snapshot", "matches": [],
    }), encoding="utf-8")
    monkeypatch.setattr(repository, "SNAPSHOT_PATH", local)
    monkeypatch.setattr(repository, "MARKET_STATUS_PATH", tmp_path / "market_status.json")
    monkeypatch.setattr(repository, "is_available", lambda *a, **k: False)

    snapshot = repository.load_snapshot()
    assert snapshot["source"] == "local-snapshot"


def test_save_snapshot_publishes_metadata_to_supabase(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(repository, "SNAPSHOT_PATH", tmp_path / "snapshot.json")
    monkeypatch.setattr(repository, "is_available", lambda *a, **k: True)
    client = FakeClient()
    monkeypatch.setattr(repository, "db", lambda *a, **k: client)

    target = repository.save_snapshot({
        "generated_at": "2026-11-27T15:43:30.935086+00:00",
        "source": "the-odds-api",
        "matches": [
            {"kickoff": "2026-11-27T19:30:00+00:00"},
            {"kickoff": "2026-11-28T19:45:00+00:00"},
        ],
    })
    assert target.exists()
    settings = [rows for table, rows, _ in client.writes if table == "settings"]
    assert settings == [[
        {"key": "snapshot_generated_at", "value": "2026-11-27T15:43:30.935086+00:00"},
        {"key": "snapshot_source", "value": "the-odds-api"},
        {"key": "snapshot_date", "value": "2026-11-28"},
    ]]
