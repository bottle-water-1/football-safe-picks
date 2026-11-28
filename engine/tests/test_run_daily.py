"""Phase 6/7 check: the daily dry run produces an honest snapshot offline."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pandas as pd
import pytest

from api import repository
from engine import run_daily, safe_service


@pytest.fixture
def synthetic_history() -> tuple[pd.DataFrame, pd.DataFrame]:
    dates = pd.date_range("2024-01-01", periods=21, tz="UTC")
    rows = []
    for i, kickoff in enumerate(dates):
        home_goals = 2 if i % 3 else 1
        away_goals = 0 if i % 2 == 0 else 1
        rows.append({
            "match_key": f"E0|2024-24|{i}",
            "league_code": "E0", "season": "2024-25",
            "kickoff": kickoff.isoformat(), "home_team": "Alpha FC", "away_team": "Beta FC",
            "home_goals": home_goals, "away_goals": away_goals,
            "home_corners": None, "away_corners": None,
        })
    history = pd.DataFrame(rows)
    odds = pd.DataFrame([
        {"match_key": "E0|2024-24|20", "bookmaker": "B365", "market": "1x2",
         "selection": selection, "line": 0.0, "odds": 4.0, "is_closing": False}
        for selection in ("home", "draw", "away")
    ])
    return history, odds


def test_dry_run_writes_predictions_and_value_bets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, synthetic_history: tuple[pd.DataFrame, pd.DataFrame]
) -> None:
    history, odds = synthetic_history
    snapshot_path = tmp_path / "snapshot.json"
    status_path = tmp_path / "market_status.json"
    status_path.write_text(json.dumps({
        "1x2": {"market": "1x2", "status": "approved"},
        "ou_goals": {"market": "ou_goals", "status": "rejected"},
    }), encoding="utf-8")
    monkeypatch.setattr(run_daily, "SNAPSHOT_PATH", snapshot_path)
    monkeypatch.setattr(run_daily, "MARKET_STATUS_PATH", status_path)
    monkeypatch.setattr(run_daily, "_load_history", lambda: (history, odds))
    monkeypatch.setattr(run_daily, "persist_snapshot", lambda *a, **k: False)

    snapshot = run_daily.run_daily(skip_live=True)
    assert snapshot["source"] == "historical-demo"
    assert snapshot["predictions"]
    assert {"1x2", "ou_goals", "btts"}.issubset({row["market"] for row in snapshot["predictions"]})
    assert snapshot["value_bets"]
    assert all(bet["market"] == "1x2" for bet in snapshot["value_bets"])
    assert snapshot["value_bets"][0]["edge"] > 0
    assert snapshot["value_bets"][0]["suggested_stake_pct"] <= 0.02
    assert snapshot_path.exists()
    assert json.loads(snapshot_path.read_text(encoding="utf-8"))["source"] == "historical-demo"


def test_rejected_markets_produce_no_value_bets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, synthetic_history: tuple[pd.DataFrame, pd.DataFrame]
) -> None:
    history, odds = synthetic_history
    status_path = tmp_path / "market_status.json"
    status_path.write_text(json.dumps({"1x2": {"market": "1x2", "status": "rejected"}}), encoding="utf-8")
    monkeypatch.setattr(run_daily, "SNAPSHOT_PATH", tmp_path / "snapshot.json")
    monkeypatch.setattr(run_daily, "MARKET_STATUS_PATH", status_path)
    monkeypatch.setattr(run_daily, "_load_history", lambda: (history, odds))
    monkeypatch.setattr(run_daily, "persist_snapshot", lambda *a, **k: False)
    snapshot = run_daily.run_daily(skip_live=True)
    assert snapshot["predictions"]
    assert snapshot["value_bets"] == []


def test_auto_settlement_records_closing_odds(
    monkeypatch: pytest.MonkeyPatch, synthetic_history: tuple[pd.DataFrame, pd.DataFrame]
) -> None:
    history, _ = synthetic_history
    monkeypatch.setattr(run_daily, "is_available", lambda *a, **k: False)
    match = {
        "id": "E0|2024-24|20", "status": "finished",
        "home_goals": 2, "away_goals": 0, "home_corners": None, "away_corners": None,
    }
    bet = {
        "id": "local-1", "match_id": match["id"], "market": "1x2", "selection": "home",
        "line": 0.0, "odds": 4.0, "stake": 10.0, "stake_pct": 0.01,
        "result": "pending", "profit": None, "closing_odds": None,
    }
    snapshot = {"paper_bets": [bet]}
    closing = [{
        "match_id": match["id"], "market": "1x2", "selection": "home",
        "line": 0.0, "odds": 3.5, "is_closing": True,
    }]
    count = run_daily.settle_pending_bets(snapshot, [match], history, closing)
    assert count == 1
    assert bet["result"] == "won"
    assert bet["profit"] == 30.0
    assert bet["closing_odds"] == 3.5


def _safe_row(match_id: str, home: str, away: str, kickoff: str) -> dict[str, Any]:
    return {
        "match_id": match_id,
        "match": {
            "home": home, "away": away, "league": "E0",
            "kickoff": kickoff, "match_id": match_id,
        },
        "market": "double_chance", "selection": "1X", "line": 0.0,
        "raw_prob": 0.85, "calibrated_prob": 0.85, "safety_score": 0.85,
        "fair_odds": 1.0 / 0.85, "stage": "provisional",
        "reasons": [], "risks": [], "sample_size": 50,
    }


def test_daily_run_stores_safe_picks_and_settles_past_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    synthetic_history: tuple[pd.DataFrame, pd.DataFrame],
) -> None:
    history, odds = synthetic_history
    status_path = tmp_path / "market_status.json"
    status_path.write_text(json.dumps({"1x2": {"market": "1x2", "status": "approved"}}), encoding="utf-8")
    monkeypatch.setattr(run_daily, "SNAPSHOT_PATH", tmp_path / "snapshot.json")
    monkeypatch.setattr(run_daily, "MARKET_STATUS_PATH", status_path)
    monkeypatch.setattr(repository, "SAFE_PICKS_PATH", tmp_path / "safe_picks.json")
    monkeypatch.setattr(repository, "is_available", lambda *a, **k: False)
    monkeypatch.setattr(run_daily, "_load_history", lambda: (history, odds))
    monkeypatch.setattr(run_daily, "persist_snapshot", lambda *a, **k: False)

    kickoff = "2024-01-21T00:00:00+00:00"
    row = _safe_row("E0|2024-24|20", "Alpha FC", "Beta FC", kickoff)
    first = repository.upsert_safe_picks("2024-01-21", [row])
    pick_id = first[0]["id"]
    repository.update_safe_pick(pick_id, {"played": True, "user_odds": 1.18})

    daily = SimpleNamespace(
        date="2024-01-21", picks=(), combined_probability=0.0,
        reality_check={"lines": []}, message="",
    )
    monkeypatch.setattr(
        safe_service, "build_daily", lambda date, snap=None, cfg=None: daily
    )
    monkeypatch.setattr(
        safe_service, "rows_from_daily", lambda value: [dict(row)]
    )

    snapshot = run_daily.run_daily(skip_live=True)
    assert snapshot["safe_picks_run"]["stored"] == 1
    assert snapshot["safe_picks_run"]["settled"] == 1

    stored = {item["id"]: item for item in repository.load_safe_picks()["picks"]}
    assert len(stored) == 1
    settled = stored[pick_id]
    assert settled["played"] is True
    assert settled["user_odds"] == pytest.approx(1.18)
    assert settled["result"] == "won"
    assert settled["score"] == "2-0"
    assert settled["settled_by"] == "results"
    assert settled["superseded"] is False


def test_safe_pick_rerun_preserves_state_and_archives_stale_pick(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(repository, "SAFE_PICKS_PATH", tmp_path / "safe_picks.json")
    monkeypatch.setattr(repository, "is_available", lambda *a, **k: False)
    first_row = _safe_row("m1", "Home FC", "Away FC", "2030-01-01T15:00:00+00:00")
    second_row = _safe_row("m2", "Other FC", "Rivals FC", "2030-01-01T17:00:00+00:00")

    initial = repository.upsert_safe_picks("2030-01-01", [first_row, second_row])
    pick_id = initial[0]["id"]
    repository.update_safe_pick(pick_id, {
        "played": True, "user_odds": 1.22, "result": "won", "score": "2-1",
    })

    rerun = repository.upsert_safe_picks("2030-01-01", [second_row, first_row])
    assert [row["id"] for row in rerun] == [initial[1]["id"], pick_id]
    stored = {row["id"]: row for row in repository.load_safe_picks()["picks"]}
    assert stored[pick_id]["rank"] == 2
    assert stored[pick_id]["played"] is True
    assert stored[pick_id]["user_odds"] == pytest.approx(1.22)
    assert stored[pick_id]["result"] == "won"

    repository.upsert_safe_picks("2030-01-01", [second_row])
    final = {row["id"]: row for row in repository.load_safe_picks()["picks"]}
    assert final[pick_id]["superseded"] is True
    assert final[pick_id]["result"] == "won"
    assert len(final) == 2


def test_safe_settlement_skips_future_picks_and_voids_draw_no_bet(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(repository, "SAFE_PICKS_PATH", tmp_path / "safe_picks.json")
    monkeypatch.setattr(repository, "is_available", lambda *a, **k: False)
    past = _safe_row("m-past", "Home FC", "Away FC", "2024-01-01T15:00:00+00:00")
    past.update({"market": "dnb", "selection": "1_DNB"})
    future = _safe_row("m-future", "Future FC", "Rivals FC", "2030-01-01T15:00:00+00:00")
    repository.upsert_safe_picks("2024-01-01", [past])
    repository.upsert_safe_picks("2030-01-01", [future])

    history = pd.DataFrame([{
        "match_key": "m-past", "kickoff": "2024-01-01T15:00:00+00:00",
        "home_team": "Home FC", "away_team": "Away FC",
        "home_goals": 1, "away_goals": 1,
    }])
    count = run_daily.settle_pending_safe_picks(
        {}, [], history, now=pd.Timestamp("2024-01-02T00:00:00+00:00")
    )
    assert count == 1
    stored = {row["match_id"]: row for row in repository.load_safe_picks()["picks"]}
    assert stored["m-past"]["result"] == "void"
    assert stored["m-past"]["score"] == "1-1"
    assert stored["m-future"]["result"] == "pending"


def test_safe_fit_as_of_never_includes_the_earliest_fixture() -> None:
    earlier = pd.Timestamp("2024-01-01T15:00:00+00:00")
    later = pd.Timestamp("2024-01-01T18:00:00+00:00")
    cutoff = safe_service._fit_as_of([
        {"kickoff": earlier.isoformat()}, {"kickoff": later.isoformat()},
    ])
    assert cutoff == earlier
    assert cutoff < later

    future = pd.Timestamp.now(tz="UTC") + pd.Timedelta(days=1)
    future_cutoff = safe_service._fit_as_of([{"kickoff": future.isoformat()}])
    assert future_cutoff < future


def test_persist_snapshot_publishes_utc_snapshot_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    writes: list[tuple[str, list[dict[str, Any]], dict[str, Any]]] = []

    class FakeClient:
        def select(self, table: str, columns: str = "*", **kwargs: Any) -> list[dict[str, Any]]:
            if table == "teams":
                return [{"id": 1, "name": "Home FC"}, {"id": 2, "name": "Away FC"}]
            if table == "leagues":
                return [{"id": 1, "code": "E0"}]
            return []

        def insert(
            self, table: str, rows: Any, *, upsert: bool = False,
            on_conflict: str | None = None, **kwargs: Any
        ) -> list[dict[str, Any]]:
            payload = [dict(row) for row in rows]
            writes.append((table, payload, {"upsert": upsert, "on_conflict": on_conflict}))
            return [{"id": 99}] if table == "matches" else []

    monkeypatch.setattr(run_daily, "is_available", lambda *a, **k: True)
    monkeypatch.setattr(run_daily, "db", lambda *a, **k: FakeClient())
    snapshot = {
        "generated_at": "2026-11-27T15:43:30.935086+00:00",
        "source": "the-odds-api",
        "matches": [
            # Raw offset is still 2026-11-27, but this fixture is 2026-11-28 UTC.
            {"id": "m1", "league": "E0", "kickoff": "2026-11-27T23:30:00-02:00",
             "home_team": "Home FC", "away_team": "Away FC", "status": "scheduled"},
        ],
        "odds": [], "predictions": [], "value_bets": [],
    }

    assert run_daily.persist_snapshot(snapshot, run_daily.CONFIG) is True
    settings = [rows for table, rows, _ in writes if table == "settings"]
    assert settings and settings[0] == [
        {"key": "snapshot_generated_at", "value": "2026-11-27T15:43:30.935086+00:00"},
        {"key": "snapshot_source", "value": "the-odds-api"},
        {"key": "snapshot_date", "value": "2026-11-28"},
    ]
    assert any(meta["upsert"] and meta["on_conflict"] == "key"
               for table, _, meta in writes if table == "settings")
