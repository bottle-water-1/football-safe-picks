"""Match features computed from finished CSV matches only.

Every feature goes through :func:`prior_matches`, which enforces a strict
``kickoff < as_of`` cutoff. A match being predicted can never see its own
result, and later results can never leak backwards. Each feature returns a
:class:`FeatureValue` carrying its sample size so thin data lowers safety
instead of quietly looking stronger.

No network calls and no paid data are used here: only the cleaned history
CSV, existing team aliases and the already-fitted goal model.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from typing import Any, Mapping, Sequence

import numpy as np
import pandas as pd

from engine.config import CONFIG, Config
from engine.data.clean import TeamNormalizer
from engine.data.fetch_history import season_label
from engine.models.goal_model import GoalModel

REQUIRED_COLUMNS = {"kickoff", "home_team", "away_team", "home_goals", "away_goals"}
OPTIONAL_GOAL_COLUMNS = ("home_first_half_goals", "away_first_half_goals")
OPTIONAL_SHOT_COLUMNS = ("home_shots_on_target", "away_shots_on_target")
OPTIONAL_REFEREE_COLUMNS = (
    "home_fouls", "away_fouls", "home_yellows", "away_yellows", "home_reds", "away_reds",
)


@dataclass(frozen=True)
class FeatureValue:
    """A feature value together with the number of matches behind it."""

    value: Any
    sample_size: int
    source: str = "history_csv"
    missing: tuple[str, ...] = ()


@dataclass(frozen=True)
class StandingsRow:
    """One team's rebuilt league-table row at a cutoff."""

    team: str
    position: int = 0
    played: int = 0
    wins: int = 0
    draws: int = 0
    losses: int = 0
    gf: int = 0
    ga: int = 0
    gd: int = 0
    points: int = 0


def _to_utc(value: Any) -> pd.Timestamp:
    ts = pd.Timestamp(value)
    return ts.tz_localize("UTC") if ts.tzinfo is None else ts.tz_convert("UTC")


def _numeric(frame: pd.DataFrame, column: str) -> pd.Series:
    if column not in frame.columns:
        return pd.Series(np.nan, index=frame.index, dtype="float64")
    return pd.to_numeric(frame[column], errors="coerce")


def prior_matches(history: pd.DataFrame, as_of: Any) -> pd.DataFrame:
    """Finished matches strictly before ``as_of``, oldest first.

    This is the single gate every feature uses. Naive timestamps are treated
    as UTC; a match at exactly the cutoff is excluded.
    """
    if history is None or not isinstance(history, pd.DataFrame) or history.empty:
        return pd.DataFrame()
    if not REQUIRED_COLUMNS.issubset(history.columns):
        return pd.DataFrame()

    cutoff = _to_utc(as_of)
    frame = history.copy()
    frame["kickoff"] = pd.to_datetime(frame["kickoff"], errors="coerce", utc=True)
    frame["home_goals"] = _numeric(frame, "home_goals")
    frame["away_goals"] = _numeric(frame, "away_goals")
    mask = (
        frame["kickoff"].notna()
        & (frame["kickoff"] < cutoff)
        & frame["home_goals"].notna()
        & frame["away_goals"].notna()
    )
    frame = frame.loc[mask].copy()
    sort_columns = ["kickoff"] + (["match_key"] if "match_key" in frame.columns else [])
    return frame.sort_values(sort_columns, kind="stable")


def _team_mask(frame: pd.DataFrame, team: str) -> pd.Series:
    return frame["home_team"].eq(team) | frame["away_team"].eq(team)


def _side_goals(frame: pd.DataFrame, team: str) -> tuple[pd.Series, pd.Series]:
    """Goals scored/conceded by ``team`` from the team's point of view."""
    is_home = frame["home_team"].eq(team)
    home_goals = _numeric(frame, "home_goals").fillna(0.0)
    away_goals = _numeric(frame, "away_goals").fillna(0.0)
    return home_goals.where(is_home, away_goals), away_goals.where(is_home, home_goals)


def _rate(series: pd.Series) -> float:
    return float(series.mean()) if len(series) else 0.0


def _unknown(value: dict[str, Any], missing: tuple[str, ...] = ()) -> FeatureValue:
    return FeatureValue(value={"status": "unknown", **value}, sample_size=0, missing=missing)


def recent_form(
    history: pd.DataFrame,
    team: str,
    as_of: Any,
    *,
    venue: str | None = None,
    config: Config | None = None,
) -> FeatureValue:
    """Last ``form_matches`` results, time-weighted, overall or by venue."""
    cfg = config or CONFIG
    side = (venue or "all").lower()
    if side not in {"all", "home", "away"}:
        raise ValueError(f"venue must be all/home/away, got {venue!r}")

    prior = prior_matches(history, as_of)
    mask = _team_mask(prior, team)
    if side == "home":
        mask &= prior["home_team"].eq(team)
    elif side == "away":
        mask &= prior["away_team"].eq(team)
    selected = prior.loc[mask].tail(max(int(cfg.form_matches), 1))
    if selected.empty:
        return _unknown(
            {"team": team, "venue": side, "results": [], "points_per_game": 0.0,
             "weighted_points_per_game": 0.0, "goals_for": 0.0, "goals_against": 0.0}
        )

    gf, ga = _side_goals(selected, team)
    points = np.where(gf > ga, 3.0, np.where(gf == ga, 1.0, 0.0))
    age_days = (_to_utc(as_of) - selected["kickoff"]).dt.total_seconds().div(86400.0).clip(lower=0.0)
    half_life = max(float(cfg.decay_half_life_days), 1e-6)
    weights = np.power(0.5, age_days.to_numpy() / half_life)
    weight_sum = float(weights.sum()) or 1.0

    shots_for = shots_against = None
    missing = tuple(col for col in OPTIONAL_SHOT_COLUMNS if col not in selected.columns)
    if not missing:
        is_home = selected["home_team"].eq(team)
        shots_for = float(_numeric(selected, "home_shots_on_target").where(is_home, _numeric(selected, "away_shots_on_target")).mean())
        shots_against = float(_numeric(selected, "away_shots_on_target").where(is_home, _numeric(selected, "home_shots_on_target")).mean())

    results = [
        {
            "kickoff": kickoff.isoformat(),
            "opponent": (row["away_team"] if row["home_team"] == team else row["home_team"]),
            "venue": "home" if row["home_team"] == team else "away",
            "goals_for": float(for_goals),
            "goals_against": float(against_goals),
            "points": float(pts),
        }
        for kickoff, row, for_goals, against_goals, pts in zip(
            selected["kickoff"], selected.to_dict("records"), gf, ga, points
        )
    ]
    value = {
        "status": "ok",
        "team": team,
        "venue": side,
        "results": results,
        "points_per_game": float(np.mean(points)),
        "weighted_points_per_game": float(np.dot(weights, points) / weight_sum),
        "goals_for": float(gf.mean()),
        "goals_against": float(ga.mean()),
        "shots_on_target_for": shots_for,
        "shots_on_target_against": shots_against,
    }
    return FeatureValue(value=value, sample_size=int(len(selected)), missing=missing)


def head_to_head(
    history: pd.DataFrame,
    home: str,
    away: str,
    as_of: Any,
    config: Config | None = None,
) -> FeatureValue:
    """Last ``h2h_matches`` meetings, always from ``home``'s perspective."""
    cfg = config or CONFIG
    prior = prior_matches(history, as_of)
    meetings = (
        prior["home_team"].eq(home) & prior["away_team"].eq(away)
    ) | (
        prior["home_team"].eq(away) & prior["away_team"].eq(home)
    )
    selected = prior.loc[meetings].tail(max(int(cfg.h2h_matches), 1))
    if selected.empty:
        return _unknown(
            {"home": home, "away": away, "results": [], "home_wins": 0, "draws": 0,
             "away_wins": 0, "btts_rate": 0.0, "over_rates": {}}
        )

    gf, ga = _side_goals(selected, home)
    home_wins = int((gf > ga).sum())
    draws = int((gf == ga).sum())
    away_wins = int((gf < ga).sum())
    total = gf + ga
    over_rates = {
        f"over_{line:g}": _rate(total > line) for line in cfg.goals_lines
    }
    value = {
        "status": "ok",
        "home": home,
        "away": away,
        "results": [
            {
                "kickoff": kickoff.isoformat(),
                "venue": "home" if row["home_team"] == home else "away",
                "goals_for": float(for_goals),
                "goals_against": float(against_goals),
            }
            for kickoff, row, for_goals, against_goals in zip(
                selected["kickoff"], selected.to_dict("records"), gf, ga
            )
        ],
        "home_wins": home_wins,
        "draws": draws,
        "away_wins": away_wins,
        "btts_rate": _rate((gf > 0) & (ga > 0)),
        "over_rates": over_rates,
    }
    return FeatureValue(value=value, sample_size=int(len(selected)))


def goal_profile(history: pd.DataFrame, team: str, as_of: Any, config: Config | None = None) -> FeatureValue:
    """Goal pattern rates for ``team``; first-half data is optional."""
    cfg = config or CONFIG
    prior = prior_matches(history, as_of)
    selected = prior.loc[_team_mask(prior, team)]
    if selected.empty:
        return _unknown(
            {"team": team, "failed_to_score_rate": 0.0, "clean_sheet_rate": 0.0,
             "first_half_goal_share": None, "first_half_matches": 0,
             "over_rates": {}, "high_scoring_rate": 0.0}
        )

    gf, ga = _side_goals(selected, team)
    total = gf + ga
    missing = tuple(col for col in OPTIONAL_GOAL_COLUMNS if col not in selected.columns)
    first_half_share: float | None = None
    first_half_matches = 0
    if not missing:
        is_home = selected["home_team"].eq(team)
        fh_for = _numeric(selected, "home_first_half_goals").where(
            is_home, _numeric(selected, "away_first_half_goals")
        )
        fh_against = _numeric(selected, "away_first_half_goals").where(
            is_home, _numeric(selected, "home_first_half_goals")
        )
        first_half_total = fh_for + fh_against
        available = first_half_total.notna() & total.notna() & (total > 0)
        first_half_matches = int(available.sum())
        if first_half_matches:
            first_half_share = float(first_half_total[available].sum() / total[available].sum())

    value = {
        "status": "ok",
        "team": team,
        "failed_to_score_rate": _rate(gf == 0),
        "clean_sheet_rate": _rate(ga == 0),
        "first_half_goal_share": first_half_share,
        "first_half_matches": first_half_matches,
        "over_rates": {f"over_{line:g}": _rate(total > line) for line in cfg.profile_goal_lines},
        "high_scoring_rate": _rate(total >= int(cfg.high_scoring_goals)),
    }
    return FeatureValue(value=value, sample_size=int(len(selected)), missing=missing)


def referee_history(
    history: pd.DataFrame,
    referee: Any,
    as_of: Any,
    config: Config | None = None,
) -> FeatureValue:
    """Referee tempo/cards context. Never used to drive goal-market probabilities."""
    cfg = config or CONFIG
    key = str(referee).strip().casefold() if referee is not None and str(referee).strip() else ""
    if not key:
        return _unknown(
            {"referee": None, "fouls_per_match": None, "yellows_per_match": None,
             "reds_per_match": None, "bias": {"status": "unknown"}, "drives_goal_markets": False}
        )

    prior = prior_matches(history, as_of)
    if prior.empty or "referee" not in prior.columns:
        missing = () if "referee" in prior.columns else ("referee",)
        return _unknown(
            {"referee": referee, "fouls_per_match": None, "yellows_per_match": None,
             "reds_per_match": None, "bias": {"status": "unknown"},
             "drives_goal_markets": False},
            missing=missing,
        )

    names = prior["referee"].astype("string").fillna("").str.strip().str.casefold()
    selected = prior.loc[names.eq(key)]
    if selected.empty:
        return _unknown(
            {"referee": referee, "fouls_per_match": None, "yellows_per_match": None,
             "reds_per_match": None, "bias": {"status": "unknown"},
             "drives_goal_markets": False}
        )

    missing = tuple(col for col in OPTIONAL_REFEREE_COLUMNS if col not in selected.columns)
    fouls = _numeric(selected, "home_fouls") + _numeric(selected, "away_fouls")
    home_fouls = _numeric(selected, "home_fouls")
    yellows = _numeric(selected, "home_yellows") + _numeric(selected, "away_yellows")
    home_yellows = _numeric(selected, "home_yellows")
    reds = _numeric(selected, "home_reds") + _numeric(selected, "away_reds")

    bias: dict[str, Any] = {"status": "unknown", "reason": "sample_below_config_minimum"}
    if len(selected) >= int(cfg.referee_bias_min_n) and not missing:
        total_fouls = float(fouls.sum())
        total_yellows = float(yellows.sum())
        bias = {
            "status": "ok",
            "home_foul_share": float(home_fouls.sum() / total_fouls) if total_fouls else None,
            "home_yellow_share": float(home_yellows.sum() / total_yellows) if total_yellows else None,
        }

    value = {
        "status": "ok",
        "referee": referee,
        "fouls_per_match": float(fouls.mean()),
        "home_fouls_per_match": float(home_fouls.mean()),
        "away_fouls_per_match": float(_numeric(selected, "away_fouls").mean()),
        "yellows_per_match": float(yellows.mean()),
        "reds_per_match": float(reds.mean()),
        "bias": bias,
        "drives_goal_markets": False,
    }
    return FeatureValue(value=value, sample_size=int(len(selected)), missing=missing)


def standings(history: pd.DataFrame, league: Any, season: Any, as_of: Any) -> list[StandingsRow]:
    """Rebuild a league table from finished matches strictly before ``as_of``."""
    prior = prior_matches(history, as_of)
    if prior.empty or not {"league_code", "season"}.issubset(prior.columns):
        return []
    wanted_league = str(league)
    wanted_season = season_label(str(season))
    selected = prior.loc[
        prior["league_code"].astype("string").eq(wanted_league)
        & prior["season"].astype("string").eq(wanted_season)
    ]
    if selected.empty:
        return []

    totals: dict[str, dict[str, int]] = {}
    for row in selected.to_dict("records"):
        home_goals, away_goals = int(row["home_goals"]), int(row["away_goals"])
        for team, gf, ga in (
            (row["home_team"], home_goals, away_goals),
            (row["away_team"], away_goals, home_goals),
        ):
            entry = totals.setdefault(
                team, {"played": 0, "wins": 0, "draws": 0, "losses": 0, "gf": 0, "ga": 0, "points": 0}
            )
            entry["played"] += 1
            entry["gf"] += gf
            entry["ga"] += ga
            if gf > ga:
                entry["wins"] += 1
                entry["points"] += 3
            elif gf == ga:
                entry["draws"] += 1
                entry["points"] += 1
            else:
                entry["losses"] += 1

    rows = [
        StandingsRow(
            team=team,
            gd=entry["gf"] - entry["ga"],
            **entry,
        )
        for team, entry in totals.items()
    ]
    rows.sort(key=lambda r: (-r.points, -r.gd, -r.gf, r.team))
    return [replace(row, position=position) for position, row in enumerate(rows, start=1)]


def importance(
    row: Mapping[str, Any],
    table: Sequence[StandingsRow],
    as_of: Any | None = None,
    *,
    history: pd.DataFrame | None = None,
    config: Config | None = None,
) -> FeatureValue:
    """Rule-based late-season flags; unknown early or without a rebuilt table."""
    cfg = config or CONFIG
    by_team = {entry.team: entry for entry in table}
    teams = (row.get("home_team"), row.get("away_team"))
    entries = [by_team.get(team) for team in teams]
    sample_size = sum(entry.played for entry in entries if entry is not None)
    if not table or any(entry is None for entry in entries):
        return _unknown(
            {"home": teams[0], "away": teams[1], "flags": [], "per_team": {},
             "congestion": {"status": "unknown", "matches": {}}},
            missing=("standings",),
        )

    threshold = int(cfg.importance_points)
    if min(entry.played for entry in entries) < int(cfg.late_season_matchday):
        return FeatureValue(
            value={
                "status": "unknown", "reason": "early_season", "home": teams[0],
                "away": teams[1], "flags": [], "per_team": {},
                "congestion": {"status": "unknown", "matches": {}},
            },
            sample_size=sample_size,
        )

    sorted_table = sorted(table, key=lambda r: (-r.points, -r.gd, -r.gf, r.team))
    leader_points = sorted_table[0].points
    europe_idx = min(max(int(cfg.european_spots), 1), len(sorted_table)) - 1
    drop_idx = max(len(sorted_table) - max(int(cfg.relegation_spots), 1), 0)
    europe_cut = sorted_table[europe_idx].points
    drop_cut = sorted_table[drop_idx].points

    per_team: dict[str, dict[str, Any]] = {}
    flags: set[str] = set()
    for team, entry in zip(teams, entries):
        assert entry is not None
        title_gap = leader_points - entry.points
        europe_gap = europe_cut - entry.points
        drop_gap = drop_cut - entry.points
        team_flags: list[str] = []
        if abs(title_gap) <= threshold:
            team_flags.append("title_race")
        if abs(europe_gap) <= threshold:
            team_flags.append("european_race")
        if abs(drop_gap) <= threshold:
            team_flags.append("relegation_battle")
        flags.update(team_flags)
        per_team[str(team)] = {
            "points": entry.points, "played": entry.played,
            "title_gap": title_gap, "europe_gap": europe_gap, "drop_gap": drop_gap,
            "flags": team_flags,
        }

    if not flags:
        flags.add("dead_rubber")

    cutoff = _to_utc(as_of) if as_of is not None else None
    congestion_matches: dict[str, int] = {str(team): 0 for team in teams}
    if cutoff is None or history is None:
        congestion: dict[str, Any] = {"status": "unknown", "matches": congestion_matches}
    else:
        prior = prior_matches(history, cutoff)
        window_start = cutoff - pd.Timedelta(days=int(cfg.congestion_days))
        recent = prior.loc[prior["kickoff"] >= window_start]
        for team in teams:
            congestion_matches[str(team)] = int(recent.loc[_team_mask(recent, team)].shape[0])
        if any(count > 0 for count in congestion_matches.values()):
            flags.add("fixture_congestion")
        congestion = {"status": "ok", "matches": congestion_matches}

    return FeatureValue(
        value={
            "status": "ok", "home": teams[0], "away": teams[1], "flags": sorted(flags),
            "per_team": per_team, "congestion": congestion, "late_season": True,
            "thresholds": {
                "points": threshold, "european_spots": int(cfg.european_spots),
                "relegation_spots": int(cfg.relegation_spots), "congestion_days": int(cfg.congestion_days),
            },
        },
        sample_size=sample_size,
        missing=() if history is not None else ("fixture_congestion",),
    )


def _history_normalizer(history: pd.DataFrame) -> TeamNormalizer:
    normalizer = TeamNormalizer()
    if history is not None and isinstance(history, pd.DataFrame) and not history.empty:
        for column in ("home_team", "away_team"):
            if column in history.columns:
                for name in history[column].dropna().astype(str).unique():
                    normalizer.add_alias(name, name)
    return normalizer


def build_features(
    history: pd.DataFrame,
    match: Mapping[str, Any],
    as_of: Any | None = None,
    *,
    config: Config | None = None,
    model: GoalModel | None = None,
) -> dict[str, FeatureValue]:
    """Compute all Phase 1 features for one fixture.

    ``as_of`` defaults to the fixture kickoff; callers doing manual research
    earlier in the day can pass an earlier timestamp explicitly.
    """
    cfg = config or CONFIG
    kickoff = match.get("kickoff")
    if as_of is None and kickoff is None:
        raise ValueError("build_features needs as_of or match['kickoff']")
    cutoff = _to_utc(as_of if as_of is not None else kickoff)

    normalizer = _history_normalizer(history)
    home = normalizer.normalize(match["home_team"])
    away = normalizer.normalize(match["away_team"])
    normalized = {**match, "home_team": home, "away_team": away}
    league = match.get("league_code", match.get("league"))
    table = standings(history, league, match.get("season"), cutoff)

    features = {
        "recent_form_home": recent_form(history, home, cutoff, venue="all", config=cfg),
        "recent_form_away": recent_form(history, away, cutoff, venue="all", config=cfg),
        "recent_form_home_venue": recent_form(history, home, cutoff, venue="home", config=cfg),
        "recent_form_away_venue": recent_form(history, away, cutoff, venue="away", config=cfg),
        "head_to_head": head_to_head(history, home, away, cutoff, config=cfg),
        "goal_profile_home": goal_profile(history, home, cutoff, config=cfg),
        "goal_profile_away": goal_profile(history, away, cutoff, config=cfg),
        "referee": referee_history(history, match.get("referee"), cutoff, config=cfg),
        "standings": FeatureValue(
            value=[asdict(row) for row in table],
            sample_size=sum(row.played for row in table) // 2,
            source="history_csv",
        ),
        "importance": importance(normalized, table, cutoff, history=history, config=cfg),
    }
    if model is not None:
        features["home_advantage"] = FeatureValue(
            value=float(model.home_advantage),
            sample_size=int(model.n_training),
            source="goal_model",
        )
    return features
