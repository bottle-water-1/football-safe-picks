"""Phase 4 checks for the FastAPI endpoints."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api import repository
from api.main import app

MATCH = {
    "id": "m1", "league": "E0", "season": "2024-25",
    "kickoff": "2030-01-01T15:00:00+00:00", "home_team": "Home FC",
    "away_team": "Away FC", "status": "scheduled",
}


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    snapshot = {
        "generated_at": "2026-01-01T00:00:00+00:00",
        "source": "test-snapshot",
        "matches": [MATCH],
        "predictions": [
            {"match_id": "m1", "market": "1x2", "selection": "home", "line": 0,
             "model_prob": 0.55, "model_version": "test-v1"},
            {"match_id": "m1", "market": "1x2", "selection": "draw", "line": 0,
             "model_prob": 0.25, "model_version": "test-v1"},
            {"match_id": "m1", "market": "1x2", "selection": "away", "line": 0,
             "model_prob": 0.20, "model_version": "test-v1"},
        ],
        "odds": [
            {"match_id": "m1", "bookmaker": "B365", "market": "1x2", "selection": "home",
             "line": 0, "odds": 2.2, "is_closing": False},
            {"match_id": "m1", "bookmaker": "B365", "market": "1x2", "selection": "draw",
             "line": 0, "odds": 3.4, "is_closing": False},
            {"match_id": "m1", "bookmaker": "B365", "market": "1x2", "selection": "away",
             "line": 0, "odds": 3.5, "is_closing": False},
        ],
        "value_bets": [
            {"id": 1, "match_id": "m1", "market": "1x2", "selection": "home", "line": 0,
             "bookmaker": "B365", "odds": 2.2, "model_prob": 0.55, "market_prob": 0.45,
             "edge": 0.10, "ev": 0.21, "suggested_stake_pct": 0.02}
        ],
        "market_status": {"1x2": {"market": "1x2", "status": "approved", "brier": 0.19}},
        "paper_bets": [],
        "settings": {"min_edge": "0.03", "bankroll": "1000"},
    }
    monkeypatch.setattr(repository, "SNAPSHOT_PATH", tmp_path / "snapshot.json")
    monkeypatch.setattr(repository, "is_available", lambda *a, **k: False)
    (tmp_path / "snapshot.json").write_text(json.dumps(snapshot), encoding="utf-8")
    return TestClient(app)


def test_health_and_fixtures(client: TestClient) -> None:
    assert client.get("/health").json()["status"] == "ok"
    fixtures = client.get("/fixtures").json()
    assert len(fixtures) == 1
    assert fixtures[0]["home_team"] == "Home FC"
    detail = client.get("/fixtures/m1").json()
    assert len(detail["predictions"]) == 3
    assert any(row["edge"] > 0 for row in detail["edges"])
    assert client.get("/fixtures/nope").status_code == 404


def test_value_bets_and_filters(client: TestClient) -> None:
    bets = client.get("/value-bets").json()
    assert len(bets) == 1 and bets[0]["edge"] == 0.10
    assert client.get("/value-bets?market=btts").json() == []
    assert client.get("/value-bets?league=SP1").json() == []
    assert len(client.get("/value-bets?date=2030-01-01").json()) == 1
    assert client.get("/markets/status").json()[0]["status"] == "approved"


def test_paper_bets_and_performance(client: TestClient) -> None:
    response = client.post("/paper-bets", json={
        "match_id": "m1", "market": "1x2", "selection": "home",
        "line": 0, "odds": 2.2, "stake_pct": 0.02,
    })
    assert response.status_code == 201
    bet = response.json()
    assert bet["stake"] == 20.0 and bet["result"] == "pending"

    settled = client.post(f"/paper-bets/{bet['id']}/settle", json={
        "result": "won", "profit": 24.0,
    }).json()
    assert settled["result"] == "won"
    performance = client.get("/performance").json()
    assert performance["n_bets"] == 1
    assert performance["profit"] == 24.0
    assert performance["by_market"]["1x2"]["bets"] == 1


def test_settings_roundtrip(client: TestClient) -> None:
    response = client.put("/settings", json={"min_edge": "0.05", "bankroll": "2000"})
    assert response.status_code == 200
    settings = client.get("/settings").json()["settings"]
    assert settings["min_edge"] == "0.05"
    assert settings["bankroll"] == "2000"
