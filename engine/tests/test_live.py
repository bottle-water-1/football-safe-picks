"""Phase 6 checks: mocked live fetches and quota tracking."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from engine.config import CONFIG
from engine.data import fetch_fixtures, fetch_odds, quota
from engine.data.clean import TeamNormalizer


class FakeResponse:
    def __init__(self, payload: object, status_code: int = 200, headers: dict[str, str] | None = None) -> None:
        self._payload = payload
        self.status_code = status_code
        self.headers = headers or {}

    def json(self) -> object:
        return self._payload


class FakeClient:
    def __init__(self, response: FakeResponse) -> None:
        self.response = response
        self.calls: list[tuple[str, dict]] = []

    def get(self, url: str, **kwargs: object) -> FakeResponse:
        self.calls.append((url, dict(kwargs)))
        return self.response

    def close(self) -> None:
        return None


def test_quota_ledger_respects_headers_and_period(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(quota, "PROCESSED_DIR", tmp_path)
    quota.record_call("odds", remaining_header=10, limit_header=500)
    quota.record_call("odds", remaining_header=9)
    data = quota.read_quota("odds")
    assert data["calls"] == 2
    assert data["remaining"] == 9
    assert quota.remaining("odds") == 9


def test_fetch_fixtures_maps_status_and_normalizes_teams(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = {
        "response": [{
            "fixture": {
                "id": 123, "date": "2030-01-01T15:00:00Z",
                "status": {"short": "NS"}, "referee": "Ref One",
            },
            "league": {"id": 39, "name": "Premier League", "season": 2030, "code": "E0"},
            "teams": {"home": {"name": "Arsenal"}, "away": {"name": "Chelsea"}},
            "goals": {"home": None, "away": None},
        }]
    }
    client = FakeClient(FakeResponse(payload, headers={"x-ratelimit-requests-remaining": "50"}))
    config = replace(CONFIG, api_football_key="test-key", api_football_leagues=("E0:39",))
    monkeypatch.setattr(fetch_fixtures, "CACHE_PATH", tmp_path / "fixtures.json")
    monkeypatch.setattr(fetch_fixtures, "remaining", lambda *a, **k: 50)
    monkeypatch.setattr(fetch_fixtures, "record_call", lambda *a, **k: {})
    monkeypatch.setattr(
        fetch_fixtures, "_normalizer",
        lambda: TeamNormalizer(aliases={"arsenal": "Arsenal", "chelsea": "Chelsea"}),
    )
    rows = fetch_fixtures.fetch_live_fixtures(config, client=client)
    assert len(rows) == 1
    assert rows[0]["home_team"] == "Arsenal" and rows[0]["status"] == "scheduled"
    assert rows[0]["home_goals"] is None and rows[0]["id"] == "123"
    assert client.calls[0][0].endswith("/fixtures")


def test_fixtures_from_odds_events_are_real_and_normalized(
    monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        fetch_fixtures, "_normalizer",
        lambda: TeamNormalizer(aliases={"arsenal": "Arsenal", "chelsea": "Chelsea"}),
    )
    events = [("soccer_epl", {
        "id": "abc123", "home_team": "Arsenal", "away_team": "Chelsea",
        "commence_time": "2030-01-01T15:00:00Z",
    })]
    fixtures = fetch_odds.fixtures_from_events(events)
    assert len(fixtures) == 1
    assert fixtures[0]["id"] == "odds-abc123"
    assert fixtures[0]["league"] == "E0"
    assert fixtures[0]["status"] == "scheduled"
    assert fixtures[0]["home_goals"] is None


def test_fetch_odds_parses_markets_and_logs_quota(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    event = {
        "home_team": "Arsenal", "away_team": "Chelsea",
        "bookmakers": [{
            "title": "Test Book", "key": "test",
            "markets": [
                {"key": "h2h", "outcomes": [
                    {"name": "Arsenal", "price": 2.1},
                    {"name": "Draw", "price": 3.2},
                    {"name": "Chelsea", "price": 3.5},
                ]},
                {"key": "totals", "outcomes": [
                    {"name": "Over", "point": 2.5, "price": 1.95},
                    {"name": "Under", "point": 2.5, "price": 1.85},
                ]},
            ],
        }],
    }
    client = FakeClient(FakeResponse([event], headers={"x-quota-remaining": "420", "x-quota-limit": "500"}))
    config = replace(
        CONFIG, odds_api_key="test-key", odds_api_sports=("soccer_epl",),
        odds_api_regions="uk", odds_api_markets="h2h,totals",
    )
    recorded: list[dict] = []
    monkeypatch.setattr(fetch_odds, "CACHE_PATH", tmp_path / "odds.json")
    monkeypatch.setattr(fetch_odds, "remaining", lambda *a, **k: 420)
    monkeypatch.setattr(fetch_odds, "record_call", lambda source, **kw: recorded.append({"source": source, **kw}))
    monkeypatch.setattr(fetch_odds, "load_cached_odds", lambda: [])
    monkeypatch.setattr(
        fetch_fixtures, "_normalizer",
        lambda: TeamNormalizer(aliases={"arsenal": "Arsenal", "chelsea": "Chelsea"}),
    )
    fixtures = [{"id": "m1", "league": "E0", "home_team": "Arsenal", "away_team": "Chelsea"}]
    quotes = fetch_odds.fetch_live_odds(fixtures, config, client=client)
    selections = {(q["market"], q["selection"]) for q in quotes}
    assert ("1x2", "home") in selections and ("1x2", "draw") in selections
    assert ("ou_goals", "over_2.5") in selections
    assert recorded[0]["remaining_header"] == 420
