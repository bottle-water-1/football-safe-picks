"""Walk-forward backtest for Safe Picks, with strict market approval.

This is the honesty gate. Every forecast is made from a model and feature
snapshot frozen at the start of its period (``kickoff < as_of`` only). The final
seasons are held out. Calibration is fitted on validation forecasts alone, then
applied to both validation and held-out rows. A market is only approved for
picks when its high-probability bucket is accurate on the held-out seasons.

The module writes a full JSON report locally and, when Supabase is reachable,
persists calibration tables and market approval rows to the V2 schema.
"""

from __future__ import annotations

import json
import math
from collections import defaultdict
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping, Sequence

import pandas as pd

from engine.analysis.calibration import CalibrationTable, fit_all_calibrations
from engine.analysis.features import (
    FeatureValue,
    StandingsRow,
    goal_profile,
    head_to_head,
    importance,
    prior_matches,
    recent_form,
    referee_history,
    standings,
)
from engine.analysis.safe_markets import (
    fair_odds,
    market_probabilities,
    safety_score,
)
from engine.config import CONFIG, PROCESSED_DIR, Config
from engine.data.clean import TeamNormalizer
from engine.db import db, is_available
from engine.evaluate import brier_score, log_loss
from engine.logging_config import get_logger
from engine.models.goal_model import GoalModel

log = get_logger(__name__)

SELECTION_MAP = {"home": "1", "draw": "X", "away": "2"}
FLOAT_TOLERANCE = 1e-9  # comparison tolerance only; not a business threshold
DOUBLE_CHANCE = {"1X": ("1", "X"), "12": ("1", "2"), "X2": ("X", "2")}
DNB = {"1_DNB": ("1", "2"), "2_DNB": ("2", "1")}


@dataclass(frozen=True)
class SafeForecast:
    """One out-of-sample safe-market forecast with its realised outcome."""

    match_key: str
    kickoff: str
    date: str
    league: str
    season: str
    home_team: str
    away_team: str
    split: str
    market: str
    selection: str
    line: float
    probability: float
    won: bool
    raw_prob: float
    model_prob: float
    empirical_prob: float | None
    market_prob: float | None
    sample_size: int
    disputed: bool
    method: str
    best_odds: float | None
    research_penalty: float
    volatility_penalty: float
    calibrated_prob: float | None = None
    safety: float | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class PeriodCache:
    """Everything a period is allowed to know, frozen at ``as_of``."""

    as_of: pd.Timestamp
    prior: pd.DataFrame
    normalizer: TeamNormalizer
    model: GoalModel
    form: dict[tuple[str, str], FeatureValue]
    profiles: dict[str, FeatureValue]
    h2h: dict[tuple[str, str], FeatureValue]
    referees: dict[str, FeatureValue]
    tables: dict[tuple[str, str], list[StandingsRow]]
    base_rates: dict[tuple[str, str], dict[str, float]]
    league_rates: dict[str, dict[str, float]]

    def features(self, row: Any) -> dict[str, FeatureValue]:
        home = self.normalizer.normalize(row.home_team)
        away = self.normalizer.normalize(row.away_team)
        league = str(getattr(row, "league_code", "") or "")
        season = str(getattr(row, "season", "") or "")
        table = self.tables.get((league, season), [])
        normalized = {"home_team": home, "away_team": away}
        features: dict[str, FeatureValue] = {
            "recent_form_home": self.form[(home, "all")],
            "recent_form_away": self.form[(away, "all")],
            "recent_form_home_venue": self.form[(home, "home")],
            "recent_form_away_venue": self.form[(away, "away")],
            "head_to_head": self.h2h.get((home, away), FeatureValue({}, 0)),
            "goal_profile_home": self.profiles.get(home, FeatureValue({}, 0)),
            "goal_profile_away": self.profiles.get(away, FeatureValue({}, 0)),
            "referee": self.referees.get(
                str(getattr(row, "referee", "") or ""), FeatureValue({}, 0)
            ),
            "standings": FeatureValue(
                value=[asdict(entry) for entry in table],
                sample_size=sum(entry.played for entry in table) // 2,
                source="history_csv",
            ),
            "importance": importance(
                normalized, table, self.as_of, history=self.prior,
                config=self.model.config,
            ),
            "home_advantage": FeatureValue(
                value=float(self.model.home_advantage),
                sample_size=int(self.model.n_training),
                source="goal_model",
            ),
        }
        return features

    def odds_base_rates(self, row: Any) -> dict[str, float]:
        league = str(getattr(row, "league_code", "") or "")
        season = str(getattr(row, "season", "") or "")
        return self.base_rates.get((league, season), self.league_rates.get(league, {}))


@dataclass(frozen=True)
class OddsSnapshot:
    """Pre-match prices: one fair quote plus the best available price."""

    fair: dict[str, float]
    best: dict[str, float]


@dataclass(frozen=True)
class SimulatedPick:
    date: str
    match_key: str
    league: str
    home_team: str
    away_team: str
    market: str
    selection: str
    calibrated_prob: float
    safety_score: float
    fair_odds: float
    odds: float | None
    won: bool
    split: str
    rank: int


def _to_utc(value: Any) -> pd.Timestamp:
    ts = pd.Timestamp(value)
    return ts.tz_localize("UTC") if ts.tzinfo is None else ts.tz_convert("UTC")


def _period_start(series: pd.Series, frequency: str) -> pd.Series:
    """Period starts using the same no-lookahead convention as V1 backtests."""
    upper = frequency.upper().strip()
    alias = "Y" if upper.startswith("Y") or upper.startswith("A") else (
        "M" if upper.startswith("M") else "D"
    )
    naive = series.dt.tz_convert("UTC").dt.tz_localize(None)
    return naive.dt.to_period(alias).dt.start_time.dt.tz_localize("UTC")


def _season_year(series: pd.Series) -> pd.Series:
    years = series.astype(str).str.extract(r"^(\d{4})", expand=False)
    return pd.to_numeric(years, errors="coerce")


def selection_outcome(selection: str, row: Any) -> bool | None:
    """Resolve one safe selection; ``None`` means void/unknown, never a loss."""
    try:
        home, away = int(row.home_goals), int(row.away_goals)
    except (TypeError, ValueError):
        return None
    if pd.isna(home) or pd.isna(away):  # pragma: no cover - guarded by int()
        return None

    if selection in {"1", "X", "2"}:
        actual = "1" if home > away else ("2" if away > home else "X")
        return selection == actual
    if selection in DOUBLE_CHANCE:
        actual = "1" if home > away else ("2" if away > home else "X")
        return actual in DOUBLE_CHANCE[selection]
    if selection in DNB:
        if home == away:
            return None  # draw-no-bet stakes are returned
        first, _ = DNB[selection]
        return (home > away) if first == "1" else (away > home)
    if selection.startswith("btts_"):
        both = home > 0 and away > 0
        return both if selection == "btts_yes" else (not both if selection == "btts_no" else None)

    parts = selection.rsplit("_", 1)
    if len(parts) != 2:
        return None
    try:
        line = float(parts[1])
    except ValueError:
        return None
    prefix = parts[0]
    if prefix in {"home_over", "home_under", "away_over", "away_under"}:
        side, direction = prefix.split("_", 1)
        total = home if side == "home" else away
        is_over, is_under = direction == "over", direction == "under"
    elif prefix in {"over", "under"}:
        total = home + away
        is_over, is_under = prefix == "over", prefix == "under"
    else:
        return None
    if is_over:
        return total > line
    if is_under:
        return total < line
    return None


def _odds_snapshot(odds: pd.DataFrame) -> dict[str, OddsSnapshot]:
    if odds is None or odds.empty:
        return {}
    required = {"match_key", "market", "selection", "odds", "is_closing"}
    if not required.issubset(odds.columns):
        return {}
    frame = odds.loc[~odds["is_closing"].astype(bool)].copy()
    frame["odds"] = pd.to_numeric(frame["odds"], errors="coerce")
    frame = frame.loc[frame["odds"] > 1.0]
    renamed: list[dict[str, Any]] = []
    for row in frame.itertuples(index=False):
        market, selection = str(row.market), str(row.selection)
        if market == "1x2" and selection in SELECTION_MAP:
            key = SELECTION_MAP[selection]
        elif market == "ou_goals" and selection.startswith(("over_", "under_")):
            key = selection
        else:
            continue
        renamed.append(
            {"match_key": str(row.match_key), "bookmaker": str(row.bookmaker),
             "selection": key, "odds": float(row.odds)}
        )
    if not renamed:
        return {}
    flat = pd.DataFrame(renamed)
    result: dict[str, OddsSnapshot] = {}
    for match_key, group in flat.groupby("match_key"):
        best = group.groupby("selection")["odds"].max().to_dict()
        fair_group = group.loc[group["bookmaker"].eq("Avg")]
        if fair_group.empty:
            fair_group = group.loc[group["bookmaker"].eq("Max")]
        if fair_group.empty:
            fair_group = group
        fair = fair_group.groupby("selection")["odds"].mean().to_dict()
        result[str(match_key)] = OddsSnapshot(fair=fair, best=best)
    return result


def build_period_cache(
    history: pd.DataFrame, as_of: Any, config: Config | None = None
) -> PeriodCache | None:
    """Freeze model, features and base rates from matches strictly before as_of."""
    cfg = config or CONFIG
    cutoff = _to_utc(as_of)
    prior = prior_matches(history, cutoff)
    if prior.empty:
        return None

    model = GoalModel(cfg)
    try:
        model.fit(prior, cutoff)
    except (ValueError, RuntimeError) as exc:
        log.debug("Safe backtest period %s skipped: %s", cutoff.date(), exc)
        return None

    normalizer = TeamNormalizer(warn=False)
    for column in ("home_team", "away_team"):
        for name in prior[column].dropna().astype(str).unique():
            normalizer.add_alias(name, name)
    teams = sorted(set(prior["home_team"].dropna().astype(str)) | set(prior["away_team"].dropna().astype(str)))

    form: dict[tuple[str, str], FeatureValue] = {}
    profiles: dict[str, FeatureValue] = {}
    for team in teams:
        for venue in ("all", "home", "away"):
            form[(team, venue)] = recent_form(prior, team, cutoff, venue=venue, config=cfg)
        profiles[team] = goal_profile(prior, team, cutoff, config=cfg)

    pairs = {
        (str(row.home_team), str(row.away_team))
        for row in prior[["home_team", "away_team"]].itertuples(index=False)
    }
    h2h = {pair: head_to_head(prior, pair[0], pair[1], cutoff, config=cfg) for pair in pairs}

    referees: dict[str, FeatureValue] = {}
    if "referee" in prior.columns:
        names = sorted(prior["referee"].dropna().astype(str).str.strip().unique())
        referees = {name: referee_history(prior, name, cutoff, config=cfg) for name in names}

    tables: dict[tuple[str, str], list[StandingsRow]] = {}
    base_rates: dict[tuple[str, str], dict[str, float]] = {}
    league_rates: dict[str, dict[str, float]] = {}
    if {"league_code", "season"}.issubset(prior.columns):
        combinations = {
            (str(row.league_code), str(row.season))
            for row in prior[["league_code", "season"]].itertuples(index=False)
        }
        from engine.analysis.safe_markets import league_base_rates

        for league, season in combinations:
            tables[(league, season)] = standings(prior, league, season, cutoff)
            base_rates[(league, season)] = league_base_rates(
                prior, league, cutoff, season=season, config=cfg
            )
        for league in sorted({league for league, _ in combinations}):
            league_rates[league] = league_base_rates(prior, league, cutoff, config=cfg)

    return PeriodCache(
        as_of=cutoff, prior=prior, normalizer=normalizer, model=model, form=form,
        profiles=profiles, h2h=h2h, referees=referees, tables=tables,
        base_rates=base_rates, league_rates=league_rates,
    )


def _volatility_penalty(cache: PeriodCache, row: Any, selection: str, cfg: Config) -> float:
    if not selection.startswith("under_") and "_under_" not in selection:
        return 0.0
    rates = [
        cache.profiles.get(team)
        for team in (cache.normalizer.normalize(row.home_team), cache.normalizer.normalize(row.away_team))
    ]
    for feature in rates:
        if feature is None or not isinstance(feature.value, dict):
            continue
        try:
            high = float(feature.value.get("high_scoring_rate") or 0.0)
        except (TypeError, ValueError):
            continue
        if high >= cfg.volatility_high_scoring_rate:
            return max(0.0, cfg.safety_volatility_penalty)
    return 0.0


def predict_period(
    cache: PeriodCache,
    fixtures: pd.DataFrame,
    odds_by_match: Mapping[str, OddsSnapshot],
    split: str,
    config: Config | None = None,
) -> list[SafeForecast]:
    """Predict every finished fixture in a period from the frozen cache."""
    cfg = config or CONFIG
    forecasts: list[SafeForecast] = []
    for row in fixtures.itertuples(index=False):
        home = cache.normalizer.normalize(row.home_team)
        away = cache.normalizer.normalize(row.away_team)
        if not cache.model.can_predict(home, away):
            continue
        try:
            grid = cache.model.predict(home, away)
        except RuntimeError as exc:
            log.debug("Skipping %s: %s", row.match_key, exc)
            continue
        features = cache.features(row)
        snapshot = odds_by_match.get(str(row.match_key))
        probabilities = market_probabilities(
            grid,
            features,
            odds=snapshot.fair if snapshot else None,
            base_rates=cache.odds_base_rates(row),
            config=cfg,
        )
        kickoff = _to_utc(row.kickoff)
        for probability in probabilities:
            won = selection_outcome(probability.selection, row)
            if won is None:
                continue
            best = snapshot.best.get(probability.selection) if snapshot else None
            volatility = _volatility_penalty(cache, row, probability.selection, cfg)
            research = float(cfg.safety_research_penalty)
            score = safety_score(
                probability.probability,
                sample_size=probability.sample_size,
                disputed=probability.disputed,
                config=cfg,
                research_penalty=research,
                volatility_penalty=volatility,
            )
            forecasts.append(
                SafeForecast(
                    match_key=str(row.match_key), kickoff=kickoff.isoformat(),
                    date=kickoff.date().isoformat(),
                    league=str(getattr(row, "league_code", "") or ""),
                    season=str(getattr(row, "season", "") or ""),
                    home_team=home, away_team=away, split=split,
                    market=probability.market, selection=probability.selection,
                    line=float(probability.line), probability=float(probability.probability),
                    won=bool(won), raw_prob=float(probability.raw_prob),
                    model_prob=float(probability.model_prob),
                    empirical_prob=probability.empirical_prob,
                    market_prob=probability.market_prob,
                    sample_size=int(probability.sample_size),
                    disputed=bool(probability.disputed), method=probability.method,
                    best_odds=best, research_penalty=research,
                    volatility_penalty=volatility, safety=score,
                )
            )
    return forecasts


def _prepare_frames(
    history: pd.DataFrame, config: Config
) -> tuple[pd.DataFrame, pd.DataFrame, list[tuple[Any, pd.DataFrame]], pd.DataFrame]:
    frame = history.copy()
    frame["kickoff"] = pd.to_datetime(frame["kickoff"], utc=True, errors="coerce")
    frame = frame.dropna(subset=["kickoff", "home_team", "away_team"]).copy()
    finished = frame.loc[frame["home_goals"].notna() & frame["away_goals"].notna()].copy()
    holdout_years = {
        int(value[:4]) for value in config.holdout_seasons if str(value)[:4].isdigit()
    }
    is_holdout = _season_year(frame["season"]).isin(holdout_years)
    validation = frame.loc[~is_holdout].copy()
    holdout = finished.loc[is_holdout.reindex(finished.index, fill_value=False)].copy()

    periods: list[tuple[Any, pd.DataFrame]] = []
    if not validation.empty:
        validation["period"] = _period_start(validation["kickoff"], config.safe_backtest_frequency)
        for period, group in validation.groupby("period", sort=True):
            fixtures = group.loc[group["home_goals"].notna() & group["away_goals"].notna()].copy()
            if not fixtures.empty:
                periods.append((period, fixtures))
    return frame, validation, periods, holdout


def apply_calibration(
    forecasts: Sequence[SafeForecast], tables: Mapping[str, CalibrationTable], config: Config | None = None
) -> list[SafeForecast]:
    """Attach calibrated probabilities and recompute safety scores."""
    cfg = config or CONFIG
    updated: list[SafeForecast] = []
    for forecast in forecasts:
        table = tables.get(forecast.market)
        if table is None:
            updated.append(forecast)
            continue
        calibrated = table.apply(forecast.probability)
        score = safety_score(
            calibrated,
            sample_size=forecast.sample_size,
            disputed=forecast.disputed,
            config=cfg,
            research_penalty=forecast.research_penalty,
            volatility_penalty=forecast.volatility_penalty,
        )
        updated.append(replace(forecast, calibrated_prob=calibrated, safety=score))
    return updated


def bucket_label(probability: float, edges: Sequence[float]) -> str:
    value = float(probability)
    if not edges or value < edges[0]:
        return f"below_{edges[0]:.2f}" if edges else "all"
    for low, high in zip(edges[:-1], edges[1:]):
        last = high == edges[-1]
        if (low <= value < high) or (last and value <= high):
            return f"{low:.2f}-{high:.2f}"
    return f"above_{edges[-1]:.2f}"


def bucket_stats(
    forecasts: Iterable[SafeForecast], config: Config | None = None
) -> dict[str, dict[str, dict[str, dict[str, Any]]]]:
    """Calibrated probability buckets by market and split."""
    cfg = config or CONFIG
    result: dict[str, dict[str, dict[str, dict[str, Any]]]] = defaultdict(
        lambda: defaultdict(dict)
    )
    grouped: dict[tuple[str, str, str], list[SafeForecast]] = defaultdict(list)
    for forecast in forecasts:
        if forecast.calibrated_prob is None:
            continue
        label = bucket_label(forecast.calibrated_prob, cfg.calibration_bucket_edges)
        grouped[(forecast.market, forecast.split, label)].append(forecast)
    for (market, split, label), rows in grouped.items():
        predicted = sum(row.calibrated_prob or 0.0 for row in rows) / len(rows)
        actual = sum(float(row.won) for row in rows) / len(rows)
        result[market][split][label] = {
            "bucket": label, "count": len(rows), "predicted": predicted,
            "actual": actual, "gap": actual - predicted,
        }
    return {market: {split: dict(buckets) for split, buckets in splits.items()}
            for market, splits in result.items()}


def wilson_interval(successes: int, n: int, z: float = 1.96) -> tuple[float, float] | None:
    """95% Wilson score interval for a binomial hit rate."""
    if n <= 0:
        return None
    p = successes / n
    denominator = 1.0 + z * z / n
    centre = (p + z * z / (2 * n)) / denominator
    half = (z / denominator) * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return max(0.0, centre - half), min(1.0, centre + half)


def high_probability_stats(
    forecasts: Iterable[SafeForecast], config: Config | None = None
) -> dict[str, Any]:
    cfg = config or CONFIG
    rows = [
        row for row in forecasts
        if row.calibrated_prob is not None and row.calibrated_prob >= cfg.min_safe_prob
    ]
    if not rows:
        return {"count": 0, "predicted": None, "actual": None, "gap": None}
    predicted = sum(row.calibrated_prob or 0.0 for row in rows) / len(rows)
    actual = sum(float(row.won) for row in rows) / len(rows)
    interval = wilson_interval(int(sum(float(row.won) for row in rows)), len(rows))
    return {
        "count": len(rows), "predicted": predicted, "actual": actual,
        "gap": actual - predicted,
        "interval_95": list(interval) if interval else None,
    }


def forecast_metrics(forecasts: Sequence[SafeForecast]) -> dict[str, Any]:
    rows = [row for row in forecasts if row.won is not None]
    calibrated = [row.calibrated_prob for row in rows if row.calibrated_prob is not None]
    outcomes = [float(row.won) for row in rows if row.calibrated_prob is not None]
    anchored = [row for row in rows if row.market_prob is not None]
    return {
        "n_forecasts": len(rows),
        "brier": brier_score(calibrated, outcomes) if calibrated else None,
        "log_loss": log_loss(calibrated, outcomes) if calibrated else None,
        "hit_rate": sum(outcomes) / len(outcomes) if outcomes else None,
        "n_odds_rows": len(anchored),
        "market_brier": brier_score(
            [row.market_prob or 0.0 for row in anchored], [float(row.won) for row in anchored]
        ) if anchored else None,
        "market_log_loss": log_loss(
            [row.market_prob or 0.0 for row in anchored], [float(row.won) for row in anchored]
        ) if anchored else None,
    }


def market_approval(
    validation: Mapping[str, Any],
    holdout: Mapping[str, Any],
    config: Config | None = None,
    *,
    has_calibration: bool = True,
) -> dict[str, Any]:
    """Apply the >= 0.80 bucket gate on held-out seasons only.

    Validation forecasts fit the calibration; using them again for approval
    would reward the same data twice.
    """
    cfg = config or CONFIG
    reasons: list[str] = []
    if not has_calibration:
        reasons.append("no calibration table")
    count = int(holdout.get("count") or 0)
    gap = holdout.get("gap")
    predicted, actual = holdout.get("predicted"), holdout.get("actual")
    if count < int(cfg.approval_min_n):
        reasons.append(f"holdout n={count} below {cfg.approval_min_n}")
    if predicted is None or actual is None or gap is None:
        reasons.append("holdout has no high-probability forecasts")
    else:
        if abs(float(gap)) > float(cfg.approval_max_gap) + FLOAT_TOLERANCE:
            reasons.append(
                f"holdout gap={float(gap):.3f} exceeds {cfg.approval_max_gap:.3f}"
            )
        if float(actual) < float(predicted) - float(cfg.approval_max_gap) - FLOAT_TOLERANCE:
            reasons.append(
                f"holdout actual is below predicted by more than "
                f"{float(cfg.approval_max_gap):.3f}"
            )
    approved = not reasons
    return {
        "approved_for_picks": approved,
        "status": "approved" if approved else "not_approved",
        "reason": "high-probability bucket accurate on holdout" if approved else "; ".join(reasons),
        "rule": {
            "min_n": int(cfg.approval_min_n),
            "max_abs_gap": float(cfg.approval_max_gap),
            "threshold": float(cfg.min_safe_prob),
            "sample": "holdout_only",
        },
        "validation": dict(validation),
        "holdout": dict(holdout),
    }


def _pick_from_forecast(forecast: SafeForecast, rank: int) -> SimulatedPick:
    return SimulatedPick(
        date=forecast.date, match_key=forecast.match_key, league=forecast.league,
        home_team=forecast.home_team, away_team=forecast.away_team,
        market=forecast.market, selection=forecast.selection,
        calibrated_prob=forecast.calibrated_prob or 0.0,
        safety_score=forecast.safety or 0.0,
        fair_odds=fair_odds(forecast.calibrated_prob or 1.0),
        odds=forecast.best_odds, won=forecast.won, split=forecast.split, rank=rank,
    )


def _diverse_top(candidates: Sequence[SafeForecast], config: Config) -> list[SafeForecast]:
    limit = min(max(2, int(config.picks_per_day)), 3)
    tolerance = max(0.0, float(getattr(config, "diversity_score_tolerance", 0.01)))
    remaining = sorted(
        candidates,
        key=lambda row: (-(row.safety or 0.0), -(row.calibrated_prob or 0.0), row.match_key, row.selection),
    )
    chosen: list[SafeForecast] = []
    while remaining and len(chosen) < limit:
        best = remaining[0]
        nearby = [row for row in remaining if abs((row.safety or 0.0) - (best.safety or 0.0)) <= tolerance]
        used = {row.league for row in chosen}
        different = [row for row in nearby if row.league not in used]
        pick = different[0] if different else best
        chosen.append(pick)
        remaining.remove(pick)
    return chosen


def simulate_daily_top(
    forecasts: Iterable[SafeForecast],
    approvals: Mapping[str, Mapping[str, Any]] | None = None,
    config: Config | None = None,
    *,
    require_approval: bool = True,
) -> dict[str, Any]:
    """Replay day by day, taking at most one pick per match and 2-3 per day."""
    cfg = config or CONFIG
    approved = {
        market for market, values in (approvals or {}).items()
        if values.get("approved_for_picks")
    }
    rows = list(forecasts)
    days = sorted({row.date for row in rows})
    picks_by_day: dict[str, list[SimulatedPick]] = {}
    for day in days:
        by_match: dict[str, list[SafeForecast]] = defaultdict(list)
        for row in rows:
            if row.date != day or row.calibrated_prob is None or row.safety is None:
                continue
            if row.calibrated_prob < cfg.min_safe_prob:
                continue
            if fair_odds(row.calibrated_prob) < cfg.min_fair_odds:
                continue
            if row.sample_size < cfg.min_pick_sample_size:
                continue
            if require_approval and row.market not in approved:
                continue
            by_match[row.match_key].append(row)
        candidates = [
            max(group, key=lambda row: (row.safety or 0.0, row.calibrated_prob or 0.0))
            for group in by_match.values()
        ]
        chosen = _diverse_top(candidates, cfg)
        if chosen:
            picks_by_day[day] = [_pick_from_forecast(row, index) for index, row in enumerate(chosen, start=1)]

    all_picks = [pick for day in sorted(picks_by_day) for pick in picks_by_day[day]]

    def stats(picks: Sequence[SimulatedPick]) -> dict[str, Any]:
        wins = sum(pick.won for pick in picks)
        priced = [pick for pick in picks if pick.odds is not None and pick.odds > 1.0]
        profit = sum(pick.odds - 1.0 if pick.won else -1.0 for pick in priced)
        return {
            "picks": len(picks),
            "wins": wins,
            "hit_rate": wins / len(picks) if picks else None,
            "roi": profit / len(priced) if priced else None,
            "n_priced_picks": len(priced),
        }

    day_results = [
        {
            "date": day,
            "picks": [pick.__dict__ for pick in day_picks],
            "all_won": all(pick.won for pick in day_picks),
        }
        for day, day_picks in sorted(picks_by_day.items())
    ]
    all_hit_days = sum(1 for result in day_results if result["all_won"])
    pick_streak = current_pick = 0
    day_streak = current_day = 0
    for pick in all_picks:
        current_pick = current_pick + 1 if not pick.won else 0
        pick_streak = max(pick_streak, current_pick)
    for result in day_results:
        current_day = current_day + 1 if not result["all_won"] else 0
        day_streak = max(day_streak, current_day)

    return {
        "note": "Hypothetical stats-only replay. No research, no placed bets, no guarantees.",
        "market_approval_applied": require_approval,
        "days_replayed": len(days),
        "days_with_picks": len(picks_by_day),
        "no_pick_days": len(days) - len(picks_by_day),
        "share_of_days_all_picks_hit": all_hit_days / len(picks_by_day) if picks_by_day else None,
        "longest_losing_streak_picks": pick_streak,
        "longest_losing_streak_days": day_streak,
        "overall": stats(all_picks),
        "validation": stats([pick for pick in all_picks if pick.split == "validation"]),
        "holdout": stats([pick for pick in all_picks if pick.split == "holdout"]),
        "by_market": {
            market: stats([pick for pick in all_picks if pick.market == market])
            for market in sorted({pick.market for pick in all_picks})
        },
        "days": day_results,
    }


def run_safe_backtest(
    history: pd.DataFrame,
    odds: pd.DataFrame,
    config: Config | None = None,
) -> dict[str, Any]:
    """Run the full walk-forward validation + held-out season test."""
    cfg = config or CONFIG
    _, validation_history, periods, holdout = _prepare_frames(history, cfg)
    odds_by_match = _odds_snapshot(odds)

    validation: list[SafeForecast] = []
    for period, fixtures in periods:
        cache = build_period_cache(validation_history, period, cfg)
        if cache is None:
            log.info("Safe backtest period %s skipped (no prior data)", pd.Timestamp(period).date())
            continue
        predicted = predict_period(cache, fixtures, odds_by_match, "validation", cfg)
        validation.extend(predicted)
        log.info("Safe backtest period %s: %d fixtures, %d forecasts",
                 pd.Timestamp(period).date(), len(fixtures), len(predicted))

    holdout_forecasts: list[SafeForecast] = []
    if not holdout.empty:
        cutoff = _to_utc(holdout["kickoff"].min())
        cache = build_period_cache(validation_history, cutoff, cfg)
        if cache is not None:
            holdout_forecasts = predict_period(cache, holdout, odds_by_match, "holdout", cfg)
            log.info("Safe holdout at %s: %d fixtures, %d forecasts",
                     cutoff.date(), len(holdout), len(holdout_forecasts))

    tables = fit_all_calibrations(validation, cfg)
    forecasts = apply_calibration(validation + holdout_forecasts, tables, cfg)
    buckets = bucket_stats(forecasts, cfg)
    validation_rows = [row for row in forecasts if row.split == "validation"]
    holdout_rows = [row for row in forecasts if row.split == "holdout"]

    markets = sorted({row.market for row in forecasts})
    approvals: dict[str, dict[str, Any]] = {}
    health: dict[str, dict[str, Any]] = {}
    for market in markets:
        validation_high = high_probability_stats(
            [row for row in validation_rows if row.market == market], cfg
        )
        holdout_high = high_probability_stats(
            [row for row in holdout_rows if row.market == market], cfg
        )
        decision = market_approval(
            validation_high, holdout_high, cfg, has_calibration=market in tables
        )
        approvals[market] = decision
        validation_metrics = forecast_metrics([row for row in validation_rows if row.market == market])
        holdout_metrics = forecast_metrics([row for row in holdout_rows if row.market == market])
        calibrated_rows = [row for row in holdout_rows if row.market == market]
        if holdout_high["count"]:
            interval = holdout_high.get("interval_95")
            range_text = (
                f" (95% interval {interval[0] * 100:.0f}%-{interval[1] * 100:.0f}%)"
                if interval else ""
            )
            plain = (
                f"When the app says {holdout_high['predicted'] * 100:.0f}%, it landed "
                f"{holdout_high['actual'] * 100:.0f}% of the time "
                f"(n = {holdout_high['count']}{range_text})."
            )
        else:
            plain = f"No held-out forecasts at {cfg.min_safe_prob:.0%}+ for {market} (n = 0)."
        health[market] = {
            "market": market,
            "approved_for_picks": decision["approved_for_picks"],
            "status": decision["status"],
            "reason": decision["reason"],
            "calibration_version": tables[market].version if market in tables else None,
            "calibration": tables[market].as_dict() if market in tables else None,
            "buckets": buckets.get(market, {}),
            "validation": validation_metrics,
            "holdout": holdout_metrics,
            "high_probability": {"validation": validation_high, "holdout": holdout_high},
            "plain_english": plain,
        }

    approved_markets = sorted(market for market, values in approvals.items() if values["approved_for_picks"])
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": "walk-forward safe-picks backtest (simulated, not placed bets)",
        "note": (
            "Calibration fitted on validation seasons only; held-out seasons untouched until test. "
            "Approval uses the held-out seasons only, with a 95% Wilson interval on hit rate."
        ),
        "config": {
            "safe_backtest_frequency": cfg.safe_backtest_frequency,
            "holdout_seasons": list(cfg.holdout_seasons),
            "min_safe_prob": cfg.min_safe_prob,
            "min_fair_odds": cfg.min_fair_odds,
            "approval_min_n": cfg.approval_min_n,
            "approval_max_gap": cfg.approval_max_gap,
            "picks_per_day": cfg.picks_per_day,
            "calibration_method": cfg.calibration_method,
            "calibration_bucket_edges": list(cfg.calibration_bucket_edges),
            "model_version": cfg.model_version,
        },
        "n_forecasts": {"validation": len(validation_rows), "holdout": len(holdout_rows)},
        "periods": [pd.Timestamp(period).isoformat() for period, _ in periods],
        "approved_markets": approved_markets,
        "markets": health,
        "calibration_tables": {market: table.as_dict() for market, table in tables.items()},
        "approvals": approvals,
        "daily_top": simulate_daily_top(forecasts, approvals, cfg, require_approval=True),
        "daily_top_unfiltered": simulate_daily_top(forecasts, approvals, cfg, require_approval=False),
        "forecasts": [row.as_dict() for row in forecasts],
    }


def save_results(report: Mapping[str, Any], config: Config | None = None) -> str:
    """Persist the report locally and to Supabase when it is configured."""
    cfg = config or CONFIG
    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    full_path = PROCESSED_DIR / "safe_backtest.json"
    status_path = PROCESSED_DIR / "safe_market_status.json"
    full_path.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    status_path.write_text(
        json.dumps(report.get("markets", {}), indent=2, default=str), encoding="utf-8"
    )
    log.info("Saved safe backtest report and %d market verdicts locally", len(report.get("markets", {})))

    if not is_available(cfg):
        return "local-json"

    try:
        calibration_rows = [
            {
                "market": market,
                "version": table["version"],
                "table_json": json.dumps(table, default=str),
            }
            for market, table in report.get("calibration_tables", {}).items()
        ]
        status_rows = []
        for market, values in report.get("markets", {}).items():
            status_rows.append({
                "market": market,
                "status": values["status"],
                "brier": values.get("holdout", {}).get("brier"),
                "log_loss": values.get("holdout", {}).get("log_loss"),
                "approved_for_picks": bool(values["approved_for_picks"]),
                "model_version": report.get("config", {}).get("model_version"),
                "calibration_version": values.get("calibration_version"),
                "buckets": json.dumps(values.get("buckets", {}), default=str),
                "holdout_stats": json.dumps(values.get("holdout", {}), default=str),
                "approval_detail": json.dumps({
                    "reason": values.get("reason"),
                    "high_probability": values.get("high_probability", {}),
                    "validation": values.get("validation", {}),
                }, default=str),
                "detail": json.dumps({
                    "plain_english": values.get("plain_english"),
                    "calibration": values.get("calibration"),
                }, default=str),
            })
        connection = db(cfg)
        # One table per request: the five calibration payloads total ~12 MB and
        # a single PostgREST insert times out even with a long client timeout.
        for row in calibration_rows:
            connection.insert(
                "calibration_tables", [row], upsert=True, on_conflict="market,version"
            )
        connection.insert("market_status", status_rows, upsert=True, on_conflict="market")
        log.info("Saved %d calibration tables and %d market verdicts to Supabase",
                 len(calibration_rows), len(status_rows))
        return "supabase"
    except Exception as exc:
        log.warning("Could not save safe backtest to Supabase: %s", type(exc).__name__)
        return "local-json"


def load_history_locally() -> tuple[pd.DataFrame, pd.DataFrame]:
    matches_path = PROCESSED_DIR / "history_matches.csv"
    odds_path = PROCESSED_DIR / "history_odds.csv"
    if not matches_path.exists() or not odds_path.exists():
        return pd.DataFrame(), pd.DataFrame()
    return pd.read_csv(matches_path), pd.read_csv(odds_path)


def main() -> None:
    from engine.data.import_history import import_history

    matches, odds = load_history_locally()
    if matches.empty:
        stats = import_history()
        log.info("Import storage: %s", stats["storage"])
        matches, odds = load_history_locally()
    report = run_safe_backtest(matches, odds)
    storage = save_results(report)
    print(f"\n=== Safe Picks backtest ({storage}) ===")
    print(f"Validation forecasts: {report['n_forecasts']['validation']}")
    print(f"Held-out forecasts: {report['n_forecasts']['holdout']}")
    for market, values in report["markets"].items():
        high = values["high_probability"]["holdout"]
        interval = high.get("interval_95")
        range_text = (
            f" 95% CI {fmt(interval[0])}-{fmt(interval[1])}" if interval else ""
        )
        print(
            f"{market}: {values['status']} | {values['reason']} | "
            f"held-out 80%+ n={high['count']} predicted="
            f"{fmt(high['predicted'])} actual={fmt(high['actual'])}{range_text}"
        )
    daily = report["daily_top"]
    print(
        "Daily top: "
        f"picks={daily['overall']['picks']} hit_rate={fmt(daily['overall']['hit_rate'])} "
        f"all_hit_days={fmt(daily['share_of_days_all_picks_hit'])} "
        f"losing_streak={daily['longest_losing_streak_picks']} "
        f"no_pick_days={daily['no_pick_days']}"
    )
    if not report["approved_markets"]:
        print("No market is approved for safe picks yet.")


def fmt(value: object) -> str:
    return f"{float(value):.4f}" if value is not None else "n/a"


if __name__ == "__main__":
    main()
