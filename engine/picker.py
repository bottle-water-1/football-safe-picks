"""Daily safe-pick selection, user-odds verdicts and reality-check text.

Eligibility is strict: calibrated probability, market approval, fair odds and
sample size all have to pass. One pick per match prevents correlated double
counts. Nothing here lowers a threshold to fill the daily list.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Mapping, Protocol, Sequence

from engine.analysis.features import FeatureValue
from engine.analysis.safe_markets import (
    MarketProbability,
    fair_odds,
    sample_size_penalty,
    safety_score,
)
from engine.config import CONFIG, Config
from engine.data.clean import normalize_key
from engine.explain import build_explanation
from engine.models.goal_model import GoalGrid
from engine.research import MatchRef, ResearchablePick


class PricedPick(Protocol):
    """Only the two numbers needed to judge an owner-entered price."""

    fair_odds: float
    calibrated_prob: float


@dataclass(frozen=True)
class PickCandidate:
    """One fixture and all of its calibrated safe-market probabilities."""

    match: MatchRef
    grid: GoalGrid
    probabilities: Sequence[MarketProbability]
    approved_markets: Mapping[str, bool]
    features: Mapping[str, FeatureValue] | None = None
    odds: Mapping[str, float] | None = None
    base_rates: Mapping[str, float] | None = None
    calibration_tables: Mapping[str, Any] | None = None
    calibration_version: str = ""
    volatility_penalty: float = 0.0


@dataclass(frozen=True)
class OddsVerdict:
    user_odds: float
    fair_odds: float
    required_odds: float
    worth_it: bool
    implied_probability: float | None
    difference: float | None
    message: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "user_odds": self.user_odds, "fair_odds": self.fair_odds,
            "required_odds": self.required_odds, "worth_it": self.worth_it,
            "implied_probability": self.implied_probability, "difference": self.difference,
            "message": self.message,
        }


@dataclass(frozen=True)
class DailyPicks:
    date: str
    picks: tuple[ResearchablePick, ...]
    combined_probability: float
    reality_check: Mapping[str, Any]
    message: str = ""
    fixture_data: Mapping[str, Any] = field(default_factory=dict)
    skipped_teams: tuple[Mapping[str, Any], ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "date": self.date,
            "picks": [pick.as_dict() for pick in self.picks],
            "combined_probability": self.combined_probability,
            "reality_check": dict(self.reality_check),
            "message": self.message,
            "fixture_data": dict(self.fixture_data),
            "skipped_teams": [dict(row) for row in self.skipped_teams],
        }


def accumulator_probability(picks: Sequence[ResearchablePick]) -> float:
    """Combined hit probability of the listed picks (independent product)."""
    result = 1.0
    for pick in picks:
        result *= float(pick.calibrated_prob)
    return float(result)


def reality_check(picks: Sequence[ResearchablePick]) -> dict[str, Any]:
    """The permanent honesty panel: losses, correlation and short odds."""
    combined = accumulator_probability(picks)
    lines = [
        "Reality check: a pick with 85% probability still loses about 1 in 7."
    ]
    for pick in picks[:3]:
        probability = float(pick.calibrated_prob)
        if 0.0 < probability < 1.0:
            lines.append(
                f"{pick.selection} at {probability:.0%} still loses about "
                f"1 in {1.0 / (1.0 - probability):.1f}."
            )
    if len(picks) > 1:
        lines.append(
            f"All {len(picks)} picks landing is about {combined:.0%}; combining multiplies "
            "risk, so playing singles is safer."
        )
    lines.append(
        "Short odds mean small profit, and the bookmaker margin can make long-run "
        "results break-even or negative."
    )
    return {
        "combined_probability": combined,
        "lines": lines,
        "singles_are_safer": True,
    }


def evaluate_user_odds(
    pick: PricedPick, user_odds: float, config: Config | None = None
) -> OddsVerdict:
    """Compare the owner's bookmaker price with fair odds plus the buffer."""
    cfg = config or CONFIG
    fair = float(pick.fair_odds)
    required = fair * float(cfg.odds_margin_buffer)
    try:
        odds = float(user_odds)
    except (TypeError, ValueError):
        odds = 0.0
    if not 1.0 < odds < float("inf"):
        return OddsVerdict(
            user_odds=odds, fair_odds=fair, required_odds=required, worth_it=False,
            implied_probability=None, difference=None,
            message="Price too low: this pick is not worth taking at these odds.",
        )
    implied = 1.0 / odds
    worth_it = odds >= required
    return OddsVerdict(
        user_odds=odds, fair_odds=fair, required_odds=required, worth_it=worth_it,
        implied_probability=implied, difference=float(pick.calibrated_prob) - implied,
        message=(
            f"Price worth taking: {odds:.2f} is at least the required {required:.2f}."
            if worth_it else
            "Price too low: this pick is not worth taking at these odds."
        ),
    )


def _eligible_rows(
    candidate: PickCandidate, config: Config
) -> list[tuple[float, MarketProbability]]:
    rows: list[tuple[float, MarketProbability]] = []
    for row in candidate.probabilities:
        if row.calibrated_prob is None:
            continue  # an uncalibrated probability can never be ranked
        if not candidate.approved_markets.get(row.market, False):
            continue
        probability = float(row.calibrated_prob)
        if probability < float(config.min_safe_prob):
            continue
        if fair_odds(probability) < float(config.min_fair_odds):
            continue
        if int(row.sample_size) < int(config.min_pick_sample_size):
            continue
        score = safety_score(
            probability,
            sample_size=row.sample_size,
            disputed=row.disputed,
            config=config,
            research_penalty=float(config.safety_research_penalty),
            volatility_penalty=float(candidate.volatility_penalty),
        )
        rows.append((score, row))
    return rows


def _choose_with_diversity(
    scored: Sequence[tuple[float, ResearchablePick]], limit: int, tolerance: float
) -> list[ResearchablePick]:
    ordered = sorted(scored, key=lambda item: item[0], reverse=True)
    chosen: list[ResearchablePick] = []
    deferred: list[ResearchablePick] = []
    leagues: set[str] = set()
    for score, pick in ordered:
        league = normalize_key(pick.match.league)
        if league in leagues and any(
            other_score >= score - tolerance
            and normalize_key(other.match.league) != league
            and other is not pick
            for other_score, other in ordered
            if other not in chosen and other not in deferred
        ):
            deferred.append(pick)
            continue
        chosen.append(pick)
        leagues.add(league)
        if len(chosen) >= limit:
            break
    if len(chosen) < limit:
        chosen.extend(deferred[: limit - len(chosen)])
    return chosen[:limit]


def pick_daily(
    candidates: Sequence[PickCandidate],
    date: str,
    config: Config | None = None,
    *,
    fixture_data: Mapping[str, Any] | None = None,
    skipped_teams: Sequence[Mapping[str, Any]] = (),
) -> DailyPicks:
    """Build the ranked daily list, or the explicit no-pick state."""
    cfg = config or CONFIG
    limit = min(int(cfg.max_picks_per_day), max(int(cfg.min_picks_per_day), int(cfg.picks_per_day)))

    best_per_match: dict[str, tuple[float, ResearchablePick]] = {}
    for candidate in candidates:
        rows = _eligible_rows(candidate, cfg)
        if not rows:
            continue
        score, row = max(rows, key=lambda item: item[0])
        probability = float(row.calibrated_prob or 0.0)
        pick = ResearchablePick(
            match=candidate.match,
            market=row.market,
            selection=row.selection,
            line=float(row.line),
            grid=candidate.grid,
            calibrated_prob=probability,
            raw_prob=row.raw_prob,
            fair_odds=fair_odds(probability),
            safety_score=score,
            features=candidate.features or {},
            odds=candidate.odds,
            base_rates=candidate.base_rates,
            calibration_tables=candidate.calibration_tables or {},
            research_penalty=float(cfg.safety_research_penalty),
            sample_size=row.sample_size,
            disputed=row.disputed,
            penalties={
                "sample": sample_size_penalty(row.sample_size, cfg),
                "research": float(cfg.safety_research_penalty),
                "volatility": float(candidate.volatility_penalty),
            },
            calibration_version=candidate.calibration_version,
        )
        reasons, risks = build_explanation(pick, candidate.features or {}, cfg)
        pick = replace(pick, reasons=tuple(reasons), risks=tuple(risks))
        identity = f"{normalize_key(candidate.match.home)}|{normalize_key(candidate.match.away)}"
        previous = best_per_match.get(identity)
        if previous is None or score > previous[0]:
            best_per_match[identity] = (score, pick)

    if not best_per_match:
        return DailyPicks(
            date=date, picks=(), combined_probability=0.0,
            reality_check=reality_check(()),
            message="No safe pick today",
            fixture_data=dict(fixture_data or {}),
            skipped_teams=tuple(dict(row) for row in skipped_teams),
        )

    selected = _choose_with_diversity(
        tuple(best_per_match.values()), limit, float(cfg.diversity_score_tolerance)
    )
    return DailyPicks(
        date=date,
        picks=tuple(selected),
        combined_probability=accumulator_probability(selected),
        reality_check=reality_check(selected),
        fixture_data=dict(fixture_data or {}),
        skipped_teams=tuple(dict(row) for row in skipped_teams),
    )
