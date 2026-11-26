"""Checks for honest holdout-season handling in the walk-forward backtest."""

from __future__ import annotations

import pandas as pd

from engine.backtest import _season_start_year
from engine.evaluate import decide_status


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
