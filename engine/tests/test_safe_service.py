"""Checks for UTC snapshot filtering and honest skip reporting."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

import pandas as pd
import pytest

import api.repository as repository
from engine import safe_service


def test_matches_for_date_uses_utc_not_raw_offset(monkeypatch: pytest.MonkeyPatch) -> None:
    class FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> datetime:
            return datetime(2026, 11, 27, 12, tzinfo=timezone.utc)

    monkeypatch.setattr(safe_service, "datetime", FrozenDatetime)
    snapshot = {
        "generated_at": "2026-11-27T04:00:00+00:00",
        "source": "test",
        "matches": [
            {"id": 1, "kickoff": "2026-11-27T19:30:00+00:00"},
            # 23:30 in UTC-2 is already 2026-11-28 in UTC.
            {"id": 2, "kickoff": "2026-11-27T23:30:00-02:00"},
        ],
    }
    assert [row["id"] for row in safe_service._matches_for_date(snapshot, "2026-11-27")] == [1]
    assert [row["id"] for row in safe_service._matches_for_date(snapshot, "2026-11-28")] == [2]
    assert safe_service.snapshot_date(snapshot) == "2026-11-27"


def test_missing_fixtures_get_snapshot_message_not_no_pick() -> None:
    snapshot = {
        "generated_at": "2026-11-20T04:00:00+00:00",
        "source": "local-snapshot",
        "matches": [{"id": 1, "kickoff": "2026-11-20T19:30:00+00:00"}],
    }
    status = safe_service.fixture_data_status(snapshot, "2026-11-27")
    assert status["has_fixtures"] is False
    assert status["message"] == (
        "No fixture data for this date (snapshot from 2026-11-20T04:00:00+00:00)"
    )
    daily = safe_service.build_daily("2026-11-27", snapshot)
    assert daily.picks == ()
    assert daily.message == status["message"]
    assert daily.fixture_data == status


def test_load_safe_report_prefers_fresh_hosted_market_status(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    local_path = tmp_path / "safe_backtest.json"
    local_path.write_text(json.dumps({
        "generated_at": "2030-01-01T00:00:00+00:00",
        "markets": {"dnb": {"plain_english": "stale local verdict"}},
    }), encoding="utf-8")
    monkeypatch.setattr(safe_service, "SAFE_BACKTEST_PATH", local_path)
    hosted_row = {
        "market": "dnb",
        "status": "approved",
        "approved_for_picks": True,
        "calibration_version": "v-hosted",
        "updated_at": "2031-01-01T00:00:00+00:00",
        "approval_detail": json.dumps({
            "reason": "high-probability bucket accurate on holdout",
            "high_probability": {
                "holdout": {"count": 320, "interval_95": [0.84, 0.91]}
            },
        }),
        "detail": json.dumps({
            "plain_english": "fresh hosted verdict",
            "calibration": {"version": "v-hosted", "points": []},
        }),
        "holdout_stats": json.dumps({"brier": 0.1}),
        "buckets": json.dumps({}),
    }
    monkeypatch.setattr(repository, "load_hosted_market_status", lambda: {"dnb": hosted_row})
    monkeypatch.setattr(repository, "load_snapshot", lambda: {
        "market_status": {"dnb": {"updated_at": "2020-01-01T00:00:00+00:00"}}
    })

    report = safe_service.load_safe_report()
    assert report["source"] == "supabase market_status"
    assert report["markets"]["dnb"]["plain_english"] == "fresh hosted verdict"
    assert report["approved_markets"] == ["dnb"]
    assert report["approvals"] == {"dnb": True}


def test_market_pick_status_surfaces_held_out_interval_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plain = "When the app says 85%, it landed 88% of the time (n = 320 (95% interval 84%-91%))."
    monkeypatch.setattr(safe_service, "load_safe_report", lambda: {
        "markets": {"dnb": {
            "approved_for_picks": True, "status": "approved", "reason": "holdout",
            "plain_english": plain,
        }},
        "approvals": {"dnb": True},
    })
    row = safe_service.market_pick_status()[0]
    assert row["plain_english"] == plain


def test_missing_history_teams_are_reported_as_skipped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeModel:
        team_matches = {
            "Werder Bremen": 120,
            "Borussia Monchengladbach": 120,
            "Brest": 0,
            "Paris FC": 0,
        }

        def __init__(self, config: Any) -> None:
            self.config = config

        def fit(self, history: pd.DataFrame, as_of: Any) -> "FakeModel":
            return self

        def can_predict(self, home: str, away: str) -> bool:
            return all(self.team_matches.get(team, 0) >= 8 for team in (home, away))

    report = {
        "markets": {"dnb": {"calibration_version": "v-test"}},
        "calibration_tables": {
            "dnb": {
                "version": "v-test", "method": "isotonic", "fit_on": "test",
                "n_samples": 2,
                "points": [{"probability": 0.5, "calibrated": 0.5, "n": 1}],
            },
        },
    }
    snapshot = {
        "generated_at": "2026-11-27T04:00:00+00:00",
        "source": "test",
        "matches": [
            {
                "id": 1, "league": "F1", "kickoff": "2026-11-27T19:45:00+00:00",
                "home_team": "Brest", "away_team": "Paris FC",
            },
        ],
        "odds": [],
    }
    monkeypatch.setattr(safe_service, "load_history_locally", lambda: (pd.DataFrame([{"kickoff": "2026-01-01T00:00:00Z"}]), pd.DataFrame()))
    monkeypatch.setattr(safe_service, "load_safe_report", lambda: report)
    monkeypatch.setattr(safe_service, "GoalModel", FakeModel)

    skipped: list[dict[str, Any]] = []
    candidates = safe_service.build_candidates(
        "2026-11-27", snapshot, skipped_out=skipped
    )
    assert candidates == []
    assert {row["team"] for row in skipped} == {"Brest", "Paris FC"}
    assert all(row["reason"] == "no data, skipped" for row in skipped)
    assert all(row["required_sample_size"] == 8 for row in skipped)
