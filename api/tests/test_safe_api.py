"""Phase 6 checks for the Safe Picks API (mocked service, real routes/auth)."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fastapi.testclient import TestClient
from scipy.stats import poisson

from api import repository
from api.main import app
from api.routes import safe_picks as safe_routes
from engine import safe_service
from engine.analysis.calibration import CalibrationPoint, CalibrationTable
from engine.analysis.safe_markets import fair_odds
from engine.config import CONFIG
from engine.models.goal_model import GoalGrid
from engine.picker import DailyPicks, reality_check
from engine.research import MatchRef, ResearchablePick

API_KEY = "test-safe-key"
HEADERS = {"X-API-Key": API_KEY}
DATE = "2030-01-01"
MATCH = {
    "id": "m1", "league": "E0", "season": "2029-30",
    "kickoff": f"{DATE}T15:00:00+00:00", "home_team": "Home FC",
    "away_team": "Away FC", "status": "scheduled",
}


def _grid() -> GoalGrid:
    size = int(CONFIG.max_goals_grid) + 1
    index = np.arange(size)
    grid = np.outer(poisson.pmf(index, 1.5), poisson.pmf(index, 1.2))
    grid /= grid.sum()
    return GoalGrid(grid, 1.5, 1.2, 0.0)


def _pick() -> ResearchablePick:
    probability = 0.85
    table = CalibrationTable(
        market="double_chance", version="v-test", method="isotonic", fit_on="test",
        n_samples=100, points=(
            CalibrationPoint(0.0, 0.0, 100), CalibrationPoint(1.0, 1.0, 100),
        ),
    )
    return ResearchablePick(
        match=MatchRef("Home FC", "Away FC", "E0", MATCH["kickoff"], "m1"),
        market="double_chance", selection="X2", line=0.0, grid=_grid(),
        calibrated_prob=probability, raw_prob=probability, fair_odds=fair_odds(probability),
        safety_score=probability, sample_size=50, calibration_tables={"double_chance": table},
        reasons=["Home FC won 5 of their last 6 home matches (n=6)."],
        risks=["Lineup not confirmed."],
    )


def _daily(picks: Any = None) -> DailyPicks:
    picks = (_pick(),) if picks is None else tuple(picks)
    return DailyPicks(
        date=DATE, picks=picks, combined_probability=0.85 if picks else 0.0,
        reality_check=reality_check(picks),
        message="" if picks else "No safe pick today",
    )


def _note() -> dict[str, Any]:
    return {
        "date": DATE,
        "matches": [{
            "match": {"home": "Home FC", "away": "Away FC", "league": "E0"},
            "teams": {
                "Home FC": {
                    "absences": [{
                        "player": "Striker", "role": "attacker", "status": "out",
                        "impact": "high", "note": "hamstring",
                    }],
                    "rotation_risk": "none",
                },
                "Away FC": {"absences": [], "rotation_risk": "none"},
            },
            "match_flags": {"derby": False, "lineup_confirmed": True},
            "sources": [],
            "researcher_confidence": "high",
        }],
    }


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("API_ACCESS_KEY", API_KEY)
    monkeypatch.setattr(repository, "SNAPSHOT_PATH", tmp_path / "snapshot.json")
    monkeypatch.setattr(repository, "SAFE_PICKS_PATH", tmp_path / "safe_picks.json")
    monkeypatch.setattr(repository, "RESEARCH_NOTES_PATH", tmp_path / "research_notes.json")
    monkeypatch.setattr(repository, "is_available", lambda *a, **k: False)
    (tmp_path / "snapshot.json").write_text(json.dumps({
        "generated_at": "2030-01-01T00:00:00+00:00", "source": "test",
        "matches": [MATCH], "predictions": [], "odds": [], "value_bets": [],
        "paper_bets": [], "market_status": {}, "settings": {},
    }), encoding="utf-8")
    monkeypatch.setattr(safe_service, "snapshot_date", lambda snapshot: DATE)
    monkeypatch.setattr(safe_service, "build_daily", lambda date, snap=None, cfg=None: _daily())
    monkeypatch.setattr(safe_service, "build_brief", lambda date, snap=None, cfg=None: "BRIEF " + date)
    monkeypatch.setattr(safe_service, "build_candidates", lambda date, snap=None, cfg=None: [])
    monkeypatch.setattr(safe_service, "market_pick_status", lambda: [{
        "market": "dnb", "approved_for_picks": True, "status": "approved", "reason": "held out"
    }])
    monkeypatch.setattr(safe_service, "analyze_match", lambda mid, snap=None, cfg=None: {
        "match": MATCH, "factors": {"head_to_head": {"sample_size": 6}},
        "probabilities": [], "importance": {"flags": []}, "note": None,
    } if mid == "m1" else None)
    monkeypatch.setattr(safe_routes, "apply_research_notes", lambda picks, note, normalizer=None, config=None: [
        replace(
            pick, stage="final", calibrated_prob=pick.calibrated_prob + 0.01,
            fair_odds=1.0 / (pick.calibrated_prob + 0.01),
            safety_score=pick.safety_score + 0.01,
        )
        for pick in picks
    ])
    return TestClient(app)


def test_safe_picks_returns_probability_fair_odds_and_reality_check(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = client.get(f"/safe-picks?date={DATE}").json()
    assert payload["date"] == DATE
    assert payload["message"] == ""
    assert len(payload["picks"]) == 1
    pick = payload["picks"][0]
    assert pick["calibrated_prob"] == pytest.approx(0.85)
    assert pick["fair_odds"] == pytest.approx(1.0 / 0.85)
    assert pick["stage"] == "provisional"
    assert payload["odds_margin_buffer"] == pytest.approx(CONFIG.odds_margin_buffer)
    assert "85% probability still loses" in payload["reality_check"]["lines"][0]

    monkeypatch.setattr(safe_service, "build_daily", lambda date, snap=None, cfg=None: _daily([]))
    empty = client.get("/safe-picks?date=2030-01-02").json()
    assert empty["message"].startswith("No fixture data for this date (snapshot from ")
    assert empty["picks"] == []
    assert empty["fixture_data"]["has_fixtures"] is False
    assert empty["fixture_data"]["snapshot_from"] == "2030-01-01T00:00:00+00:00"


def test_brief_and_market_pick_status(client: TestClient) -> None:
    assert client.get("/research-brief").text == "BRIEF " + DATE
    status = client.get("/markets/pick-status").json()
    assert status[0]["approved_for_picks"] is True
    assert status[0]["market"] == "dnb"


def test_research_note_validation_and_promotion(client: TestClient) -> None:
    assert client.post("/research-notes", json=_note()).status_code == 401
    broken = _note()
    broken["matches"][0]["teams"]["Home FC"]["absences"][0]["impact"] = "severe"
    response = client.post("/research-notes", headers=HEADERS, json=broken)
    assert response.status_code == 400
    assert any("impact" in detail for detail in response.json()["detail"])

    applied = client.post("/research-notes", headers=HEADERS, json={"note": _note()}).json()
    assert applied["applied"] == 1
    assert applied["picks"][0]["stage"] == "final"
    assert applied["picks"][0]["calibrated_prob"] == pytest.approx(0.86)
    assert applied["warnings"] == []

    notes = client.get("/research-notes").json()
    assert notes["count"] == 1
    assert notes["notes"][0]["date"] == DATE
    assert notes["notes"][0]["matches"][0]["home"] == "Home FC"


def test_user_odds_played_settle_and_performance(client: TestClient) -> None:
    pick_id = client.get(f"/safe-picks?date={DATE}").json()["picks"][0]["id"]
    assert client.put(
        f"/safe-picks/{pick_id}/odds", json={"odds": 1.30}
    ).status_code == 401
    verdict = client.put(
        f"/safe-picks/{pick_id}/odds", headers=HEADERS, json={"odds": 1.30}
    ).json()
    assert verdict["odds_verdict"]["worth_it"] is True
    assert verdict["odds_verdict"]["implied_probability"] == pytest.approx(1.0 / 1.30)

    low = client.put(
        f"/safe-picks/{pick_id}/odds", headers=HEADERS, json={"odds": 1.10}
    ).json()
    assert low["odds_verdict"]["worth_it"] is False
    assert "Price too low" in low["odds_verdict"]["message"]

    assert client.post(f"/safe-picks/{pick_id}/played", headers=HEADERS).json()["played"] is True
    settled = client.post(
        f"/safe-picks/{pick_id}/settle", headers=HEADERS, json={"result": "won", "score": "2-1"}
    ).json()
    assert settled["result"] == "won"
    performance = client.get("/safe-picks/performance").json()
    assert performance["settled_picks"] == 1
    assert performance["hit_rate"] == 1.0
    assert performance["by_market"]["double_chance"]["wins"] == 1

    history = client.get("/safe-picks/history").json()
    assert history["performance"]["settled_picks"] == 1
    assert history["picks"][0]["result"] == "won"
    assert history["picks"][0]["played"] is True


def test_pick_status_uses_flag_not_dict_truthiness(
    monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(safe_service, "load_safe_report", lambda: {
        "approvals": {
            "singles": {"approved_for_picks": False, "status": "not_approved", "reason": "thin"},
            "dnb": {"approved_for_picks": True, "status": "approved", "reason": "held out"},
        },
        "markets": {},
    })
    status = {row["market"]: row["approved_for_picks"] for row in safe_service.market_pick_status()}
    assert status == {"dnb": True, "singles": False}


def test_model_health_exposes_calibration_points_and_daily_top(
    monkeypatch: pytest.MonkeyPatch
) -> None:
    report = {
        "generated_at": "2030-01-01T00:00:00+00:00",
        "markets": {
            "dnb": {
                "approved_for_picks": True, "status": "approved",
                "reason": "held out", "calibration_version": "v-test",
            },
        },
        "approvals": {"dnb": True},
        "calibration_tables": {
            "dnb": {
                "version": "v-test", "method": "isotonic", "n_samples": 120,
                "points": [{"probability": 0.80, "calibrated": 0.82, "n": 60}],
            },
        },
        "daily_top": {
            "days_replayed": 10,
            "overall": {"picks": 3, "wins": 2, "hit_rate": 2 / 3, "n_priced_picks": 1},
        },
    }
    monkeypatch.setattr(safe_service, "load_safe_report", lambda: report)
    monkeypatch.setattr(safe_service, "market_pick_status", lambda: [{
        "market": "dnb", "approved_for_picks": True, "status": "approved",
        "reason": "held out", "calibration_version": "v-test",
    }])
    with TestClient(app) as local_client:
        payload = local_client.get("/safe-picks/model-health").json()
    assert payload["markets"][0]["approved_for_picks"] is True
    assert payload["markets"][0]["n_samples"] == 120
    assert payload["markets"][0]["points"][0]["calibrated"] == pytest.approx(0.82)
    assert payload["daily_top"]["days_replayed"] == 10


def test_match_analysis_and_notes(client: TestClient) -> None:
    analysis = client.get("/matches/m1/analysis").json()
    assert analysis["match"]["home_team"] == "Home FC"
    assert analysis["factors"]["head_to_head"]["sample_size"] == 6
    assert client.get("/matches/nope/analysis").status_code == 404
