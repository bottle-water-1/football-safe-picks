"""Phase 1 checks: strict no-lookahead features and rebuilt standings."""

from __future__ import annotations

import pandas as pd
import pytest

from engine.analysis.features import (
    FeatureValue,
    StandingsRow,
    build_features,
    goal_profile,
    head_to_head,
    importance,
    recent_form,
    referee_history,
    standings,
)
from engine.config import PROCESSED_DIR, RAW_DIR, Config
from engine.data.clean import load_history_csv

CUTOFF = "2025-01-15T12:00:00Z"


def _real_history() -> pd.DataFrame:
    """Use regenerated processed data, or the cached raw E0 CSV as a fallback."""
    processed = PROCESSED_DIR / "history_matches.csv"
    if processed.exists():
        return pd.read_csv(processed)
    raw = RAW_DIR / "2024" / "E0.csv"
    if raw.exists():
        return load_history_csv(raw, league="E0", season="2024").matches
    pytest.skip("cached football-data CSVs are not available")


def _row(
    key: str,
    kickoff: str,
    home: str,
    away: str,
    home_goals: int,
    away_goals: int,
    *,
    first_half: tuple[int, int] = (0, 0),
    shots: tuple[int, int] = (3, 2),
    fouls: tuple[int, int] = (10, 9),
    cards: tuple[int, int] = (1, 1),
    referee: str = "Ref A",
) -> dict[str, object]:
    return {
        "match_key": key,
        "league_code": "E0",
        "season": "2024-25",
        "kickoff": kickoff,
        "home_team": home,
        "away_team": away,
        "home_goals": home_goals,
        "away_goals": away_goals,
        "home_first_half_goals": first_half[0],
        "away_first_half_goals": first_half[1],
        "home_shots_on_target": shots[0],
        "away_shots_on_target": shots[1],
        "referee": referee,
        "home_fouls": fouls[0],
        "away_fouls": fouls[1],
        "home_yellows": cards[0],
        "away_yellows": cards[1],
        "home_reds": 0,
        "away_reds": 0,
    }


def _history() -> pd.DataFrame:
    """Eight finished matches strictly before CUTOFF."""
    rows = [
        _row("m1", "2025-01-02T12:00:00Z", "A", "B", 2, 0, first_half=(1, 0), shots=(5, 2)),
        _row("m2", "2025-01-04T12:00:00Z", "C", "A", 1, 1, first_half=(0, 1), shots=(3, 4)),
        _row("m3", "2025-01-06T12:00:00Z", "A", "D", 0, 0, shots=(2, 2)),
        _row("m4", "2025-01-08T12:00:00Z", "B", "A", 1, 2, first_half=(0, 1), shots=(3, 5)),
        _row("m5", "2025-01-10T12:00:00Z", "A", "C", 3, 1, first_half=(2, 0), shots=(6, 3)),
        _row("m6", "2025-01-12T12:00:00Z", "D", "A", 2, 2, first_half=(1, 1), shots=(4, 4)),
        _row("m7", "2025-01-13T12:00:00Z", "A", "B", 1, 0, shots=(3, 1)),
        _row("m8", "2025-01-14T12:00:00Z", "C", "D", 2, 0),
    ]
    return pd.DataFrame(rows)


def _config() -> Config:
    return Config(
        form_matches=3,
        h2h_matches=2,
        decay_half_life_days=30,
        referee_bias_min_n=2,
        late_season_matchday=1,
        congestion_days=3,
        importance_points=6,
        european_spots=2,
        relegation_spots=1,
    )


def _snapshot(history: pd.DataFrame, config: Config) -> dict[str, object]:
    table = standings(history, "E0", "2024", CUTOFF)
    return {
        "form_all": recent_form(history, "A", CUTOFF, config=config),
        "form_home": recent_form(history, "A", CUTOFF, venue="home", config=config),
        "form_away": recent_form(history, "A", CUTOFF, venue="away", config=config),
        "h2h": head_to_head(history, "A", "B", CUTOFF, config=config),
        "profile": goal_profile(history, "A", CUTOFF, config=config),
        "referee": referee_history(history, "Ref A", CUTOFF, config=config),
        "table": table,
        "importance": importance(
            {"home_team": "A", "away_team": "B"}, table, CUTOFF,
            history=history, config=config,
        ),
    }


def test_features_ignore_own_and_future_results() -> None:
    config = _config()
    clean = _history()
    baseline = _snapshot(clean, config)

    # The fixture itself sits exactly at the cutoff; another finished match
    # happens after it. Both carry absurd values that must never be visible.
    own = _row(
        "future-own", CUTOFF, "A", "B", 99, 99,
        first_half=(50, 50), shots=(99, 99), fouls=(99, 99), cards=(99, 99),
    )
    later = _row(
        "future-other", "2025-01-16T12:00:00Z", "C", "A", 99, 0,
        first_half=(50, 0), shots=(99, 0), fouls=(99, 0), cards=(99, 0),
    )
    leaky = pd.concat([clean, pd.DataFrame([own, later])], ignore_index=True)
    assert _snapshot(leaky, config) == baseline

    # Changing the leaked results again still cannot move any feature.
    leaky.loc[leaky["match_key"] == "future-own", "home_goals"] = 1234
    leaky.loc[leaky["match_key"] == "future-other", "away_goals"] = 1234
    assert _snapshot(leaky, config) == baseline

    # Sanity-check the numbers so an all-zero "unknown" result cannot pass.
    assert baseline["form_all"].sample_size == 3  # type: ignore[union-attr]
    assert baseline["form_all"].value["points_per_game"] == pytest.approx(7 / 3)  # type: ignore[union-attr]
    assert baseline["form_all"].value["goals_for"] == pytest.approx(2.0)  # type: ignore[union-attr]
    assert baseline["form_all"].value["shots_on_target_for"] == pytest.approx(13 / 3)  # type: ignore[union-attr]
    assert baseline["form_home"].sample_size == 3  # type: ignore[union-attr]
    assert baseline["form_away"].sample_size == 3  # type: ignore[union-attr]
    assert baseline["h2h"].sample_size == 2  # type: ignore[union-attr]
    assert baseline["h2h"].value["home_wins"] == 2  # type: ignore[union-attr]
    assert baseline["profile"].sample_size == 7  # type: ignore[union-attr]
    assert baseline["profile"].value["first_half_goal_share"] == pytest.approx(7 / 16)  # type: ignore[union-attr]
    assert baseline["referee"].sample_size == 8  # type: ignore[union-attr]
    assert baseline["referee"].value["bias"]["status"] == "ok"  # type: ignore[union-attr]

    table = baseline["table"]
    assert [row.team for row in table] == ["A", "C", "D", "B"]  # type: ignore[union-attr]
    assert table[0].played == 7  # type: ignore[union-attr]
    assert table[0].points == 15  # type: ignore[union-attr]
    assert "fixture_congestion" in baseline["importance"].value["flags"]  # type: ignore[union-attr]


def test_optional_columns_are_reported_as_missing() -> None:
    config = _config()
    legacy = _history().drop(
        columns=[
            "home_first_half_goals", "away_first_half_goals",
            "home_shots_on_target", "away_shots_on_target",
            "referee", "home_fouls", "away_fouls", "home_yellows", "away_yellows",
            "home_reds", "away_reds",
        ]
    )
    profile = goal_profile(legacy, "A", CUTOFF, config=config)
    assert profile.sample_size == 7
    assert profile.value["first_half_goal_share"] is None
    assert "home_first_half_goals" in profile.missing

    form = recent_form(legacy, "A", CUTOFF, config=config)
    assert form.sample_size == 3
    assert form.value["shots_on_target_for"] is None

    referee = referee_history(legacy, "Ref A", CUTOFF, config=config)
    assert referee.sample_size == 0
    assert referee.value["status"] == "unknown"

    unknown_form = recent_form(legacy, "Never Played FC", CUTOFF, config=config)
    assert isinstance(unknown_form, FeatureValue)
    assert unknown_form.sample_size == 0
    assert unknown_form.value["status"] == "unknown"


def test_importance_is_unknown_early_and_flags_late_season() -> None:
    history = _history()
    table = standings(history, "E0", "2024", CUTOFF)
    early = importance(
        {"home_team": "A", "away_team": "B"}, table, CUTOFF,
        history=history, config=Config(late_season_matchday=30),
    )
    assert early.value["status"] == "unknown"
    assert early.sample_size == 10  # 7 matches for A + 3 for B

    late_table = [
        StandingsRow(team="Leader", position=1, played=38, points=80, gf=80, ga=30, gd=50),
        StandingsRow(team="Chaser", position=2, played=38, points=76, gf=70, ga=35, gd=35),
        StandingsRow(team="Mid", position=3, played=38, points=45, gf=45, ga=45, gd=0),
        StandingsRow(team="Bottom", position=4, played=38, points=30, gf=30, ga=60, gd=-30),
    ]
    config = Config(
        late_season_matchday=30, importance_points=6, european_spots=1, relegation_spots=1,
    )
    top = importance(
        {"home_team": "Leader", "away_team": "Chaser"}, late_table,
        "2025-05-26T00:00:00Z", config=config,
    )
    assert set(top.value["flags"]) == {"title_race", "european_race"}

    bottom = importance(
        {"home_team": "Mid", "away_team": "Bottom"}, late_table,
        "2025-05-26T00:00:00Z", config=config,
    )
    assert "relegation_battle" in bottom.value["flags"]

    dead_table = [
        StandingsRow(team="Leader", position=1, played=38, points=90, gf=90, ga=30, gd=60),
        StandingsRow(team="Europe", position=2, played=38, points=80, gf=80, ga=35, gd=45),
        StandingsRow(team="Safe A", position=3, played=38, points=60, gf=60, ga=40, gd=20),
        StandingsRow(team="Safe B", position=4, played=38, points=55, gf=55, ga=40, gd=15),
        StandingsRow(team="Drop", position=5, played=38, points=40, gf=40, ga=60, gd=-20),
        StandingsRow(team="Bottom", position=6, played=38, points=25, gf=25, ga=70, gd=-45),
    ]
    dead = importance(
        {"home_team": "Safe A", "away_team": "Safe B"}, dead_table,
        "2025-05-26T00:00:00Z", config=config,
    )
    assert dead.value["flags"] == ["dead_rubber"]


def test_standings_match_known_season_from_csv() -> None:
    history = _real_history()
    table = standings(history, "E0", "2024", "2025-05-26T00:00:00Z")
    assert len(table) == 20
    assert all(row.played == 38 for row in table)
    top = [(row.team, row.points, row.gd) for row in table[:7]]
    assert top == [
        ("Liverpool", 84, 45),
        ("Arsenal", 74, 35),
        ("Manchester City", 71, 28),
        ("Chelsea", 69, 21),
        ("Newcastle United", 66, 21),
        ("Aston Villa", 66, 7),
        ("Nottingham Forest", 65, 12),
    ]
    assert [(row.team, row.points) for row in table[-3:]] == [
        ("Leicester City", 25), ("Ipswich Town", 22), ("Southampton", 12),
    ]
    assert [row.position for row in table] == list(range(1, 21))

    midseason = standings(history, "E0", "2024", "2024-12-31T00:00:00Z")
    assert len(midseason) == 20
    assert max(row.played for row in midseason) <= 20


def test_build_features_normalizes_names_and_wraps_values() -> None:
    config = _config()
    match = {
        "match_key": "fixture", "league_code": "E0", "season": "2024",
        "kickoff": CUTOFF, "home_team": "A", "away_team": "B", "referee": "Ref A",
    }
    features = build_features(_history(), match, config=config)
    assert all(isinstance(value, FeatureValue) for value in features.values())
    assert features["recent_form_home"].sample_size == 3
    assert features["standings"].sample_size == 8  # eight finished CSV matches
    assert features["importance"].value["status"] == "ok"

    history = _real_history()
    alias_match = {
        "league_code": "E0", "season": "2024", "kickoff": "2025-05-26T00:00:00Z",
        "home_team": "Man Utd", "away_team": "Arsenal",
    }
    alias_features = build_features(history, alias_match)
    assert alias_features["recent_form_home"].value["team"] == "Manchester United"
    assert alias_features["recent_form_home"].sample_size > 0
