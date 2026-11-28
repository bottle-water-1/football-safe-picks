"""Phase 3 checks: safe-market outcomes, approval gate and no-lookahead replay."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pandas as pd
import pytest

import engine.safe_backtest as safe_backtest
from engine.analysis.calibration import fit_calibration
from engine.analysis.features import FeatureValue
from engine.analysis.safe_markets import safety_score
from engine.config import Config
from engine.safe_backtest import (
    SafeForecast,
    _odds_snapshot,
    _prepare_frames,
    bucket_label,
    bucket_stats,
    build_period_cache,
    forecast_metrics,
    high_probability_stats,
    market_approval,
    save_results,
    selection_outcome,
    simulate_daily_top,
)


def _row(home: int, away: int) -> SimpleNamespace:
    return SimpleNamespace(home_goals=home, away_goals=away)


def _forecast(
    date: str,
    match_key: str,
    market: str,
    selection: str,
    probability: float,
    won: bool,
    *,
    league: str = "E0",
    sample_size: int = 40,
    odds: float | None = None,
    safety: float | None = None,
    split: str = "validation",
) -> SafeForecast:
    return SafeForecast(
        match_key=match_key, kickoff=f"{date}T15:00:00Z", date=date, league=league,
        season="2024-25", home_team=match_key + " H", away_team=match_key + " A",
        split=split, market=market, selection=selection, line=0.0,
        probability=probability, won=won, raw_prob=probability, model_prob=probability,
        empirical_prob=None, market_prob=None, sample_size=sample_size,
        disputed=False, method="test", best_odds=odds, research_penalty=0.10,
        volatility_penalty=0.0, calibrated_prob=probability,
        safety=probability if safety is None else safety,
    )


def test_selection_outcomes_are_honest_about_voids() -> None:
    assert selection_outcome("1", _row(2, 1)) is True
    assert selection_outcome("X", _row(1, 1)) is True
    assert selection_outcome("2", _row(0, 1)) is True
    assert selection_outcome("1X", _row(1, 1)) is True
    assert selection_outcome("1X", _row(0, 2)) is False
    assert selection_outcome("12", _row(2, 0)) is True
    assert selection_outcome("X2", _row(0, 1)) is True
    assert selection_outcome("X2", _row(2, 0)) is False
    assert selection_outcome("1_DNB", _row(2, 1)) is True
    assert selection_outcome("1_DNB", _row(1, 1)) is None  # stake returned
    assert selection_outcome("2_DNB", _row(0, 1)) is True
    assert selection_outcome("over_2.5", _row(2, 1)) is True
    assert selection_outcome("under_2.5", _row(1, 1)) is True
    assert selection_outcome("home_over_0.5", _row(1, 0)) is True
    assert selection_outcome("away_under_0.5", _row(2, 0)) is True
    assert selection_outcome("btts_yes", _row(2, 1)) is True
    assert selection_outcome("btts_no", _row(0, 2)) is True
    assert selection_outcome("not_a_market", _row(1, 1)) is None
    assert selection_outcome("over_two", _row(1, 1)) is None


def test_odds_snapshot_uses_pre_match_quotes_and_best_price() -> None:
    odds = pd.DataFrame([
        {"match_key": "m1", "bookmaker": "Avg", "market": "1x2", "selection": "home",
         "line": 0.0, "odds": 2.00, "is_closing": False},
        {"match_key": "m1", "bookmaker": "Max", "market": "1x2", "selection": "home",
         "line": 0.0, "odds": 2.10, "is_closing": False},
        {"match_key": "m1", "bookmaker": "B365", "market": "1x2", "selection": "home",
         "line": 0.0, "odds": 9.99, "is_closing": True},
        {"match_key": "m1", "bookmaker": "Avg", "market": "ou_goals", "selection": "over_2.5",
         "line": 2.5, "odds": 1.80, "is_closing": False},
    ])
    snapshot = _odds_snapshot(odds)["m1"]
    assert snapshot.fair["1"] == pytest.approx(2.00)
    assert snapshot.fair["over_2.5"] == pytest.approx(1.80)
    assert snapshot.best["1"] == pytest.approx(2.10)  # closing 9.99 excluded


def test_bucket_stats_and_high_probability_aggregation() -> None:
    config = Config(min_safe_prob=0.80)
    edges = config.calibration_bucket_edges
    assert bucket_label(0.69, edges) == "below_0.70"
    assert bucket_label(0.75, edges) == "0.75-0.80"
    assert bucket_label(0.80, edges) == "0.80-0.85"
    assert bucket_label(0.99, edges) == "0.90-1.00"

    rows = [
        _forecast("2025-01-01", "m1", "singles", "1", 0.81, True),
        _forecast("2025-01-01", "m2", "singles", "1", 0.84, False),
        _forecast("2025-01-01", "m3", "singles", "1", 0.72, True),
        _forecast("2025-01-01", "m4", "dnb", "1_DNB", 0.91, True, split="holdout"),
    ]
    buckets = bucket_stats(rows, config)
    high_bucket = buckets["singles"]["validation"]["0.80-0.85"]
    assert high_bucket["count"] == 2
    assert high_bucket["predicted"] == pytest.approx(0.825)
    assert high_bucket["actual"] == pytest.approx(0.5)
    assert high_bucket["gap"] == pytest.approx(-0.325)

    high = high_probability_stats(rows, config)
    assert high["count"] == 3  # includes the 0.91 holdout row
    assert high["predicted"] == pytest.approx((0.81 + 0.84 + 0.91) / 3)
    assert high["actual"] == pytest.approx(2 / 3)
    assert high["interval_95"] is not None
    low, high_bound = high["interval_95"]
    assert 0.0 <= low <= 2 / 3 <= high_bound <= 1.0


def test_approval_gate_uses_holdout_only() -> None:
    config = Config(approval_min_n=300, approval_max_gap=0.03, min_safe_prob=0.80)

    def stats(n: int, predicted: float | None, actual: float | None) -> dict[str, float | int | None]:
        gap = None if predicted is None or actual is None else actual - predicted
        return {"count": n, "predicted": predicted, "actual": actual, "gap": gap}

    # Validation is reported but no longer used to approve; holdout decides.
    passing = market_approval(
        stats(299, 0.85, 0.50), stats(300, 0.85, 0.88), config
    )
    assert passing["approved_for_picks"] is True
    assert passing["rule"]["sample"] == "holdout_only"

    for label, holdout, has_calibration in (
        ("thin holdout", stats(299, 0.85, 0.85), True),
        ("overconfident holdout", stats(300, 0.85, 0.81), True),
        ("no calibration", stats(300, 0.85, 0.85), False),
        ("no holdout data", stats(0, None, None), True),
    ):
        verdict = market_approval(stats(300, 0.85, 0.85), holdout, config, has_calibration=has_calibration)
        assert verdict["approved_for_picks"] is False, label
        assert verdict["status"] == "not_approved"
        assert verdict["reason"]

    # Exactly 3pp on holdout is allowed; anything more is not.
    assert market_approval(
        stats(300, 0.85, 0.50), stats(300, 0.85, 0.88), config
    )["approved_for_picks"] is True
    assert market_approval(
        stats(300, 0.85, 0.85), stats(300, 0.85, 0.819), config
    )["approved_for_picks"] is False


def test_daily_simulation_uses_one_pick_per_match_and_top_three() -> None:
    config = Config(picks_per_day=3, min_safe_prob=0.80, min_fair_odds=1.12)
    approvals = {"singles": {"approved_for_picks": True}}
    rows = [
        # Same match: only the best selection may be taken.
        _forecast("2025-01-01", "m1", "singles", "1", 0.89, True, odds=1.50),
        _forecast("2025-01-01", "m1", "singles", "X", 0.88, True),
        _forecast("2025-01-01", "m2", "singles", "1", 0.87, False, odds=2.00),
        _forecast("2025-01-01", "m3", "singles", "2", 0.86, True),
        _forecast("2025-01-01", "m4", "singles", "1", 0.85, True),
        _forecast("2025-01-02", "m5", "singles", "1", 0.84, False),
        _forecast("2025-01-03", "m6", "singles", "1", 0.83, False),
        _forecast("2025-01-04", "m7", "singles", "1", 0.70, True),  # no pick
    ]
    simulation = simulate_daily_top(rows, approvals, config)

    assert simulation["days_replayed"] == 4
    assert simulation["days_with_picks"] == 3
    assert simulation["no_pick_days"] == 1
    day_one = simulation["days"][0]["picks"]
    assert len(day_one) == 3
    assert len({pick["match_key"] for pick in day_one}) == 3
    assert [pick["selection"] for pick in day_one] == ["1", "1", "2"]
    assert [pick["rank"] for pick in day_one] == [1, 2, 3]
    assert simulation["overall"]["picks"] == 5
    assert simulation["overall"]["wins"] == 2
    assert simulation["overall"]["n_priced_picks"] == 2
    assert simulation["overall"]["roi"] == pytest.approx((0.5 - 1.0) / 2)
    assert simulation["share_of_days_all_picks_hit"] == 0.0
    assert simulation["longest_losing_streak_picks"] == 2
    assert simulation["longest_losing_streak_days"] == 3

    unfiltered = simulate_daily_top(
        rows + [_forecast("2025-01-01", "m8", "dnb", "1_DNB", 0.891, True)],
        approvals, config, require_approval=False,
    )
    assert len(unfiltered["days"][0]["picks"]) == 3  # still capped
    assert unfiltered["days"][0]["picks"][0]["market"] == "dnb"


def test_safety_score_penalties_come_from_config() -> None:
    config = Config(
        safety_sample_min_n=40, safety_sample_penalty=0.08,
        safety_dispute_penalty=0.05, safety_research_penalty=0.10,
        safety_volatility_penalty=0.02,
    )
    assert safety_score(0.90, sample_size=40, config=config) == pytest.approx(0.90)
    assert safety_score(0.90, sample_size=0, config=config) == pytest.approx(0.82)
    assert safety_score(
        0.90, sample_size=40, disputed=True, research_penalty=0.10,
        volatility_penalty=0.02, config=config,
    ) == pytest.approx(0.73)


def test_prepare_frames_keeps_the_held_out_seasons_untouched() -> None:
    config = Config(holdout_seasons=("2024", "2025"), safe_backtest_frequency="YS")
    history = pd.DataFrame([
        {"match_key": "old", "league_code": "E0", "season": "2023-24",
         "kickoff": "2023-08-01T15:00:00Z", "home_team": "A", "away_team": "B",
         "home_goals": 1, "away_goals": 0},
        {"match_key": "held-24", "league_code": "E0", "season": "2024-25",
         "kickoff": "2024-08-01T15:00:00Z", "home_team": "A", "away_team": "C",
         "home_goals": 2, "away_goals": 2},
        {"match_key": "held-25", "league_code": "E0", "season": "2025-26",
         "kickoff": "2025-08-01T15:00:00Z", "home_team": "B", "away_team": "C",
         "home_goals": 1, "away_goals": 1},
    ])
    frame, validation, periods, holdout = _prepare_frames(history, config)
    assert len(frame) == 3
    assert validation["match_key"].tolist() == ["old"]
    assert holdout["match_key"].tolist() == ["held-24", "held-25"]
    assert [period.year for period, _ in periods] == [2023]


def test_period_cache_freezes_model_features_and_base_rates() -> None:
    config = Config(min_team_matches=1, form_matches=2, calibration_min_n=2)
    teams = ("A", "B", "C", "D")
    rows = [
        {
            "match_key": f"past-{index}", "league_code": "E0", "season": "2024-25",
            "kickoff": f"2024-01-{index + 1:02d}T15:00:00Z",
            "home_team": teams[index % 4], "away_team": teams[(index + 1) % 4],
            "home_goals": index % 3, "away_goals": (index + 1) % 2,
            "home_shots_on_target": 2 + index % 3, "away_shots_on_target": 1 + index % 2,
        }
        for index in range(24)
    ]
    rows.append({
        "match_key": "future", "league_code": "E0", "season": "2024-25",
        "kickoff": "2024-02-01T15:00:00Z", "home_team": "A", "away_team": "C",
        "home_goals": 0, "away_goals": 0, "home_shots_on_target": 0, "away_shots_on_target": 0,
    })
    history = pd.DataFrame(rows)
    cutoff = "2024-02-01T00:00:00Z"
    cache = build_period_cache(history, cutoff, config)
    assert cache is not None
    assert cache.prior["match_key"].tolist() == [f"past-{index}" for index in range(24)]
    assert cache.model.n_training == 24
    baseline_form = cache.form[("A", "all")]
    baseline_table = [dict(row.__dict__) for row in cache.tables[("E0", "2024-25")]]
    baseline_rates = dict(cache.league_rates["E0"])

    # The fixture at the cutoff and all later results are invisible, even if
    # their results change to absurd values between cache builds.
    future = history.copy()
    future.loc[future["match_key"] == "future", ["home_goals", "away_goals"]] = [99, 99]
    future.loc[future["match_key"] == "future", ["home_shots_on_target", "away_shots_on_target"]] = [99, 99]
    rebuilt = build_period_cache(future, cutoff, config)
    assert rebuilt is not None
    assert rebuilt.model.summary() == cache.model.summary()
    assert rebuilt.form[("A", "all")] == baseline_form
    assert [dict(row.__dict__) for row in rebuilt.tables[("E0", "2024-25")]] == baseline_table
    assert rebuilt.league_rates["E0"] == baseline_rates


def test_calibration_from_validation_rows_is_used_for_approval() -> None:
    config = Config(calibration_min_n=10)
    records = [
        SimpleNamespace(market="singles", selection="1", probability=0.80, won=(idx < 6), split="validation")
        for idx in range(10)
    ]
    table = fit_calibration(records, "singles", config=config)
    assert table.n_samples == 10
    assert table.apply(0.80) == pytest.approx(0.60, abs=0.01)
    assert forecast_metrics([_forecast("2025-01-01", "m1", "singles", "1", 0.80, True)])["n_forecasts"] == 1


def test_save_results_writes_json_and_supabase_rows(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(safe_backtest, "PROCESSED_DIR", tmp_path)
    monkeypatch.setattr(safe_backtest, "is_available", lambda config: False)
    report = {
        "generated_at": "2026-01-01T00:00:00Z",
        "approved_markets": [],
        "markets": {"singles": {"status": "not_approved", "approved_for_picks": False}},
        "calibration_tables": {},
    }
    assert save_results(report) == "local-json"
    assert json.loads((tmp_path / "safe_backtest.json").read_text(encoding="utf-8")) == report
    assert "singles" in json.loads((tmp_path / "safe_market_status.json").read_text(encoding="utf-8"))

    class FakeDB:
        def __init__(self) -> None:
            self.calls: list[tuple[str, list[dict]]] = []

        def insert(self, table: str, rows: list[dict], **kwargs) -> None:
            self.calls.append((table, rows))

    fake = FakeDB()
    monkeypatch.setattr(safe_backtest, "is_available", lambda config: True)
    monkeypatch.setattr(safe_backtest, "db", lambda config: fake)
    report["calibration_tables"] = {"singles": {"version": "abc", "market": "singles", "points": []}}
    report["markets"]["singles"]["approved_for_picks"] = True
    report["markets"]["singles"]["status"] = "approved"
    assert save_results(report) == "supabase"
    assert [table for table, _ in fake.calls] == ["calibration_tables", "market_status"]
    assert fake.calls[1][1][0]["approved_for_picks"] is True
