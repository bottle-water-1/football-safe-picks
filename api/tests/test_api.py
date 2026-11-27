"""Phase 4 checks for the FastAPI endpoints."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api import repository
from api.main import app, cors_origins

API_KEY = "test-api-key"
HEADERS = {"X-API-Key": API_KEY}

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
    monkeypatch.setenv("API_ACCESS_KEY", API_KEY)
    monkeypatch.setattr(repository, "SNAPSHOT_PATH", tmp_path / "snapshot.json")
    monkeypatch.setattr(repository, "HISTORY_PATH", tmp_path / "backtest_picks.json")
    monkeypatch.setattr(repository, "MARKET_STATUS_PATH", tmp_path / "market_status.json")
    monkeypatch.setattr(repository, "is_available", lambda *a, **k: False)
    (tmp_path / "snapshot.json").write_text(json.dumps(snapshot), encoding="utf-8")
    history = {
        "generated_at": "2026-01-01T00:00:00+00:00",
        "source": "walk-forward backtest (simulated)",
        "note": "Hypothetical picks. Not placed bets.",
        "count": 2,
        "picks": [
            {
                "id": "p1", "match_id": "h1", "league": "E0", "season": "2023-24",
                "kickoff": "2023-08-01T19:00:00+00:00", "home_team": "Alpha",
                "away_team": "Beta", "home_goals": 2, "away_goals": 1, "score": "2-1",
                "market": "1x2", "selection": "home", "line": 0.0, "bookmaker": "B365",
                "odds": 2.2, "model_prob": 0.55, "market_prob": 0.45, "edge": 0.10,
                "ev": 0.21, "stake_pct": 0.02, "won": True, "closing_odds": 2.1,
                "split": "validation", "simulated": True,
            },
            {
                "id": "p2", "match_id": "h2", "league": "SP1", "season": "2024-25",
                "kickoff": "2024-08-01T19:00:00+00:00", "home_team": "Gamma",
                "away_team": "Delta", "home_goals": 0, "away_goals": 0, "score": "0-0",
                "market": "ou_goals", "selection": "over_2.5", "line": 2.5,
                "bookmaker": "B365", "odds": 2.0, "model_prob": 0.60,
                "market_prob": 0.50, "edge": 0.10, "ev": 0.20, "stake_pct": 0.01,
                "won": False, "closing_odds": None, "split": "holdout", "simulated": True,
            },
        ],
    }
    (tmp_path / "backtest_picks.json").write_text(json.dumps(history), encoding="utf-8")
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


def test_backtest_verdict_file_overrides_snapshot(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    status_path = tmp_path / "fresh-market-status.json"
    status_path.write_text(json.dumps({
        "1x2": {"market": "1x2", "status": "rejected", "detail": "{}"}
    }), encoding="utf-8")
    monkeypatch.setattr(repository, "MARKET_STATUS_PATH", status_path)
    assert client.get("/markets/status").json()[0]["status"] == "rejected"


def test_paper_bets_and_performance(client: TestClient) -> None:
    response = client.post("/paper-bets", headers=HEADERS, json={
        "match_id": "m1", "market": "1x2", "selection": "home",
        "line": 0, "odds": 2.2, "stake_pct": 0.02,
    })
    assert response.status_code == 201
    bet = response.json()
    assert bet["stake"] == 20.0 and bet["result"] == "pending"

    settled = client.post(f"/paper-bets/{bet['id']}/settle", headers=HEADERS, json={
        "result": "won", "profit": 24.0,
    }).json()
    assert settled["result"] == "won"
    performance = client.get("/performance").json()
    assert performance["n_bets"] == 1
    assert performance["profit"] == 24.0
    assert performance["by_market"]["1x2"]["bets"] == 1


def test_settings_roundtrip(client: TestClient) -> None:
    response = client.put("/settings", headers=HEADERS, json={
        "min_edge": "0.05", "bankroll": "2000",
        "min_safe_prob": "0.82", "picks_per_day": "2", "require_research": "false",
    })
    assert response.status_code == 200
    settings = client.get("/settings", headers=HEADERS).json()["settings"]
    assert settings["min_edge"] == "0.05"
    assert settings["bankroll"] == "2000"
    assert settings["min_safe_prob"] == "0.82"
    assert settings["picks_per_day"] == "2"
    assert settings["require_research"] == "False"


def test_owner_actions_require_api_key(client: TestClient) -> None:
    body = {
        "match_id": "m1", "market": "1x2", "selection": "home",
        "line": 0, "odds": 2.2, "stake_pct": 0.02,
    }
    assert client.post("/paper-bets", json=body).status_code == 401
    assert client.post("/paper-bets", headers={"X-API-Key": "wrong"}, json=body).status_code == 401
    assert client.put("/settings", json={"min_edge": "0.05"}).status_code == 401
    assert client.get("/settings").status_code == 401


def test_cors_origins_are_restricted(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("CORS_ORIGINS", "*")
    assert cors_origins() == []
    monkeypatch.setenv("CORS_ORIGINS", "https://app.example.com, http://localhost:3000")
    assert cors_origins() == ["https://app.example.com", "http://localhost:3000"]
    monkeypatch.delenv("CORS_ORIGINS")
    monkeypatch.setenv("ENVIRONMENT", "development")
    assert cors_origins() == ["http://localhost:3000"]


def test_history_picks_and_filters(client: TestClient) -> None:
    picks = client.get("/history").json()
    assert len(picks) == 2
    assert picks[0]["kickoff"].startswith("2024-08-01")
    assert all(pick["simulated"] is True for pick in picks)
    assert len(client.get("/history?market=1x2").json()) == 1
    assert len(client.get("/history?league=SP1").json()) == 1
    assert len(client.get("/history?outcome=won").json()) == 1
    assert len(client.get("/history?outcome=lost").json()) == 1
    assert len(client.get("/history?split=holdout").json()) == 1
    assert client.get("/history?date=2030-01-01").json() == []
