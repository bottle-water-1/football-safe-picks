"""Phase 2 checks for value math and the no-lookahead rule."""

from __future__ import annotations

import math

import pandas as pd
import pytest

from engine.config import Config
from engine.models.goal_model import GoalGrid, GoalModel
from engine.value import (
    OddsQuote,
    edge,
    expected_value,
    fair_probabilities,
    find_value_bets,
    fractional_kelly,
    implied_probability,
    kelly_fraction,
    rank_value_bets,
    remove_margin,
    shin_fair_probabilities,
)


def test_implied_probability() -> None:
    assert implied_probability(2.0) == 0.5
    assert implied_probability(4.0) == 0.25
    for bad in (1.0, 0.5, -2, float("nan")):
        with pytest.raises(ValueError):
            implied_probability(bad)


def test_remove_margin() -> None:
    normalized = remove_margin([0.5, 0.3, 0.3])
    assert sum(normalized) == pytest.approx(1.0)
    assert normalized[0] == pytest.approx(0.454545, rel=1e-5)
    as_dict = remove_margin({"home": 0.5, "draw": 0.3, "away": 0.3})
    assert sum(as_dict.values()) == pytest.approx(1.0)
    with pytest.raises(ValueError):
        remove_margin([0, 0])


def test_shin_removes_margin_and_sums_to_one() -> None:
    probs = shin_fair_probabilities([2.0, 3.5, 4.0])
    assert sum(probs) == pytest.approx(1.0, abs=1e-6)
    assert all(p > 0 for p in probs)
    assert fair_probabilities([2.0, 3.5, 4.0], "proportional") == pytest.approx(
        remove_margin([0.5, 1 / 3.5, 0.25])
    )


def test_edge_ev_kelly() -> None:
    assert edge(0.55, 0.48) == pytest.approx(0.07)
    assert expected_value(0.55, 2.0) == pytest.approx(0.1)
    assert kelly_fraction(0.55, 2.0) == pytest.approx(0.1)
    assert kelly_fraction(0.45, 2.0) == 0.0
    config = Config(kelly_fraction=0.25, max_stake_pct=0.05)
    assert fractional_kelly(0.55, 2.0, config) == pytest.approx(0.025)
    capped = Config(kelly_fraction=0.25, max_stake_pct=0.02)
    assert fractional_kelly(0.60, 2.0, capped) == pytest.approx(0.02)  # capped


def _config() -> Config:
    return Config(min_edge=0.03, min_ev=0.05, min_odds=1.5, max_odds=6.0,
                  kelly_fraction=0.25, max_stake_pct=0.02)


def test_find_value_bets_gates_and_ranking() -> None:
    config = _config()
    predictions = {
        1: {
            "ou_goals": {"over_2.5": 0.62, "under_2.5": 0.38},
            "1x2": {"home": 0.80, "draw": 0.10, "away": 0.10},
        },
        2: {"ou_goals": {"over_2.5": 0.52, "under_2.5": 0.48}},
    }
    quotes = [
        OddsQuote(1, "B365", "ou_goals", "over_2.5", 2.20, 2.5),
        OddsQuote(1, "B365", "ou_goals", "under_2.5", 1.75, 2.5),
        OddsQuote(1, "B365", "1x2", "home", 1.30),
        OddsQuote(1, "B365", "1x2", "draw", 9.0),
        OddsQuote(1, "B365", "1x2", "away", 11.0),
        OddsQuote(2, "B365", "ou_goals", "over_2.5", 1.90, 2.5),
        OddsQuote(2, "B365", "ou_goals", "under_2.5", 2.00, 2.5),
    ]
    # Rejected markets never produce bets (even with a huge model probability).
    bets = find_value_bets(predictions, quotes, {"ou_goals": "approved", "1x2": "rejected"}, config)
    assert len(bets) == 1
    assert bets[0].selection == "over_2.5"
    assert bets[0].edge > 0.03
    assert bets[0].suggested_stake_pct == pytest.approx(0.02)
    assert find_value_bets(predictions, quotes, {}, config) == []  # no approved markets

    ranked = rank_value_bets(
        [
            type(bets[0])(1, "ou_goals", "a", 0, "b", 2.0, 0.51, 0.50, 0.01, 0.02, 0.01),
            type(bets[0])(1, "ou_goals", "b", 0, "b", 2.0, 0.45, 0.40, 0.05, 0.10, 0.02),
        ]
    )
    assert [b.selection for b in ranked] == ["b", "a"]  # edge, not probability


def _history() -> pd.DataFrame:
    rows = []
    for day in range(1, 31):
        for team in range(4):
            rows.append(
                {
                    "kickoff": pd.Timestamp("2024-01-01", tz="UTC") + pd.Timedelta(days=day),
                    "home_team": f"T{team}", "away_team": f"T{(team + 1) % 4}",
                    "home_goals": 2 + (team % 2), "away_goals": team % 2,
                    "home_corners": 5, "away_corners": 4,
                }
            )
    return pd.DataFrame(rows)


def test_no_lookahead_in_goal_model() -> None:
    config = Config(decay_half_life_days=365, min_team_matches=8, train_max_days=0)
    history = _history()
    cutoff = pd.Timestamp("2024-01-31", tz="UTC")
    model = GoalModel(config).fit(history, cutoff)
    assert model.n_training == 116  # 29 days x 4 matches (day 1 = 2 Jan, cutoff = 31 Jan)
    training = model._training_rows(history, cutoff)
    assert bool((training["kickoff"] < cutoff).all())

    # Adding a future match with absurd goals must not change the fitted model.
    future = pd.DataFrame(
        [
            {
                "kickoff": pd.Timestamp("2024-02-01", tz="UTC"), "home_team": "T0",
                "away_team": "T1", "home_goals": 99, "away_goals": 0,
                "home_corners": 20, "away_corners": 0,
            }
        ]
    )
    model_with_future = GoalModel(config).fit(pd.concat([history, future]), cutoff)
    assert model_with_future.n_training == model.n_training
    assert model_with_future.lambdas("T0", "T1") == pytest.approx(model.lambdas("T0", "T1"))
    assert not model.can_predict("Future A", "Future B")


def test_score_grid_math() -> None:
    grid = GoalGrid(
        probabilities=__import__("numpy").ones((11, 11)) / 121,
        lambda_home=1.3, lambda_away=1.1, rho=0.0,
    )
    outcomes = grid.outcomes()
    assert sum(outcomes.values()) == pytest.approx(1.0)
    ou = grid.over_under(2.5)
    assert ou["over_2.5"] + ou["under_2.5"] == pytest.approx(1.0)
    assert grid.btts()["yes"] == pytest.approx(100 / 121)
    assert math.isfinite(grid.lambda_home)
