"""Rule-based reason and risk text for safe picks. No LLM, no invented facts.

Every statistic quoted here carries its sample size. Referee information is
context only; it never changes goal-market probabilities.
"""

from __future__ import annotations

from typing import Any, Mapping

from engine.analysis.features import FeatureValue
from engine.config import CONFIG, Config
from engine.research import ResearchablePick

REASON_FLAG_RISKS = {
    "title_race": "Title-race motivation can override recent form.",
    "european_spot": "European qualification pressure can change tempo.",
    "relegation_battle": "Relegation pressure can change tempo.",
    "dead_rubber": "A dead rubber can mean rotation.",
    "fixture_congestion": "Fixture congestion raises rotation and fatigue risk.",
}


def selection_phrase(pick: ResearchablePick) -> str:
    """Plain-language name of a selection (no betting jargon where avoidable)."""
    selection, line = pick.selection, pick.line
    if selection == "1":
        return f"{pick.match.home} to win"
    if selection == "X":
        return "Draw"
    if selection == "2":
        return f"{pick.match.away} to win"
    if selection == "1X":
        return f"{pick.match.home} to win or draw (1X)"
    if selection == "X2":
        return f"{pick.match.away} to win or draw (X2)"
    if selection == "12":
        return "Either team to win (no draw)"
    if selection == "1_DNB":
        return f"Draw no bet: {pick.match.home}"
    if selection == "2_DNB":
        return f"Draw no bet: {pick.match.away}"
    if selection.startswith(("over_", "under_")):
        return f"{'Over' if selection.startswith('over_') else 'Under'} {line:g} goals"
    if selection.startswith(("home_", "away_")):
        side = pick.match.home if selection.startswith("home_") else pick.match.away
        kind = "Over" if "_over_" in selection else "Under"
        return f"{side} {kind} {line:g} goals"
    if selection == "btts_yes":
        return "Both teams to score"
    if selection == "btts_no":
        return "Both teams not to score"
    return selection


def _feature(
    features: Mapping[str, FeatureValue], key: str
) -> FeatureValue | None:
    value = features.get(key)
    return value if isinstance(value, FeatureValue) else None


def _mapping(feature: FeatureValue | None) -> Mapping[str, Any]:
    if feature is not None and isinstance(feature.value, Mapping):
        return feature.value
    return {}


def _form_reason(
    feature: FeatureValue | None, team: str, venue: str
) -> str | None:
    results = _mapping(feature).get("results", [])
    if not isinstance(results, list) or not results:
        return None
    wins = sum(1 for row in results if isinstance(row, Mapping) and float(row.get("points", 0)) == 3.0)
    clean_sheets = sum(
        1 for row in results
        if isinstance(row, Mapping) and float(row.get("goals_against", -1)) == 0.0
    )
    n = len(results)
    return f"{team} won {wins} of their last {n} {venue} matches and kept {clean_sheets} clean sheets (n={n})."


def _h2h_reason(feature: FeatureValue | None) -> str | None:
    value = _mapping(feature)
    n = int(getattr(feature, "sample_size", 0) or 0)
    if n <= 0:
        return None
    rates = value.get("over_rates", {})
    rate = rates.get("over_1.5") if isinstance(rates, Mapping) else None
    if rate is not None:
        return f"Last {n} head-to-heads: {float(rate):.0%} had 2+ goals (n={n})."
    wins = value.get("home_wins", 0)
    draws = value.get("draws", 0)
    return f"Last {n} head-to-heads: {int(wins)} home wins and {int(draws)} draws (n={n})."


def _profile_reason(feature: FeatureValue | None, team: str) -> str | None:
    value = _mapping(feature)
    n = int(getattr(feature, "sample_size", 0) or 0)
    failed = value.get("failed_to_score_rate")
    if n <= 0 or failed is None:
        return None
    return f"{team} failed to score in {float(failed):.0%} of their last {n} matches (n={n})."


def _referee_reason(feature: FeatureValue | None) -> str | None:
    value = _mapping(feature)
    n = int(getattr(feature, "sample_size", 0) or 0)
    yellows = value.get("yellows_per_match")
    if n <= 0 or yellows is None:
        return None
    return f"Referee averages {float(yellows):.1f} yellows per match (n={n}); context only."


def _standings_reason(
    feature: FeatureValue | None, team: str
) -> str | None:
    rows = feature.value if feature is not None and isinstance(feature.value, list) else []
    for row in rows:
        if isinstance(row, Mapping) and str(row.get("team")) == team:
            position = int(row.get("position", 0) or 0)
            points = int(row.get("points", 0) or 0)
            played = int(row.get("played", 0) or 0)
            return f"{team} are {position}th with {points} points from {played} matches (n={played})."
    return None


def _thin_data_risks(pick: ResearchablePick, features: Mapping[str, FeatureValue], config: Config) -> list[str]:
    risks: list[str] = []
    if int(pick.sample_size) < int(config.min_pick_sample_size):
        risks.append(
            f"Only {int(pick.sample_size)} supporting observations; thin data lowers safety."
        )
    for key, label in (
        ("recent_form_home", pick.match.home),
        ("recent_form_away", pick.match.away),
        ("head_to_head", "head-to-head"),
    ):
        feature = _feature(features, key)
        if feature is None or feature.sample_size <= 0:
            risks.append(f"No reliable {label} sample was available (n=0).")
            if len(risks) >= 2:
                break
    return risks


def build_explanation(
    pick: ResearchablePick,
    features: Mapping[str, FeatureValue] | None = None,
    config: Config | None = None,
) -> tuple[list[str], list[str]]:
    """Return 3-6 reasons and 1-3 risks, all grounded in real values."""
    cfg = config or CONFIG
    features = features or {}
    reasons: list[str] = []

    candidates = [
        _form_reason(_feature(features, "recent_form_home_venue"), pick.match.home, "home"),
        _form_reason(_feature(features, "recent_form_away_venue"), pick.match.away, "away"),
        _h2h_reason(_feature(features, "head_to_head")),
        _profile_reason(_feature(features, "goal_profile_home"), pick.match.home),
        _profile_reason(_feature(features, "goal_profile_away"), pick.match.away),
        _referee_reason(_feature(features, "referee")),
        _standings_reason(_feature(features, "standings"), pick.match.home),
    ]
    reasons.extend(text for text in candidates if text)

    if len(reasons) < 3:
        reasons.append(
            f"Goal model estimates {pick.grid.lambda_home:.2f} home / "
            f"{pick.grid.lambda_away:.2f} away goals; supporting sample n={pick.sample_size}."
        )
    if len(reasons) < 3:
        reasons.append(
            f"Calibrated probability {pick.calibrated_prob:.0%} with fair odds "
            f"{pick.fair_odds:.2f}, based on n={pick.sample_size} observations."
        )
    reasons = reasons[:6]

    risks: list[str] = list(pick.risks)[:3]
    if pick.sample_size < int(cfg.min_pick_sample_size):
        risks.append(
            f"Only {int(pick.sample_size)} supporting observations; thin data lowers safety."
        )
    if pick.disputed:
        risks.append(
            f"Model and market views differ by more than {cfg.dispute_gap:.0%}; treat with care."
        )
    importance = _feature(features, "importance")
    flags = _mapping(importance).get("flags", [])
    if isinstance(flags, list):
        for flag in flags:
            if str(flag) in REASON_FLAG_RISKS and len(risks) < 3:
                risks.append(REASON_FLAG_RISKS[str(flag)])
    if len(risks) < 3:
        risks.extend(_thin_data_risks(pick, features, cfg))
    if not risks:
        risks.append("Even high-probability picks lose sometimes; this is an estimate, not a promise.")
    return reasons, risks[:3]
