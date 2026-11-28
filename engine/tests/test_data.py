"""Phase 1 checks: cleaning, team normalization, and offline import."""

from __future__ import annotations

import csv
import json
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import pytest

from engine.data.clean import TeamNormalizer, UnmatchedTeamWarning, load_history_csv, normalize_key
from engine.data.fetch_history import season_code, season_label
from engine.data.import_history import check_history_freshness, history_summary, sanity_stats


def make_csv(path: Path, rows: list[dict[str, object]]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    columns = list(dict.fromkeys(key for row in rows for key in row))
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)
    return path


@pytest.fixture
def sample_csv(tmp_path: Path) -> Path:
    rows = [
        {
            "Date": "03/08/2024", "HomeTeam": "Man United", "AwayTeam": "Man City",
            "FTHG": 1, "FTAG": 3, "FTR": "A", "HTHG": 0, "HTAG": 2,
            "HST": 3, "AST": 6, "HC": 4, "AC": 7, "HF": 10, "AF": 12,
            "HY": 1, "AY": 2, "HR": 0, "AR": 0, "Referee": "A Referee",
            "B365H": 2.50, "B365D": 3.40, "B365A": 2.80,
            "B365CH": 2.60, "B365CD": 3.30, "B365CA": 2.70,
            "B365>2.5": 1.90, "B365<2.5": 1.95,
            "AvgH": 2.45, "AvgD": 3.45, "AvgA": 2.85,
        },
        {
            "Date": "10/08/2024", "HomeTeam": "Arsenal", "AwayTeam": "Unknown FC",
            "FTHG": 0, "FTAG": 0, "FTR": "D",
            "B365H": 1.80, "B365D": 3.60, "B365A": 4.20,
            "B365>2.5": 2.10, "B365<2.5": 1.75,
        },
    ]
    return make_csv(tmp_path / "2024" / "E0.csv", rows)


def test_season_codes() -> None:
    assert season_code("2024") == "2425"
    assert season_code("1999") == "9900"
    assert season_label("2024") == "2024-25"


def test_team_normalizer_aliases_and_warnings() -> None:
    normalizer = TeamNormalizer()
    assert normalizer.normalize("Man Utd") == "Manchester United"
    assert normalizer.normalize("manchester united") == "Manchester United"
    assert normalizer.normalize("SPURS") == "Tottenham Hotspur"
    assert normalize_key("Brighton & Hove Albion") == "brighton and hove albion"
    assert normalizer.normalize("Brighton & Hove Albion") == "Brighton & Hove Albion"
    assert normalizer.normalize("Totally New United") == "Totally New United"
    assert "Totally New United" in normalizer.report()
    noisy = TeamNormalizer(warn=True)
    with pytest.warns(UnmatchedTeamWarning):
        noisy.normalize("Another New United")


def test_csv_cleaning_and_odds_extraction(sample_csv: Path) -> None:
    frame = load_history_csv(sample_csv, league="E0", season="2024")
    assert len(frame.matches) == 2
    assert frame.matches.loc[0, "home_team"] == "Manchester United"
    assert frame.matches.loc[0, "away_team"] == "Manchester City"
    assert frame.matches.loc[0, "season"] == "2024-25"
    assert int(frame.matches.loc[0, "home_corners"]) == 4
    assert pd.isna(frame.matches.loc[1, "home_corners"])
    assert int(frame.matches.loc[0, "home_goals"]) == 1
    assert int(frame.matches.loc[0, "home_first_half_goals"]) == 0
    assert int(frame.matches.loc[0, "away_first_half_goals"]) == 2
    assert int(frame.matches.loc[0, "home_shots_on_target"]) == 3
    assert int(frame.matches.loc[0, "away_shots_on_target"]) == 6
    assert pd.isna(frame.matches.loc[1, "home_first_half_goals"])  # optional columns stay nullable

    markets = set(frame.odds["market"])
    assert markets == {"1x2", "ou_goals"}
    closing = frame.odds[frame.odds["is_closing"]]
    assert len(closing) == 3
    assert set(frame.odds[frame.odds["selection"] == "over_2.5"]["odds"]) == {1.9, 2.1}
    assert "Unknown FC" in frame.unmatched

    stats = sanity_stats(frame)
    assert stats["matches_total"] == 2
    assert stats["odds_by_market"]["1x2"] == 12  # B365 open+closing and Avg open (row 1), B365 open (row 2)
    assert stats["missing_values"]["home_corners"] == 1


def test_aliases_file_is_valid_json() -> None:
    data = json.loads(Path(__file__).parents[1].joinpath("data", "aliases.json").read_text(encoding="utf-8"))
    assert "man utd" in data
    assert len(data) > 50


def test_import_writes_local_history_even_when_supabase_succeeds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sample_csv: Path
) -> None:
    from engine.data import import_history as importer

    processed = tmp_path / "processed"
    calls: list[object] = []
    monkeypatch.setattr(importer, "PROCESSED_DIR", processed)
    monkeypatch.setattr(importer, "is_available", lambda *args, **kwargs: True)
    monkeypatch.setattr(importer, "_import_to_db", lambda frame: calls.append(frame))

    stats = importer.import_history([sample_csv])

    assert stats["storage"] == "supabase"
    assert len(calls) == 1
    assert (processed / "history_matches.csv").exists()
    assert (processed / "history_odds.csv").exists()


def test_backtest_loaders_tolerate_missing_local_history(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from engine import backtest, safe_backtest

    monkeypatch.setattr(backtest, "PROCESSED_DIR", tmp_path)
    monkeypatch.setattr(safe_backtest, "PROCESSED_DIR", tmp_path)

    for loader in (backtest.load_history_locally, safe_backtest.load_history_locally):
        matches, odds = loader()
        assert matches.empty
        assert odds.empty


def test_history_freshness_guard_rejects_stale_in_season_data(tmp_path: Path) -> None:
    csv_path = make_csv(tmp_path / "2026" / "E0.csv", [
        {"Date": "25/11/2026", "HomeTeam": "Home FC", "AwayTeam": "Away FC", "FTHG": 1, "FTAG": 0},
    ])
    summary = history_summary([csv_path])
    assert summary["seasons"] == ["2026-27"]
    assert summary["newest_by_league"] == {"E0": "2026-11-25"}

    now = datetime(2026, 11, 27, tzinfo=timezone.utc)
    result = check_history_freshness(summary, now=now)
    assert result["fresh"] is True
    assert result["age_days"] == 2

    stale = {"newest_by_league": {"E0": "2026-11-01"}}
    with pytest.raises(RuntimeError, match="History is stale"):
        check_history_freshness(stale, now=now)

    # The June break is exempt; a stale file must not fail then.
    june = datetime(2026, 6, 20, tzinfo=timezone.utc)
    assert check_history_freshness(stale, now=june)["fresh"] is True
