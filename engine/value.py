"""Odds conversion, margin removal, edge, EV, Kelly staking and ranking.

Every threshold comes from ``Config`` (or DB settings overrides); nothing is
hardcoded here. A bet is flagged only when all four gates in spec section 6
pass, including an ``approved`` backtest verdict for its market.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Sequence

from engine.config import CONFIG, Config
from engine.logging_config import get_logger

log = get_logger(__name__)

MARKET_SELECTIONS: dict[str, tuple[str, ...] | None] = {
    "1x2": ("home", "draw", "away"),   # 'match_result' module
    "ou_goals": None,                  # 'goals' module, dynamic over_X / under_X
    "btts": ("yes", "no"),
    "ou_corners": None,                # 'corners' module, dynamic
}


@dataclass(frozen=True)
class OddsQuote:
    match_id: int | str
    bookmaker: str
    market: str
    selection: str
    odds: float
    line: float = 0.0
    is_closing: bool = False


@dataclass(frozen=True)
class ValueBet:
    match_id: int | str
    market: str
    selection: str
    line: float
    bookmaker: str
    odds: float
    model_prob: float
    market_prob: float
    edge: float
    ev: float
    suggested_stake_pct: float

    def as_dict(self) -> dict[str, Any]:
        return {
            "match_id": self.match_id, "market": self.market, "selection": self.selection,
            "line": self.line, "bookmaker": self.bookmaker, "odds": self.odds,
            "model_prob": self.model_prob, "market_prob": self.market_prob,
            "edge": self.edge, "ev": self.ev,
            "suggested_stake_pct": self.suggested_stake_pct,
        }


def implied_probability(odds: float) -> float:
    """Decimal odds -> implied probability (including the bookmaker margin)."""
    try:
        value = float(odds)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid odds: {odds!r}") from exc
    if not 1.0 < value < float("inf"):
        raise ValueError(f"Decimal odds must be greater than 1, got {odds!r}")
    return 1.0 / value


def remove_margin(probabilities: Sequence[float] | Mapping[str, float]) -> Any:
    """Proportional normalization of implied probabilities to sum to 1."""
    values = list(probabilities.values()) if isinstance(probabilities, Mapping) else list(probabilities)
    if not values or any(float(v) < 0 for v in values):
        raise ValueError("Probabilities must be non-negative and non-empty")
    total = float(sum(values))
    if total <= 0:
        raise ValueError("Sum of implied probabilities must be positive")
    normalized = [float(v) / total for v in values]
    if isinstance(probabilities, Mapping):
        return dict(zip(probabilities.keys(), normalized))
    return normalized


def shin_fair_probabilities(odds_values: Sequence[float]) -> list[float]:
    """Shin's method: remove margin assuming a fraction of insider trading."""
    raw = [implied_probability(o) for o in odds_values]
    total = sum(raw)

    def fair(z: float) -> list[float]:
        if z <= 0:
            return [p / total for p in raw]
        return [
            (float((z * z + 4.0 * (1.0 - z) * p * p / total) ** 0.5) - z) / (2.0 * (1.0 - z))
            for p in raw
        ]

    low, high = 0.0, 0.99
    for _ in range(80):
        mid = (low + high) / 2.0
        if sum(fair(mid)) > 1.0:
            low = mid
        else:
            high = mid
    result = fair((low + high) / 2.0)
    return [max(p, 1e-9) for p in result]


def fair_probabilities(odds_values: Sequence[float], method: str = "proportional") -> list[float]:
    if method == "shin":
        return shin_fair_probabilities(odds_values)
    return list(remove_margin([implied_probability(o) for o in odds_values]))


def edge(model_prob: float, market_prob: float) -> float:
    return float(model_prob) - float(market_prob)


def expected_value(model_prob: float, odds: float) -> float:
    return float(model_prob) * float(odds) - 1.0


def kelly_fraction(model_prob: float, odds: float) -> float:
    net = float(odds) - 1.0
    if net <= 0:
        return 0.0
    return max((expected_value(model_prob, odds) / net), 0.0)


def fractional_kelly(model_prob: float, odds: float, config: Config | None = None) -> float:
    """Fractional Kelly stake as a fraction of bankroll, capped by config."""
    cfg = config or CONFIG
    raw = kelly_fraction(model_prob, odds) * cfg.kelly_fraction
    return float(min(max(raw, 0.0), cfg.max_stake_pct))


def _expected_selections(market: str, line: float) -> tuple[str, ...]:
    if market in ("ou_goals", "ou_corners"):
        return (f"over_{line:g}", f"under_{line:g}")
    return MARKET_SELECTIONS.get(market, ())


def evaluate_bet(
    *,
    market: str,
    selection: str,
    line: float,
    model_prob: float,
    fair_prob: float,
    odds: float,
    bookmaker: str,
    match_id: int | str,
    market_status: Mapping[str, str],
    config: Config | None = None,
) -> ValueBet | None:
    """Apply all value gates; return None when any gate fails."""
    cfg = config or CONFIG
    if str(market_status.get(market, "experimental")).lower() != "approved":
        return None
    if not (cfg.min_odds <= odds <= cfg.max_odds):
        return None
    diff = edge(model_prob, fair_prob)
    ev = expected_value(model_prob, odds)
    if diff < cfg.min_edge or ev < cfg.min_ev:
        return None
    return ValueBet(
        match_id=match_id, market=market, selection=selection, line=line,
        bookmaker=bookmaker, odds=float(odds), model_prob=float(model_prob),
        market_prob=float(fair_prob), edge=float(diff), ev=float(ev),
        suggested_stake_pct=fractional_kelly(model_prob, odds, cfg),
    )


def find_value_bets(
    predictions: Mapping[Any, Mapping[str, Mapping[str, float]]],
    odds: Iterable[OddsQuote],
    market_status: Mapping[str, str] | None = None,
    config: Config | None = None,
) -> list[ValueBet]:
    """Compare model probabilities with every complete bookmaker quote.

    ``predictions`` is {match_id: {market: {selection: probability}}}.
    Returns an empty list (the UI's "No bet today" state) when nothing passes.
    """
    cfg = config or CONFIG
    statuses = dict(market_status or {})
    grouped: dict[tuple[Any, str, str, float, bool], list[OddsQuote]] = {}
    for quote in odds:
        key = (quote.match_id, quote.bookmaker, quote.market, float(quote.line), quote.is_closing)
        grouped.setdefault(key, []).append(quote)

    candidates: dict[tuple[Any, str, str, float], ValueBet] = {}
    for (match_id, bookmaker, market, line, closing), quotes in grouped.items():
        expected = _expected_selections(market, line)
        if not expected or any(q.selection not in expected for q in quotes):
            continue
        by_selection = {q.selection: q for q in quotes}
        if len(by_selection) != len(expected):
            continue
        probs = fair_probabilities(
            [by_selection[name].odds for name in expected], cfg.margin_removal
        )
        fair = dict(zip(expected, probs))
        model_probs = predictions.get(match_id, {}).get(market, {})
        for name in expected:
            model_prob = model_probs.get(name)
            if model_prob is None:
                continue
            quote = by_selection[name]
            bet = evaluate_bet(
                market=market, selection=name, line=line, model_prob=float(model_prob),
                fair_prob=fair[name], odds=quote.odds, bookmaker=bookmaker,
                match_id=match_id, market_status=statuses, config=cfg,
            )
            if bet is None:
                continue
            key = (match_id, market, name, line)
            current = candidates.get(key)
            # Keep the highest-EV quote for each selection.
            if current is None or bet.ev > current.ev:
                candidates[key] = bet
    return rank_value_bets(candidates.values())


def rank_value_bets(bets: Iterable[ValueBet]) -> list[ValueBet]:
    """Rank by edge first, then EV — never by raw probability."""
    return sorted(bets, key=lambda bet: (bet.edge, bet.ev), reverse=True)
