"""Safe-market probabilities derived from one goal-model score grid.

Complementary selections are generated together so they always sum to 1:
`1X + 2`, `12 + X`, `X2 + 1`, each over/under pair, and each draw-no-bet pair.
Raw probabilities combine the goal grid with empirical rates, then are anchored
to margin-removed bookmaker probabilities when odds exist (or shrunk toward a
league base rate otherwise). Calibration is applied in ``calibration.py`` and
must happen before anything is ranked.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from math import exp, log
from typing import Any, Mapping, Sequence

import pandas as pd

from engine.analysis.calibration import CalibrationTable
from engine.analysis.features import FeatureValue, prior_matches
from engine.config import CONFIG, Config
from engine.data.fetch_history import season_label
from engine.models.goal_model import GoalGrid
from engine.value import fair_probabilities

SINGLES = ("1", "X", "2")
DOUBLES = {"1X": ("1", "X"), "12": ("1", "2"), "X2": ("X", "2")}
DNB = {"1_DNB": ("1", "2"), "2_DNB": ("2", "1")}


@dataclass(frozen=True)
class MarketProbability:
    """One safe selection with its model, empirical, anchored and calibrated values."""

    market: str
    selection: str
    line: float
    model_prob: float
    empirical_prob: float | None
    market_prob: float | None
    raw_prob: float
    probability: float
    calibrated_prob: float | None = None
    disputed: bool = False
    sample_size: int = 0
    method: str = "model_empirical"

    def as_dict(self) -> dict[str, Any]:
        return {
            "market": self.market, "selection": self.selection, "line": self.line,
            "model_prob": self.model_prob, "empirical_prob": self.empirical_prob,
            "market_prob": self.market_prob, "raw_prob": self.raw_prob,
            "probability": self.probability, "calibrated_prob": self.calibrated_prob,
            "disputed": self.disputed, "sample_size": self.sample_size, "method": self.method,
            "fair_odds": fair_odds(require_calibrated(self)) if self.calibrated_prob is not None else None,
        }


def _clamp(probability: float) -> float:
    return float(min(max(float(probability), 1e-6), 1.0 - 1e-6))


def _logit(probability: float) -> float:
    value = _clamp(probability)
    return log(value / (1.0 - value))


def fair_odds(probability: float) -> float:
    """Fair decimal odds for a probability (`1 / probability`)."""
    value = float(probability)
    if not 0.0 < value <= 1.0:
        raise ValueError(f"Probability must be in (0, 1], got {probability!r}")
    return 1.0 / value


def sample_size_penalty(sample_size: int, config: Config | None = None) -> float:
    """Penalise thin data linearly, capped by config.

    A feature with no sample gets the full configured penalty; a feature with
    at least ``safety_sample_min_n`` matches gets none.
    """
    cfg = config or CONFIG
    minimum = max(1, int(cfg.safety_sample_min_n))
    cap = max(0.0, float(cfg.safety_sample_penalty))
    observed = max(0, int(sample_size))
    if observed >= minimum:
        return 0.0
    return min(cap, (minimum - observed) / minimum * cap)


def safety_score(
    calibrated_prob: float,
    *,
    sample_size: int = 0,
    disputed: bool = False,
    config: Config | None = None,
    research_penalty: float = 0.0,
    volatility_penalty: float = 0.0,
) -> float:
    """Headline safety score. All deductions are explicit and configurable."""
    cfg = config or CONFIG
    score = float(calibrated_prob)
    score -= sample_size_penalty(sample_size, cfg)
    if disputed:
        score -= max(0.0, float(cfg.safety_dispute_penalty))
    score -= max(0.0, float(research_penalty))
    score -= max(0.0, float(volatility_penalty))
    return float(score)


def require_calibrated(probability: MarketProbability) -> float:
    """Return a calibrated probability or refuse to rank an uncalibrated one."""
    if probability.calibrated_prob is None:
        raise ValueError(
            f"Cannot rank uncalibrated probability for {probability.market}/{probability.selection}"
        )
    return float(probability.calibrated_prob)


def _market_of(selection: str) -> str:
    if selection in SINGLES:
        return "singles"
    if selection in DOUBLES:
        return "double_chance"
    if selection in DNB:
        return "dnb"
    if selection.startswith(("btts_yes", "btts_no")):
        return "btts"
    if selection.startswith(("home_", "away_")):
        return "team_goals"
    return "totals"


def _enabled(market: str, config: Config) -> bool:
    if market == "btts" and not config.enable_btts:
        return False
    if market == "ou_corners" and not config.enable_corners:
        return False
    return market in config.safe_markets


def _all_grid_probabilities(grid: GoalGrid, config: Config) -> dict[str, float]:
    singled = grid.outcomes()
    outcomes = {"1": singled["home"], "X": singled["draw"], "2": singled["away"]}
    probabilities = dict(outcomes)
    for selection, parts in DOUBLES.items():
        probabilities[selection] = sum(outcomes[part] for part in parts)
    single_total = outcomes["1"] + outcomes["2"]
    probabilities["1_DNB"] = outcomes["1"] / single_total if single_total > 0 else 0.5
    probabilities["2_DNB"] = outcomes["2"] / single_total if single_total > 0 else 0.5
    for line in config.safe_goals_lines:
        probabilities.update(grid.over_under(line))
    for line in config.safe_team_goals_lines:
        for side in ("home", "away"):
            team_probs = grid.team_over_under(side, line)
            probabilities[f"{side}_over_{line:g}"] = team_probs[f"over_{line:g}"]
            probabilities[f"{side}_under_{line:g}"] = team_probs[f"under_{line:g}"]
    if config.enable_btts:
        probabilities.update(
            {"btts_yes": grid.btts()["yes"], "btts_no": grid.btts()["no"]}
        )
    return {key: _clamp(value) for key, value in probabilities.items()}


def grid_probabilities(grid: GoalGrid, config: Config | None = None) -> dict[str, float]:
    """All enabled safe-market probabilities from one score grid."""
    cfg = config or CONFIG
    return {
        key: value
        for key, value in _all_grid_probabilities(grid, cfg).items()
        if _enabled(_market_of(key), cfg)
    }


def _fair_singles(
    odds: Mapping[str, float] | None, config: Config
) -> dict[str, float] | None:
    if not odds or any(odds.get(key) is None for key in SINGLES):
        return None
    try:
        values = [float(odds[key]) for key in SINGLES]
    except (TypeError, ValueError):
        return None
    if any(value <= 1.0 for value in values):
        return None
    fair = fair_probabilities(values, method=config.margin_removal)
    return {key: _clamp(float(value)) for key, value in zip(SINGLES, fair)}


def _fair_totals(
    odds: Mapping[str, float] | None, config: Config
) -> dict[float, dict[str, float]]:
    result: dict[float, dict[str, float]] = {}
    if not odds:
        return result
    for line in config.safe_goals_lines:
        over_key, under_key = f"over_{line:g}", f"under_{line:g}"
        if odds.get(over_key) is None or odds.get(under_key) is None:
            continue
        try:
            values = [float(odds[over_key]), float(odds[under_key])]
        except (TypeError, ValueError):
            continue
        if any(value <= 1.0 for value in values):
            continue
        fair = fair_probabilities(values, method=config.margin_removal)
        result[line] = {over_key: _clamp(fair[0]), under_key: _clamp(fair[1])}
    return result


def _market_probability(
    selection: str,
    fair_singles: Mapping[str, float] | None,
    fair_totals: Mapping[float, Mapping[str, float]],
) -> float | None:
    if selection in SINGLES:
        return fair_singles.get(selection) if fair_singles else None
    if selection in DOUBLES:
        if not fair_singles or any(part not in fair_singles for part in DOUBLES[selection]):
            return None
        return sum(fair_singles[part] for part in DOUBLES[selection])
    if selection in DNB:
        if not fair_singles:
            return None
        first, second = DNB[selection]
        total = fair_singles.get(first, 0.0) + fair_singles.get(second, 0.0)
        return fair_singles[first] / total if total > 0 and first in fair_singles else None
    for line, pair in fair_totals.items():
        if selection in pair:
            return pair[selection]
    return None  # team-goal and BTTS odds are not on the free Odds API tier


def _form_results(feature: FeatureValue | None) -> list[dict[str, Any]]:
    if feature is None or not isinstance(feature.value, dict):
        return []
    return [row for row in feature.value.get("results", []) if isinstance(row, dict)]


def _counts(results: Sequence[Mapping[str, Any]]) -> tuple[int, int, int]:
    wins = sum(1 for row in results if float(row["points"]) == 3.0)
    draws = sum(1 for row in results if float(row["points"]) == 1.0)
    losses = sum(1 for row in results if float(row["points"]) == 0.0)
    return wins, draws, losses


def _rate(part: int, total: int) -> float | None:
    return part / total if total > 0 else None


def _weighted_rate(
    first: float | None, first_n: int, second: float | None, second_n: int
) -> float | None:
    if first is None:
        return second
    if second is None:
        return first
    total = first_n + second_n
    if total <= 0:
        return (first + second) / 2.0
    return (first * first_n + second * second_n) / total


def _empirical_singles(
    features: Mapping[str, FeatureValue] | None
) -> tuple[dict[str, float | None], int]:
    features = features or {}
    home_feature = features.get("recent_form_home_venue")
    away_feature = features.get("recent_form_away_venue")
    home_results = _form_results(home_feature)
    away_results = _form_results(away_feature)
    n_home, n_away = len(home_results), len(away_results)
    hw, hd, hl = _counts(home_results)
    aw, ad, al = _counts(away_results)  # points from the away team's perspective

    home_win = _weighted_rate(_rate(hw, n_home), n_home, _rate(al, n_away), n_away)
    draw = _weighted_rate(_rate(hd, n_home), n_home, _rate(ad, n_away), n_away)
    away_win = _weighted_rate(_rate(hl, n_home), n_home, _rate(aw, n_away), n_away)
    if home_win is None or draw is None or away_win is None:
        return {"1": None, "X": None, "2": None}, 0
    total = home_win + draw + away_win
    if total <= 0:
        return {"1": None, "X": None, "2": None}, 0
    return {
        "1": home_win / total, "X": draw / total, "2": away_win / total,
    }, n_home + n_away


def _total_rate(results: Sequence[Mapping[str, Any]], line: float) -> float | None:
    if not results:
        return None
    hits = sum(
        1 for row in results
        if float(row["goals_for"]) + float(row["goals_against"]) > line
    )
    return hits / len(results)


def _profile_rate(feature: FeatureValue | None, key: str) -> float | None:
    if feature is None or not isinstance(feature.value, dict):
        return None
    rates = feature.value.get("over_rates", {})
    value = rates.get(key) if isinstance(rates, Mapping) else None
    return float(value) if value is not None else None


def _empirical_selection(
    selection: str,
    features: Mapping[str, FeatureValue] | None,
    singles: Mapping[str, float | None],
    singles_n: int,
    config: Config,
) -> FeatureValue:
    features = features or {}
    if selection in SINGLES or selection in DOUBLES or selection in DNB:
        if selection in SINGLES:
            value = singles.get(selection)
        elif selection in DOUBLES:
            parts = DOUBLES[selection]
            value = None if any(singles.get(part) is None for part in parts) else sum(
                singles[part] for part in parts
            )
        else:
            first, second = DNB[selection]
            denominator = (singles.get(first) or 0.0) + (singles.get(second) or 0.0)
            value = (singles[first] / denominator) if singles.get(first) is not None and denominator > 0 else None
        return FeatureValue(value=value, sample_size=singles_n, source="history_csv")

    home_profile = features.get("goal_profile_home")
    away_profile = features.get("goal_profile_away")
    if selection.startswith(("home_", "away_")):
        side = "home" if selection.startswith("home_") else "away"
        profile = home_profile if side == "home" else away_profile
        value = None
        if profile is not None and isinstance(profile.value, dict):
            failed = profile.value.get("failed_to_score_rate")
            if failed is not None:
                value = 1.0 - float(failed) if "over_" in selection else float(failed)
        return FeatureValue(value=value, sample_size=profile.sample_size if profile else 0)

    if selection.startswith("btts_"):
        failed = []
        for profile in (home_profile, away_profile):
            rate = profile.value.get("failed_to_score_rate") if profile and isinstance(profile.value, dict) else None
            failed.append(float(rate) if rate is not None else None)
        if any(rate is None for rate in failed):
            value = None
        else:
            yes = (1.0 - failed[0]) * (1.0 - failed[1])
            value = yes if selection == "btts_yes" else 1.0 - yes
        return FeatureValue(
            value=value, sample_size=min(home_profile.sample_size, away_profile.sample_size)
            if home_profile and away_profile else 0,
        )

    line = float(selection.rsplit("_", 1)[1])
    key = f"over_{line:g}"
    rate = _weighted_rate(
        _profile_rate(home_profile, key), home_profile.sample_size if home_profile else 0,
        _profile_rate(away_profile, key), away_profile.sample_size if away_profile else 0,
    )
    if rate is None:
        rate = _weighted_rate(
            _total_rate(_form_results(features.get("recent_form_home")), line),
            len(_form_results(features.get("recent_form_home"))),
            _total_rate(_form_results(features.get("recent_form_away")), line),
            len(_form_results(features.get("recent_form_away"))),
        )
    value = rate if selection.startswith("over_") else (1.0 - rate if rate is not None else None)
    return FeatureValue(
        value=value,
        sample_size=(home_profile.sample_size if home_profile else 0)
        + (away_profile.sample_size if away_profile else 0),
    )


def _combine(model_prob: float, empirical: FeatureValue | None, config: Config) -> float:
    if empirical is None or empirical.value is None or empirical.sample_size <= 0:
        return float(model_prob)
    weight = min(max(float(config.model_weight), 0.0), 1.0)
    return weight * float(model_prob) + (1.0 - weight) * float(empirical.value)


def _blend(
    raw: float, market_prob: float | None, base_rate: float | None, config: Config
) -> tuple[float, str, bool]:
    """Anchor to fair market odds, else shrink to a league base rate."""
    if market_prob is not None:
        weight = min(max(float(config.market_blend_weight), 0.0), 1.0)
        log_odds = (1.0 - weight) * _logit(raw) + weight * _logit(market_prob)
        blended = 1.0 / (1.0 + exp(-log_odds))
        return (
            _clamp(blended), "market_blend",
            abs(float(raw) - float(market_prob)) > float(config.dispute_gap),
        )
    if base_rate is not None:
        shrink = min(max(float(config.base_rate_shrink), 0.0), 1.0)
        return (
            _clamp((1.0 - shrink) * float(raw) + shrink * float(base_rate)),
            "base_rate_shrink", False,
        )
    return _clamp(raw), "model_empirical", False


def league_base_rates(
    history: pd.DataFrame,
    league: Any,
    as_of: Any,
    *,
    season: Any | None = None,
    config: Config | None = None,
) -> dict[str, float]:
    """Observed rates from prior finished matches in one league (no lookahead)."""
    cfg = config or CONFIG
    prior = prior_matches(history, as_of)
    if prior.empty or not {"league_code", "home_goals", "away_goals"}.issubset(prior.columns):
        return {}
    selected = prior.loc[prior["league_code"].astype("string").eq(str(league))]
    if season is not None and "season" in selected.columns:
        selected = selected.loc[selected["season"].astype("string").eq(season_label(str(season)))]
    if selected.empty:
        return {}
    home = pd.to_numeric(selected["home_goals"], errors="coerce")
    away = pd.to_numeric(selected["away_goals"], errors="coerce")
    total = home + away
    n = float(len(selected))
    p1, px, p2 = float((home > away).mean()), float((home == away).mean()), float((home < away).mean())
    rates: dict[str, float] = {"1": p1, "X": px, "2": p2}
    for selection, parts in DOUBLES.items():
        rates[selection] = sum(rates[part] for part in parts)
    for selection, (first, second) in DNB.items():
        denominator = rates[first] + rates[second]
        rates[selection] = rates[first] / denominator if denominator > 0 else 0.5
    for line in cfg.safe_goals_lines:
        over = float((total > line).mean())
        rates[f"over_{line:g}"] = over
        rates[f"under_{line:g}"] = 1.0 - over
    for line in cfg.safe_team_goals_lines:
        for side, goals in (("home", home), ("away", away)):
            over = float((goals > line).mean())
            rates[f"{side}_over_{line:g}"] = over
            rates[f"{side}_under_{line:g}"] = 1.0 - over
    if cfg.enable_btts:
        yes = float(((home > 0) & (away > 0)).mean())
        rates["btts_yes"], rates["btts_no"] = yes, 1.0 - yes
    return {key: _clamp(value) for key, value in rates.items() if n > 0}


def market_probabilities(
    grid: GoalGrid,
    features: Mapping[str, FeatureValue] | None = None,
    *,
    odds: Mapping[str, float] | None = None,
    base_rates: Mapping[str, float] | None = None,
    config: Config | None = None,
) -> list[MarketProbability]:
    """All enabled safe selections, anchored and ready for calibration."""
    cfg = config or CONFIG
    model = _all_grid_probabilities(grid, cfg)
    fair_singles = _fair_singles(odds, cfg)
    fair_totals = _fair_totals(odds, cfg)
    singles_empirical, singles_n = _empirical_singles(features)

    anchored: dict[str, dict[str, Any]] = {}
    for selection in SINGLES:
        empirical = _empirical_selection(selection, features, singles_empirical, singles_n, cfg)
        raw = _combine(model[selection], empirical, cfg)
        market_prob = _market_probability(selection, fair_singles, fair_totals)
        base = base_rates.get(selection) if base_rates else None
        probability, method, disputed = _blend(raw, market_prob, base, cfg)
        anchored[selection] = {
            "model": model[selection], "empirical": empirical.value, "raw": raw,
            "probability": probability, "market": market_prob, "base": base,
            "method": method, "disputed": disputed, "sample_size": empirical.sample_size,
        }
    raw_sum = sum(row["raw"] for row in anchored.values())
    probability_sum = sum(row["probability"] for row in anchored.values())
    for row in anchored.values():
        row["raw"] /= raw_sum
        row["probability"] /= probability_sum

    def make(
        selection: str, market: str, line: float, model_prob: float,
        empirical_prob: float | None, market_prob: float | None, raw: float,
        probability: float, disputed: bool, sample_size: int, method: str,
    ) -> MarketProbability:
        return MarketProbability(
            market=market, selection=selection, line=line, model_prob=_clamp(model_prob),
            empirical_prob=None if empirical_prob is None else _clamp(empirical_prob),
            market_prob=None if market_prob is None else _clamp(market_prob),
            raw_prob=_clamp(raw), probability=_clamp(probability), disputed=disputed,
            sample_size=int(sample_size), method=method,
        )

    results: list[MarketProbability] = []
    for selection in SINGLES:
        row = anchored[selection]
        results.append(make(
            selection, "singles", 0.0, row["model"], row["empirical"], row["market"],
            row["raw"], row["probability"], row["disputed"], row["sample_size"], row["method"],
        ))
    for selection, parts in DOUBLES.items():
        rows = [anchored[part] for part in parts]
        market_values = [row["market"] for row in rows]
        base_values = [row["base"] for row in rows]
        results.append(make(
            selection, "double_chance", 0.0,
            sum(model[part] for part in parts),
            None if any(row["empirical"] is None for row in rows) else sum(row["empirical"] for row in rows),
            sum(market_values) if None not in market_values else None,
            sum(row["raw"] for row in rows), sum(row["probability"] for row in rows),
            any(row["disputed"] for row in rows), sum(row["sample_size"] for row in rows),
            "derived_from_singles",
        ))
    for selection, (first, second) in DNB.items():
        first_row, second_row = anchored[first], anchored[second]
        denominator = first_row["raw"] + second_row["raw"]
        probability_denominator = first_row["probability"] + second_row["probability"]
        raw = first_row["raw"] / denominator if denominator > 0 else 0.5
        probability = first_row["probability"] / probability_denominator if probability_denominator > 0 else 0.5
        emp_denominator = (first_row["empirical"] or 0.0) + (second_row["empirical"] or 0.0)
        empirical = (
            first_row["empirical"] / emp_denominator
            if first_row["empirical"] is not None and second_row["empirical"] is not None and emp_denominator > 0
            else None
        )
        market_denominator = (first_row["market"] or 0.0) + (second_row["market"] or 0.0)
        market = (
            first_row["market"] / market_denominator
            if first_row["market"] is not None and second_row["market"] is not None and market_denominator > 0
            else None
        )
        results.append(make(
            selection, "dnb", 0.0, model[selection], empirical, market, raw, probability,
            first_row["disputed"] or second_row["disputed"],
            first_row["sample_size"] + second_row["sample_size"], "derived_from_singles",
        ))

    for market, keys in (
        ("totals", [(f"over_{line:g}", f"under_{line:g}", line) for line in cfg.safe_goals_lines]),
        ("team_goals", [
            (f"{side}_over_{line:g}", f"{side}_under_{line:g}", line)
            for line in cfg.safe_team_goals_lines for side in ("home", "away")
        ]),
        ("btts", [("btts_yes", "btts_no", 0.0)] if cfg.enable_btts else []),
    ):
        for over_key, under_key, line in keys:
            empirical = _empirical_selection(over_key, features, singles_empirical, singles_n, cfg)
            raw, method, disputed = _blend(
                _combine(model[over_key], empirical, cfg),
                _market_probability(over_key, fair_singles, fair_totals),
                base_rates.get(over_key) if base_rates else None, cfg,
            )
            results.append(make(
                over_key, market, line, model[over_key], empirical.value,
                _market_probability(over_key, fair_singles, fair_totals),
                raw, raw, disputed, empirical.sample_size, method,
            ))
            results.append(make(
                under_key, market, line, model[under_key],
                None if empirical.value is None else 1.0 - float(empirical.value),
                None if _market_probability(under_key, fair_singles, fair_totals) is None
                else _market_probability(under_key, fair_singles, fair_totals),
                1.0 - raw, 1.0 - raw, disputed, empirical.sample_size, "complement",
            ))

    return [row for row in results if _enabled(row.market, cfg)]


def probability_map(probabilities: Sequence[MarketProbability]) -> dict[str, float]:
    return {row.selection: row.probability for row in probabilities}


def calibrate_probabilities(
    probabilities: Sequence[MarketProbability],
    tables: Mapping[str, CalibrationTable],
) -> list[MarketProbability]:
    """Attach calibrated values, refusing to leave any selection uncalibrated."""
    missing = sorted({row.market for row in probabilities if row.market not in tables})
    if missing:
        raise ValueError(
            "No calibration table for: " + ", ".join(missing) + "; do not rank raw probabilities"
        )
    return [
        replace(row, calibrated_prob=tables[row.market].apply(row.probability))
        for row in probabilities
    ]
