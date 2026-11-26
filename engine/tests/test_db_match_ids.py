"""Live fixtures from new competitions must be persistable."""

from __future__ import annotations

from engine import run_daily
from engine.config import CONFIG
from engine.data.fetch_odds import SPORT_KEYS


class FakeDB:
    def __init__(self) -> None:
        self.rows: dict[str, list[dict]] = {
            "leagues": [{"id": 1, "code": "E0"}],
            "teams": [],
            "matches": [],
        }
        self._next_id = 2

    def select(self, table, columns, *args, **kwargs):
        return [dict(row) for row in self.rows[table]]

    def insert(self, table, rows, *, upsert=False, on_conflict=None, returning=False):
        stored = []
        for row in rows:
            item = {**row, "id": self._next_id}
            self._next_id += 1
            self.rows[table].append(item)
            stored.append(item)
        return stored if returning else []


def test_new_league_and_teams_are_created(monkeypatch) -> None:
    client = FakeDB()
    monkeypatch.setattr(run_daily, "db", lambda config=None: client)
    fixture = {
        "id": "ucl-1", "league": "UCL", "season": "2026-27",
        "kickoff": "2026-12-01T20:00:00Z", "status": "scheduled",
        "home_team": "Ajax", "away_team": "Porto",
    }

    mapping = run_daily._db_match_ids([fixture], CONFIG)

    assert mapping["ucl-1"] > 0
    assert [row["code"] for row in client.rows["leagues"]] == ["E0", "UCL"]
    assert {row["name"] for row in client.rows["teams"]} == {"Ajax", "Porto"}


def test_europa_competitions_are_mapped() -> None:
    assert SPORT_KEYS["UEL"] == "soccer_uefa_europa_league"
    assert SPORT_KEYS["UECL"] == "soccer_uefa_europa_conference_league"
