"""Phase 3 checks for the Negative Binomial corners model."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from engine.config import Config
from engine.markets import registered_factories
from engine.models.corner_model import CornerGrid, CornerModel


def test_corner_grid_math() -> None:
    probs = np.ones(41) / 41
    grid = CornerGrid(home=probs, away=probs, total=probs, alpha=0.2)
    ou = grid.over_under(9.5)
    assert ou["over_9.5"] + ou["under_9.5"] == pytest.approx(1.0)
    assert ou["over_9.5"] == pytest.approx(31 / 41)
    team = grid.team_over_under("home", 4.5)
    assert team["home_over_4.5"] + team["home_under_4.5"] == pytest.approx(1.0)


def _corner_history() -> pd.DataFrame:
    rows = []
    for day in range(1, 41):
        for team in range(4):
            rows.append(
                {
                    "kickoff": pd.Timestamp("2024-01-01", tz="UTC") + pd.Timedelta(days=day),
                    "home_team": f"C{team}", "away_team": f"C{(team + 1) % 4}",
                    "home_corners": 6 + (team % 2), "away_corners": 3 + (team % 2),
                }
            )
    return pd.DataFrame(rows)


def test_nb_model_fit_predict_and_no_lookahead() -> None:
    config = Config(decay_half_life_days=365, min_team_matches=8, train_max_days=0)
    history = _corner_history()
    cutoff = pd.Timestamp("2024-02-10", tz="UTC")
    model = CornerModel(config).fit(history, cutoff)
    assert model.fitted and model.alpha > 0
    assert model.can_predict("C0", "C1")
    assert not model.can_predict("Unknown", "C1")
    grid = model.predict("C0", "C1")
    assert grid.total.sum() == pytest.approx(1.0)
    assert grid.over_under(9.5)["under_9.5"] > 0

    future = pd.DataFrame(
        [
            {
                "kickoff": pd.Timestamp("2024-02-11", tz="UTC"),
                "home_team": "C0", "away_team": "C1",
                "home_corners": 50, "away_corners": 50,
            }
        ]
    )
    later = CornerModel(config).fit(pd.concat([history, future]), cutoff)
    assert later.lambdas("C0", "C1") == pytest.approx(model.lambdas("C0", "C1"))


def test_corners_module_is_registered() -> None:
    factories = registered_factories()
    assert "ou_corners" in factories
    module = factories["ou_corners"]()
    selections = module.selections()
    assert "over_9.5" in selections and "under_9.5" in selections
    assert "home_over_4.5" in selections and "away_under_4.5" in selections
