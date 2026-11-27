"""Tests for daily safe-pick selection and user-odds logic."""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest
from scipy.stats import poisson

from engine.analysis.features import FeatureValue
from engine.analysis.safe_markets import MarketProbability, fair_odds
from engine.config import CONFIG
from engine.models.goal_model import GoalGrid
from engine.picker import (
    PickCandidate,
    accumulator_probability,
    evaluate_user_odds,
    pick_daily,
    reality_check,
)
from engine.research import MatchRef, ResearchablePick


def _grid() -> GoalGrid:
    size = int(CONFIG.max_goals_grid) + 1
    index = np.arange(size)
    grid = np.outer(poisson.pmf(index, 1.5), poisson.pmf(index, 1.2))
    grid /= grid.sum()
    return GoalGrid(grid, 1.5, 1.2, 0.0)


def _candidate(
    *,
    home: str = "Arsenal",
    away: str = "Chelsea",
    league: str = "E0",
    market: str = "double_chance",
    selection: str = "X2",
    probability: float = 0.85,
    sample: int = 50,
    approved: bool = True,
    features: dict[str, FeatureValue] | None = None,
) -> PickCandidate:
    row = MarketProbability(
        market=market, selection=selection, line=0.0,
        model_prob=probability, empirical_prob=None, market_prob=None,
        raw_prob=probability, probability=probability, calibrated_prob=probability,
        sample_size=sample,
    )
    return PickCandidate(
        match=MatchRef(home, away, league, "2026-11-27T20:00:00Z"),
        grid=_grid(), probabilities=(row,),
        approved_markets={market: approved}, features=features or {},
    )


def _pick(probability: float, selection: str = "X2") -> ResearchablePick:
    return ResearchablePick(
        match=MatchRef("Arsenal", "Chelsea", "E0"),
        market="double_chance", selection=selection, line=0.0, grid=_grid(),
        calibrated_prob=probability, raw_prob=probability,
        fair_odds=fair_odds(probability), safety_score=probability,
        sample_size=50,
    )


def test_one_pick_per_match_keeps_the_best_selection() -> None:
    candidates = [
        _candidate(probability=0.84, selection="X2"),
        _candidate(probability=0.89, market="dnb", selection="2_DNB"),
        _candidate(home="Liverpool", away="Everton", probability=0.82),
    ]
    result = pick_daily(candidates, "2026-11-27")
    assert len(result.picks) == 2
    arsenal = [pick for pick in result.picks if pick.match.home == "Arsenal"]
    assert len(arsenal) == 1
    assert arsenal[0].selection == "2_DNB"
    assert result.message == ""


def test_threshold_gates_reject_every_invalid_candidate() -> None:
    candidates = [
        _candidate(probability=0.79),                       # below min_safe_prob
        _candidate(probability=0.90, approved=False),       # market not approved
        _candidate(probability=0.90, market="totals"),      # fair odds 1.11 < 1.12
        _candidate(probability=0.90, sample=19),            # thin data
    ]
    result = pick_daily(candidates, "2026-11-27")
    assert result.picks == ()
    assert result.message == "No safe pick today"
    assert result.combined_probability == 0.0


def test_empty_slate_is_the_no_safe_pick_state() -> None:
    result = pick_daily([], "2026-11-27")
    assert result.message == "No safe pick today"
    assert "No safe pick" in result.as_dict()["message"]


def test_fair_odds_is_one_over_probability() -> None:
    assert fair_odds(0.80) == pytest.approx(1.25)
    pick = _pick(0.85)
    assert pick.fair_odds == pytest.approx(1.0 / 0.85)


def test_user_odds_worth_it_and_too_low_messages() -> None:
    pick = _pick(0.85)
    required = pick.fair_odds * CONFIG.odds_margin_buffer
    verdict = evaluate_user_odds(pick, required + 0.01)
    assert verdict.worth_it is True
    assert "worth taking" in verdict.message
    assert verdict.implied_probability == pytest.approx(1.0 / (required + 0.01))

    too_low = evaluate_user_odds(pick, required - 0.01)
    assert too_low.worth_it is False
    assert too_low.message == "Price too low: this pick is not worth taking at these odds."
    assert too_low.difference == pytest.approx(0.85 - 1.0 / (required - 0.01))

    invalid = evaluate_user_odds(pick, 1.0)
    assert invalid.worth_it is False
    assert invalid.implied_probability is None


def test_accumulator_probability_and_reality_check() -> None:
    picks = [_pick(0.80), _pick(0.90, "X2")]
    assert accumulator_probability(picks) == pytest.approx(0.72)
    panel = reality_check(picks)
    assert panel["combined_probability"] == pytest.approx(0.72)
    assert any("1 in 5.0" in line for line in panel["lines"])
    assert any("singles is safer" in line for line in panel["lines"])
    assert any("85% probability still loses" in line for line in panel["lines"])


def test_diversity_prefers_another_league_when_scores_are_close() -> None:
    config = replace(CONFIG, diversity_score_tolerance=0.02)
    candidates = [
        _candidate(probability=0.84, league="E0"),
        _candidate(home="Napoli", away="Roma", probability=0.83, league="I1"),
        _candidate(home="Liverpool", away="Everton", probability=0.82, league="E0"),
    ]
    result = pick_daily(candidates, "2026-11-27", config)
    assert len(result.picks) == 3
    assert {pick.match.league for pick in result.picks} == {"E0", "I1"}
    assert result.picks[1].match.league == "I1"


def test_reasons_quote_real_sample_sizes() -> None:
    features = {
        "recent_form_home_venue": FeatureValue(
            value={
                "results": [
                    {"points": 3.0, "goals_against": 0.0} for _ in range(5)
                ] + [{"points": 1.0, "goals_against": 1.0}],
                "points_per_game": 2.67,
            },
            sample_size=6,
        ),
        "head_to_head": FeatureValue(
            value={"over_rates": {"over_1.5": 0.5}, "home_wins": 3, "draws": 1},
            sample_size=6,
        ),
    }
    result = pick_daily([_candidate(features=features)], "2026-11-27")
    assert len(result.picks) == 1
    reasons, risks = result.picks[0].reasons, result.picks[0].risks
    assert 3 <= len(reasons) <= 6
    assert 1 <= len(risks) <= 3
    assert any("n=6" in reason for reason in reasons)
    assert any("won 5 of their last 6 home matches" in reason for reason in reasons)
