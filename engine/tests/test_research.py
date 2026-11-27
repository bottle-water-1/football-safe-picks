"""Tests for manual research notes: strict parsing, caps and pick promotion."""

from __future__ import annotations

from typing import Any

import numpy as np
import pytest
from scipy.stats import poisson

from engine.analysis.calibration import CalibrationPoint, CalibrationTable
from engine.analysis.safe_markets import fair_odds, market_probabilities, safety_score
from engine.brief import build_research_brief
from engine.config import CONFIG
from engine.data.clean import TeamNormalizer
from engine.models.goal_model import GoalGrid
from engine.research import (
    Absence,
    LLMSearchProvider,
    MatchFlags,
    MatchRef,
    MatchResearch,
    ResearchablePick,
    TeamNote,
    adjust_xg,
    apply_research_note,
    parse_research_note,
)

NORMALIZER = TeamNormalizer(aliases={"Arsenal": "Arsenal", "Chelsea": "Chelsea"})


def _payload() -> dict[str, Any]:
    return {
        "date": "2026-11-27",
        "matches": [{
            "match": {"home": "Arsenal", "away": "Chelsea", "league": "E0"},
            "teams": {
                "Arsenal": {
                    "absences": [{
                        "player": "Striker", "role": "attacker", "status": "out",
                        "impact": "high", "note": "hamstring",
                    }],
                    "rotation_risk": "none", "tactics": "", "motivation": "",
                },
                "Chelsea": {
                    "absences": [{
                        "player": "Stopper", "role": "defender", "status": "out",
                        "impact": "high", "note": "",
                    }],
                    "rotation_risk": "none", "tactics": "", "motivation": "",
                },
            },
            "match_flags": {
                "derby": False, "european_or_cup_context": "", "lineup_confirmed": True,
            },
            "sources": [{
                "title": "Club press conference", "url": "https://example.com/news",
                "date": "2026-11-26",
            }],
            "researcher_confidence": "high",
        }],
    }


def _grid(lh: float, la: float) -> GoalGrid:
    size = int(CONFIG.max_goals_grid) + 1
    index = np.arange(size)
    grid = np.outer(poisson.pmf(index, lh), poisson.pmf(index, la))
    grid /= grid.sum()
    return GoalGrid(grid, lh, la, 0.0)


def _tables() -> dict[str, CalibrationTable]:
    markets = ("singles", "double_chance", "dnb", "totals", "team_goals")
    return {
        market: CalibrationTable(
            market=market, version="identity-test", method="isotonic", fit_on="test",
            n_samples=100,
            points=(CalibrationPoint(0.0, 0.0, 100), CalibrationPoint(1.0, 1.0, 100)),
        )
        for market in markets
    }


def _pick() -> ResearchablePick:
    grid = _grid(1.6, 1.2)
    calibrated = {row.selection: row for row in market_probabilities(grid)}
    row = calibrated["X2"]
    probability = float(row.calibrated_prob or row.probability)
    return ResearchablePick(
        match=MatchRef("Arsenal", "Chelsea", "E0", "2026-11-27T20:00:00Z"),
        market="double_chance", selection="X2", line=0.0, grid=grid,
        calibrated_prob=probability, raw_prob=row.probability,
        fair_odds=fair_odds(probability),
        safety_score=safety_score(probability, sample_size=row.sample_size),
        calibration_tables=_tables(), sample_size=row.sample_size,
    )


def test_valid_note_parses_and_adjusts_both_sides() -> None:
    result = parse_research_note(_payload(), NORMALIZER)
    assert result.valid, result.errors
    assert not result.warnings
    note = result.note
    assert note is not None and note.date == "2026-11-27"
    match_note = note.matches[0]
    assert match_note.teams["Arsenal"].absences[0].player == "Striker"
    assert match_note.match_flags.lineup_confirmed is True

    adjustment = adjust_xg(match_note, "Arsenal", "Chelsea", NORMALIZER)
    # Arsenal's striker out lowers its xG; Chelsea's defender out raises the opponent's.
    assert adjustment.home_multiplier == pytest.approx(0.90 * 1.08)
    assert adjustment.away_multiplier == pytest.approx(1.0)
    assert adjustment.research_penalty == pytest.approx(0.0)
    assert adjustment.warnings == ()


def test_malformed_note_is_rejected_whole_with_field_paths() -> None:
    payload = _payload()
    payload["matches"][0]["teams"]["Arsenal"]["absences"][0]["role"] = "striker"
    payload["matches"][0]["researcher_confidence"] = "unknown"
    result = parse_research_note(payload, NORMALIZER)
    assert not result.valid
    assert result.note is None
    paths = [str(error) for error in result.errors]
    assert any("$.matches[0].teams.Arsenal.absences[0].role" in path for path in paths)
    assert any("$.matches[0].researcher_confidence" in path for path in paths)

    broken = parse_research_note("{not json", NORMALIZER)
    assert broken.note is None
    assert broken.errors[0].path == "$.json"


def test_unmatched_team_is_a_warning_not_a_guess() -> None:
    payload = _payload()
    payload["matches"][0]["teams"] = {
        "Mystery FC": {
            "absences": [{
                "player": "Ghost", "role": "attacker", "status": "out", "impact": "high",
            }],
            "rotation_risk": "none",
        }
    }
    result = parse_research_note(payload, NORMALIZER)
    assert result.valid
    assert any("unmatched team 'Mystery FC'" in warning for warning in result.warnings)
    assert any("no research entry for Chelsea" in warning for warning in result.warnings)
    assert result.note is not None
    adjustment = adjust_xg(result.note.matches[0], "Arsenal", "Chelsea", NORMALIZER)
    assert adjustment.home_multiplier == pytest.approx(1.0)
    assert adjustment.away_multiplier == pytest.approx(1.0)


def test_total_adjustment_is_capped_at_twenty_percent() -> None:
    attackers = [
        Absence(f"Player {i}", "attacker", "out", "high", "")
        for i in range(6)
    ]
    defenders = [
        Absence(f"Defender {i}", "defender", "out", "high", "")
        for i in range(6)
    ]
    down = adjust_xg(
        MatchResearch(
            MatchRef("Arsenal", "Chelsea", "E0"),
            {"Arsenal": TeamNote(absences=tuple(attackers))},
            MatchFlags(lineup_confirmed=True),
        ),
        "Arsenal", "Chelsea", NORMALIZER,
    )
    assert down.home_multiplier == pytest.approx(0.80)
    assert down.away_multiplier == pytest.approx(1.0)

    up = adjust_xg(
        MatchResearch(
            MatchRef("Arsenal", "Chelsea", "E0"),
            {"Arsenal": TeamNote(absences=tuple(defenders))},
            MatchFlags(lineup_confirmed=True),
        ),
        "Arsenal", "Chelsea", NORMALIZER,
    )
    assert up.away_multiplier == pytest.approx(1.20)


def test_note_promotes_pick_to_final_and_changes_probability() -> None:
    pick = _pick()
    result = parse_research_note(_payload(), NORMALIZER)
    assert result.note is not None
    updated = apply_research_note(pick, result.note, NORMALIZER)

    assert pick.stage == "provisional"
    assert updated.stage == "final"
    assert updated.calibrated_prob > pick.calibrated_prob
    assert updated.calibrated_prob <= 1.0
    assert updated.safety_score != pick.safety_score
    assert updated.fair_odds == pytest.approx(1.0 / updated.calibrated_prob)
    assert updated.adjustment is not None
    assert updated.adjustment.home_multiplier == pytest.approx(0.90 * 1.08)
    assert any("Striker" in reason for reason in updated.reasons)


def test_brief_contains_checklist_schema_and_example() -> None:
    brief = build_research_brief([_pick()], "2026-11-27")
    assert "SAFE PICKS RESEARCH BRIEF" in brief
    assert "Arsenal vs Chelsea" in brief
    assert "Injuries and suspensions" in brief
    assert "Answer ONLY with JSON" in brief
    assert '"researcher_confidence"' in brief
    assert '"date": "2026-11-27"' in brief


def test_llm_search_provider_is_a_documented_stub() -> None:
    with pytest.raises(NotImplementedError, match="manual"):
        LLMSearchProvider().research([MatchRef("A", "B", "E0")])
