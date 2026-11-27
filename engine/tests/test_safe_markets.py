"""Phase 2 checks: safe-market probability math, anchoring and shrinkage."""

from __future__ import annotations

import numpy as np
import pytest
from scipy.stats import poisson

from engine.analysis.features import FeatureValue
from engine.analysis.safe_markets import (
    calibrate_probabilities,
    fair_odds,
    grid_probabilities,
    league_base_rates,
    market_probabilities,
    probability_map,
    require_calibrated,
)
from engine.config import Config
from engine.models.goal_model import GoalGrid
from engine.value import fair_probabilities


def _grid(home_lambda: float = 1.4, away_lambda: float = 1.0) -> GoalGrid:
    values = np.arange(11)
    matrix = np.outer(poisson.pmf(values, home_lambda), poisson.pmf(values, away_lambda))
    matrix /= matrix.sum()
    return GoalGrid(matrix, home_lambda, away_lambda, 0.0)


def test_grid_probabilities_from_one_grid_sum_correctly() -> None:
    config = Config(safe_goals_lines=(1.5, 2.5), safe_team_goals_lines=(0.5,))
    probabilities = grid_probabilities(_grid(), config)

    assert probabilities["1X"] + probabilities["2"] == pytest.approx(1.0)
    assert probabilities["12"] + probabilities["X"] == pytest.approx(1.0)
    assert probabilities["X2"] + probabilities["1"] == pytest.approx(1.0)
    assert probabilities["1_DNB"] + probabilities["2_DNB"] == pytest.approx(1.0)
    for line in config.safe_goals_lines:
        assert probabilities[f"over_{line:g}"] + probabilities[f"under_{line:g}"] == pytest.approx(1.0)
    for line in config.safe_team_goals_lines:
        for side in ("home", "away"):
            assert probabilities[f"{side}_over_{line:g}"] + probabilities[f"{side}_under_{line:g}"] == pytest.approx(1.0)


def test_anchored_probabilities_keep_complements_consistent() -> None:
    config = Config(safe_goals_lines=(1.5, 2.5), safe_team_goals_lines=(0.5,))
    odds = {
        "1": 3.20, "X": 3.50, "2": 2.30,
        "over_1.5": 1.45, "under_1.5": 2.70,
        "over_2.5": 2.05, "under_2.5": 1.80,
    }
    probabilities = probability_map(market_probabilities(_grid(), odds=odds, config=config))
    assert probabilities["1X"] + probabilities["2"] == pytest.approx(1.0)
    assert probabilities["12"] + probabilities["X"] == pytest.approx(1.0)
    assert probabilities["X2"] + probabilities["1"] == pytest.approx(1.0)
    assert probabilities["1_DNB"] + probabilities["2_DNB"] == pytest.approx(1.0)
    for line in config.safe_goals_lines:
        assert probabilities[f"over_{line:g}"] + probabilities[f"under_{line:g}"] == pytest.approx(1.0)
    for line in config.safe_team_goals_lines:
        for side in ("home", "away"):
            assert probabilities[f"{side}_over_{line:g}"] + probabilities[f"{side}_under_{line:g}"] == pytest.approx(1.0)


def test_market_anchoring_and_dispute_flag() -> None:
    config = Config(
        safe_goals_lines=(1.5,), safe_team_goals_lines=(0.5,),
        model_weight=1.0, market_blend_weight=1.0, dispute_gap=0.05,
    )
    odds = {"1": 1.30, "X": 5.00, "2": 9.00, "over_1.5": 1.45, "under_1.5": 2.70}
    rows = market_probabilities(_grid(), odds=odds, config=config)
    home = next(row for row in rows if row.selection == "1")
    fair = fair_probabilities([1.30, 5.00, 9.00], method=config.margin_removal)[0]

    assert home.market_prob == pytest.approx(fair)
    assert home.probability == pytest.approx(fair)  # full blend weight
    assert home.disputed == (abs(home.raw_prob - fair) > config.dispute_gap)
    assert home.method == "market_blend"


def test_no_odds_shrinks_toward_league_base_rate() -> None:
    config = Config(
        safe_goals_lines=(1.5,), safe_team_goals_lines=(0.5,),
        model_weight=1.0, base_rate_shrink=0.5,
    )
    grid = _grid()
    base_rates = {"1": 0.20, "X": 0.30, "2": 0.50}
    rows = market_probabilities(grid, base_rates=base_rates, config=config)
    home = next(row for row in rows if row.selection == "1")
    assert home.probability == pytest.approx(0.5 * grid.outcomes()["home"] + 0.5 * 0.20)
    assert home.method == "base_rate_shrink"
    assert not home.disputed


def test_empirical_rates_blend_with_the_grid() -> None:
    config = Config(
        safe_goals_lines=(1.5,), safe_team_goals_lines=(0.5,),
        model_weight=0.5, market_blend_weight=0.0, base_rate_shrink=0.0,
    )
    grid = _grid()
    features = {
        "recent_form_home_venue": FeatureValue(
            value={"results": [
                {"points": 3.0, "goals_for": 2.0, "goals_against": 0.0},
                {"points": 3.0, "goals_for": 1.0, "goals_against": 0.0},
            ]},
            sample_size=2,
        ),
        "recent_form_away_venue": FeatureValue(
            value={"results": [
                {"points": 0.0, "goals_for": 0.0, "goals_against": 2.0},
                {"points": 1.0, "goals_for": 1.0, "goals_against": 1.0},
            ]},
            sample_size=2,
        ),
    }
    rows = market_probabilities(grid, features, config=config)
    home = next(row for row in rows if row.selection == "1")
    assert home.empirical_prob == pytest.approx(0.75)  # 2 home wins + 1 away loss / 4
    assert home.raw_prob == pytest.approx(0.5 * grid.outcomes()["home"] + 0.5 * 0.75)
    assert home.sample_size == 4


def test_league_base_rates_use_only_prior_matches() -> None:
    config = Config(safe_goals_lines=(1.5,), safe_team_goals_lines=(0.5,))
    import pandas as pd

    history = pd.DataFrame([
        {
            "league_code": "E0", "season": "2024-25", "kickoff": "2025-01-01T12:00:00Z",
            "home_team": "A", "away_team": "B", "home_goals": 2, "away_goals": 0,
        },
        {
            "league_code": "E0", "season": "2024-25", "kickoff": "2025-01-02T12:00:00Z",
            "home_team": "C", "away_team": "D", "home_goals": 1, "away_goals": 1,
        },
        {
            "league_code": "E0", "season": "2024-25", "kickoff": "2025-01-03T12:00:00Z",
            "home_team": "A", "away_team": "C", "home_goals": 99, "away_goals": 0,
        },
    ])
    rates = league_base_rates(history, "E0", "2025-01-03T00:00:00Z", config=config)
    assert rates["1"] == pytest.approx(0.5)
    assert rates["X"] == pytest.approx(0.5)
    assert rates["over_1.5"] == pytest.approx(1.0, abs=1e-5)
    assert rates["home_over_0.5"] == pytest.approx(1.0, abs=1e-5)


def test_calibration_is_required_before_ranking() -> None:
    config = Config(safe_goals_lines=(1.5,), safe_team_goals_lines=(0.5,))
    rows = market_probabilities(_grid(), config=config)
    first = next(row for row in rows if row.selection == "1")
    with pytest.raises(ValueError, match="uncalibrated"):
        require_calibrated(first)
    with pytest.raises(ValueError, match="No calibration table"):
        calibrate_probabilities(rows, {})
    assert fair_odds(0.8) == pytest.approx(1.25)
