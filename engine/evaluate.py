"""Evaluation metrics: Brier, log loss, calibration, ROI, hit rate, CLV."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Mapping, Sequence

import numpy as np

from engine.value import implied_probability


@dataclass(frozen=True)
class EvaluationRecord:
    """One market/selection forecast with its realized outcome."""

    market: str
    selection: str
    model_prob: float
    market_prob: float
    odds: float
    won: bool
    closing_odds: float | None = None
    stake_pct: float = 0.0
    bet: bool = False
    line: float = 0.0
    match_id: str = ""
    bookmaker: str = ""
    edge: float = 0.0
    ev: float = 0.0
    split: str = "validation"


def brier_score(probabilities: Sequence[float], outcomes: Sequence[float]) -> float:
    p = np.asarray(probabilities, dtype=float)
    y = np.asarray(outcomes, dtype=float)
    if len(p) != len(y) or len(p) == 0:
        raise ValueError("Probabilities and outcomes must have equal non-zero length")
    return float(np.mean((p - y) ** 2))


def log_loss(probabilities: Sequence[float], outcomes: Sequence[float]) -> float:
    p = np.clip(np.asarray(probabilities, dtype=float), 1e-9, 1 - 1e-9)
    y = np.asarray(outcomes, dtype=float)
    if len(p) != len(y) or len(p) == 0:
        raise ValueError("Probabilities and outcomes must have equal non-zero length")
    return float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p)))


def calibration_table(
    probabilities: Sequence[float], outcomes: Sequence[float], bins: int = 10
) -> list[dict[str, float]]:
    """Predicted bucket vs actual hit rate (reliability diagram data)."""
    p = np.asarray(probabilities, dtype=float)
    y = np.asarray(outcomes, dtype=float)
    if len(p) == 0:
        return []
    edges = np.linspace(0.0, 1.0, bins + 1)
    table: list[dict[str, float]] = []
    for low, high in zip(edges[:-1], edges[1:]):
        mask = (p >= low) & (p < high if high < 1 else p <= high)
        count = int(mask.sum())
        table.append(
            {
                "bucket": f"{low:.1f}-{high:.1f}",
                "predicted": float(p[mask].mean()) if count else float((low + high) / 2),
                "actual": float(y[mask].mean()) if count else 0.0,
                "count": count,
            }
        )
    return table


def max_calibration_gap(probabilities: Sequence[float], outcomes: Sequence[float], bins: int = 10) -> float:
    rows = calibration_table(probabilities, outcomes, bins)
    usable = [row for row in rows if row["count"] >= 10]
    if not usable:
        return 0.0
    return float(max(abs(row["predicted"] - row["actual"]) for row in usable))


def roi(records: Iterable[EvaluationRecord]) -> float:
    """Simulated ROI = total profit / total stake over flagged bets only."""
    stakes, profit = 0.0, 0.0
    for record in records:
        if not record.bet or record.stake_pct <= 0:
            continue
        stakes += record.stake_pct
        profit += record.stake_pct * (record.odds - 1) if record.won else -record.stake_pct
    return float(profit / stakes) if stakes > 0 else 0.0


def hit_rate(records: Sequence[EvaluationRecord]) -> float:
    bets = [r for r in records if r.bet]
    return float(sum(r.won for r in bets) / len(bets)) if bets else 0.0


def max_drawdown(curve: Sequence[float]) -> float:
    """Maximum peak-to-trough drop in a bankroll curve (positive number)."""
    if not curve:
        return 0.0
    peak, worst = float(curve[0]), 0.0
    for value in curve:
        peak = max(peak, float(value))
        worst = max(worst, peak - float(value))
    return worst


def closing_line_value(placed_odds: float, closing_odds: float | None) -> float | None:
    """Positive means the price shortened after our bet (good CLV)."""
    if closing_odds is None or closing_odds <= 1:
        return None
    return float(implied_probability(closing_odds) - implied_probability(placed_odds))


def mean_clv(records: Iterable[EvaluationRecord]) -> float | None:
    values = [
        value
        for record in records
        if record.bet
        and (value := closing_line_value(record.odds, record.closing_odds)) is not None
    ]
    return float(np.mean(values)) if values else None


def market_metrics(records: Sequence[EvaluationRecord], status: str, detail: Mapping[str, object] | None = None) -> dict:
    """Aggregate one market's validation results into a database-ready verdict."""
    model_probs = [r.model_prob for r in records]
    outcomes = [float(r.won) for r in records]
    baseline = [r.market_prob for r in records]
    bets = [r for r in records if r.bet]
    clv = mean_clv(records)
    metrics: dict[str, object] = {
        "market": status,  # replaced by caller
        "status": status,
        "brier": brier_score(model_probs, outcomes) if records else None,
        "log_loss": log_loss(model_probs, outcomes) if records else None,
        "baseline_log_loss": log_loss(baseline, outcomes) if records else None,
        "baseline_brier": brier_score(baseline, outcomes) if records else None,
        "calibration": calibration_table(model_probs, outcomes),
        "calibration_gap": max_calibration_gap(model_probs, outcomes),
        "roi": roi(records) if bets else None,
        "n_bets": len(bets),
        "hit_rate": hit_rate(records),
        "clv": clv,
        "n_forecasts": len(records),
    }
    if detail:
        metrics["detail"] = dict(detail)
    return metrics


def decide_status(metrics: Mapping[str, object], minimum_bets: int = 30) -> str:
    """Honest verdict: reject when worse than the bookmaker or losing."""
    n = int(metrics.get("n_forecasts") or 0)
    if n < 100:
        return "experimental"
    model_ll = metrics.get("log_loss")
    baseline_ll = metrics.get("baseline_log_loss")
    if model_ll is None or baseline_ll is None:
        return "experimental"
    if float(model_ll) > float(baseline_ll) * 1.02 + 1e-6:
        return "rejected"
    if float(metrics.get("calibration_gap") or 0) > 0.15:
        return "rejected"
    n_bets = int(metrics.get("n_bets") or 0)
    if n_bets < minimum_bets:
        return "experimental"
    if metrics.get("roi") is not None and float(metrics["roi"]) < 0:
        return "rejected"
    # The held-out season is stored alongside validation metrics; older rows
    # may also keep it nested under `detail`.
    holdout = metrics.get("holdout")
    if holdout is None and isinstance(metrics.get("detail"), Mapping):
        holdout = metrics["detail"].get("holdout")
    if isinstance(holdout, Mapping) and holdout.get("log_loss") is not None:
        if float(holdout["log_loss"]) > float(baseline_ll) * 1.15 + 1e-6:
            return "experimental"
    return "approved"
