"""Phase 6/7 check: the daily dry run produces an honest snapshot offline."""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest

from engine import run_daily


@pytest.fixture
def synthetic_history() -> tuple[pd.DataFrame, pd.DataFrame]:
    dates = pd.date_range("2024-01-01", periods=21, tz="UTC")
    rows = []
    for i, kickoff in enumerate(dates):
        home_goals = 2 if i % 3 else 1
        away_goals = 0 if i % 2 == 0 else 1
        rows.append({
            "match_key": f"E0|2024-24|{i}",
            "league_code": "E0", "season": "2024-25",
            "kickoff": kickoff.isoformat(), "home_team": "Alpha FC", "away_team": "Beta FC",
            "home_goals": home_goals, "away_goals": away_goals,
            "home_corners": None, "away_corners": None,
        })
    history = pd.DataFrame(rows)
    odds = pd.DataFrame([
        {"match_key": "E0|2024-24|20", "bookmaker": "B365", "market": "1x2",
         "selection": selection, "line": 0.0, "odds": 4.0, "is_closing": False}
        for selection in ("home", "draw", "away")
    ])
    return history, odds


def test_dry_run_writes_predictions_and_value_bets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, synthetic_history: tuple[pd.DataFrame, pd.DataFrame]
) -> None:
    history, odds = synthetic_history
    snapshot_path = tmp_path / "snapshot.json"
    status_path = tmp_path / "market_status.json"
    status_path.write_text(json.dumps({
        "1x2": {"market": "1x2", "status": "approved"},
        "ou_goals": {"market": "ou_goals", "status": "rejected"},
    }), encoding="utf-8")
    monkeypatch.setattr(run_daily, "SNAPSHOT_PATH", snapshot_path)
    monkeypatch.setattr(run_daily, "MARKET_STATUS_PATH", status_path)
    monkeypatch.setattr(run_daily, "_load_history", lambda: (history, odds))
    monkeypatch.setattr(run_daily, "persist_snapshot", lambda *a, **k: False)

    snapshot = run_daily.run_daily(skip_live=True)
    assert snapshot["source"] == "historical-demo"
    assert snapshot["predictions"]
    assert {"1x2", "ou_goals", "btts"}.issubset({row["market"] for row in snapshot["predictions"]})
    assert snapshot["value_bets"]
    assert all(bet["market"] == "1x2" for bet in snapshot["value_bets"])
    assert snapshot["value_bets"][0]["edge"] > 0
    assert snapshot["value_bets"][0]["suggested_stake_pct"] <= 0.02
    assert snapshot_path.exists()
    assert json.loads(snapshot_path.read_text(encoding="utf-8"))["source"] == "historical-demo"


def test_rejected_markets_produce_no_value_bets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, synthetic_history: tuple[pd.DataFrame, pd.DataFrame]
) -> None:
    history, odds = synthetic_history
    status_path = tmp_path / "market_status.json"
    status_path.write_text(json.dumps({"1x2": {"market": "1x2", "status": "rejected"}}), encoding="utf-8")
    monkeypatch.setattr(run_daily, "SNAPSHOT_PATH", tmp_path / "snapshot.json")
    monkeypatch.setattr(run_daily, "MARKET_STATUS_PATH", status_path)
    monkeypatch.setattr(run_daily, "_load_history", lambda: (history, odds))
    monkeypatch.setattr(run_daily, "persist_snapshot", lambda *a, **k: False)
    snapshot = run_daily.run_daily(skip_live=True)
    assert snapshot["predictions"]
    assert snapshot["value_bets"] == []


def test_auto_settlement_records_closing_odds(
    monkeypatch: pytest.MonkeyPatch, synthetic_history: tuple[pd.DataFrame, pd.DataFrame]
) -> None:
    history, _ = synthetic_history
    monkeypatch.setattr(run_daily, "is_available", lambda *a, **k: False)
    match = {
        "id": "E0|2024-24|20", "status": "finished",
        "home_goals": 2, "away_goals": 0, "home_corners": None, "away_corners": None,
    }
    bet = {
        "id": "local-1", "match_id": match["id"], "market": "1x2", "selection": "home",
        "line": 0.0, "odds": 4.0, "stake": 10.0, "stake_pct": 0.01,
        "result": "pending", "profit": None, "closing_odds": None,
    }
    snapshot = {"paper_bets": [bet]}
    closing = [{
        "match_id": match["id"], "market": "1x2", "selection": "home",
        "line": 0.0, "odds": 3.5, "is_closing": True,
    }]
    count = run_daily.settle_pending_bets(snapshot, [match], history, closing)
    assert count == 1
    assert bet["result"] == "won"
    assert bet["profit"] == 30.0
    assert bet["closing_odds"] == 3.5
