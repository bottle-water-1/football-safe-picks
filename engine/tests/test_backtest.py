"""Checks for honest holdout-season handling in the walk-forward backtest."""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from engine import backtest
from engine.backtest import (
    _build_records,
    _season_start_year,
    save_backtest_picks,
    save_market_status,
    sync_holdout_status,
)
from engine.config import Config
from engine.evaluate import EvaluationRecord, decide_status, market_metrics
from engine.value import ValueBet


def test_season_start_year_accepts_both_label_formats() -> None:
    labels = pd.Series(["2024-25", "2024", "2023-24", None])
    years = _season_start_year(labels)
    assert years.iloc[0] == 2024
    assert years.iloc[1] == 2024
    assert years.iloc[2] == 2023
    assert pd.isna(years.iloc[3])


def test_holdout_log_loss_can_downgrade_a_verdict() -> None:
    base = {
        "n_forecasts": 1000,
        "log_loss": 0.50,
        "baseline_log_loss": 0.60,
        "calibration_gap": 0.01,
        "n_bets": 100,
        "roi": 0.02,
    }
    assert decide_status(base) == "approved"
    assert decide_status({**base, "holdout": {"log_loss": 0.80}}) == "experimental"


def test_holdout_label_never_claims_approval_for_rejected_market() -> None:
    metrics = {
        "1x2": {
            "status": "rejected",
            "holdout": {"status": "approved", "log_loss": 0.80},
        }
    }
    sync_holdout_status(metrics)
    assert metrics["1x2"]["holdout"]["status"] == "rejected"


def test_market_status_file_is_refreshed_even_with_supabase(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr(backtest, "PROCESSED_DIR", tmp_path)
    monkeypatch.setattr(backtest, "is_available", lambda *a, **k: True)
    monkeypatch.setattr(
        backtest, "db", lambda *a, **k: type("DB", (), {"insert": lambda *a, **k: None})()
    )
    metrics = {
        "1x2": {
            "status": "rejected",
            "brier": 0.2,
            "log_loss": 0.59,
            "baseline_log_loss": 0.58,
            "roi": -0.09,
            "n_bets": 1,
            "holdout": {"status": "rejected", "log_loss": 0.60},
        }
    }

    save_market_status(metrics)

    saved = json.loads((tmp_path / "market_status.json").read_text(encoding="utf-8"))
    detail = json.loads(saved["1x2"]["detail"])
    assert saved["1x2"]["status"] == "rejected"
    assert detail["holdout"]["status"] == "rejected"


def test_bet_count_uses_one_best_price_per_match_selection() -> None:
    matches = pd.DataFrame([
        {"match_key": "E0|2024|1", "home_goals": 2, "away_goals": 1}
    ])
    odds = pd.DataFrame([
        {"match_key": "E0|2024|1", "bookmaker": "Lower", "market": "1x2",
         "selection": "home", "line": 0.0, "odds": 2.0, "is_closing": False},
        {"match_key": "E0|2024|1", "bookmaker": "Better", "market": "1x2",
         "selection": "home", "line": 0.0, "odds": 2.2, "is_closing": False},
        {"match_key": "E0|2024|1", "bookmaker": "Better", "market": "1x2",
         "selection": "draw", "line": 0.0, "odds": 3.4, "is_closing": False},
        {"match_key": "E0|2024|1", "bookmaker": "Better", "market": "1x2",
         "selection": "away", "line": 0.0, "odds": 3.5, "is_closing": False},
    ])
    predictions = {"E0|2024|1": {"1x2": {"home": 0.55, "draw": 0.25, "away": 0.20}}}
    bets = [
        ValueBet(
            match_id="E0|2024|1", market="1x2", selection="home", line=0.0,
            bookmaker="Better", odds=2.2, model_prob=0.55, market_prob=0.45,
            edge=0.10, ev=0.21, suggested_stake_pct=0.02,
        )
    ]

    records = _build_records(matches, odds, predictions, bets)
    flagged = [row for row in records["1x2"] if row.bet]
    assert len(flagged) == 1
    assert flagged[0].bookmaker == "Better"
    assert market_metrics(records["1x2"], "approved")["n_bets"] == 1


def test_backtest_picks_sample_is_labelled_and_split(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr(backtest, "PROCESSED_DIR", tmp_path)
    history = pd.DataFrame([
        {
            "match_key": "E0|2023|1", "league_code": "E0", "season": "2023-24",
            "kickoff": "2023-08-01T19:00:00+00:00", "home_team": "Alpha",
            "away_team": "Beta", "home_goals": 2, "away_goals": 1,
        },
        {
            "match_key": "E0|2024|1", "league_code": "E0", "season": "2024-25",
            "kickoff": "2024-08-01T19:00:00+00:00", "home_team": "Gamma",
            "away_team": "Delta", "home_goals": 0, "away_goals": 0,
        },
    ])
    records = [
        EvaluationRecord(
            market="1x2", selection="home", model_prob=0.55, market_prob=0.45,
            odds=2.2, won=True, stake_pct=0.02, bet=True, line=0.0,
            match_id="E0|2023|1", bookmaker="B365", edge=0.10, ev=0.21,
            split="validation",
        ),
        EvaluationRecord(
            market="ou_goals", selection="over_2.5", model_prob=0.60,
            market_prob=0.50, odds=2.0, won=False, stake_pct=0.01, bet=True,
            line=2.5, match_id="E0|2024|1", bookmaker="B365", edge=0.10,
            ev=0.20, split="holdout",
        ),
        EvaluationRecord(
            market="1x2", selection="draw", model_prob=0.25, market_prob=0.30,
            odds=3.3, won=False, bet=False, match_id="E0|2024|1",
        ),
    ]

    save_backtest_picks(records, history, Config(history_pick_limit=2))

    payload = json.loads((tmp_path / "backtest_picks.json").read_text(encoding="utf-8"))
    assert payload["count"] == 2
    assert {row["split"] for row in payload["picks"]} == {"validation", "holdout"}
    assert all(row["simulated"] is True for row in payload["picks"])
    assert all(row["match_id"] for row in payload["picks"])
    assert all(row["edge"] > 0 for row in payload["picks"])
    assert not any(row["selection"] == "draw" for row in payload["picks"])
