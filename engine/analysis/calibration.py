"""Per-market monotonic calibration fitted only on out-of-sample forecasts.

The V1 backtest showed the goal model is overconfident in the 80-90% range,
so Safe Picks never rank on raw probabilities. A :class:`CalibrationTable` is
built from walk-forward validation predictions only; the held-out season is
reserved for testing the fitted table, never for fitting it.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any, Iterable, Mapping

import numpy as np
import pandas as pd
from scipy.special import logit
from sklearn.isotonic import IsotonicRegression
from sklearn.linear_model import LogisticRegression

from engine.config import CONFIG, Config
from engine.logging_config import get_logger

log = get_logger(__name__)


@dataclass(frozen=True)
class CalibrationRecord:
    """One out-of-sample forecast and its realised outcome."""

    market: str
    selection: str
    probability: float
    won: bool
    split: str = "validation"


@dataclass(frozen=True)
class CalibrationPoint:
    """One observed forecast probability and its calibrated value."""

    probability: float
    calibrated: float
    n: int


@dataclass(frozen=True)
class CalibrationTable:
    """A serialized monotonic map from raw probability to calibrated probability."""

    market: str
    version: str
    method: str
    fit_on: str
    n_samples: int
    points: tuple[CalibrationPoint, ...]

    def apply(self, probability: float) -> float:
        """Apply the monotonic map, clamping outside the fitted range."""
        value = float(probability)
        if not self.points or not np.isfinite(value):
            return value
        xs = [point.probability for point in self.points]
        ys = [point.calibrated for point in self.points]
        if value <= xs[0]:
            return float(ys[0])
        if value >= xs[-1]:
            return float(ys[-1])
        return float(np.interp(value, xs, ys))

    def as_dict(self) -> dict[str, Any]:
        return {
            "market": self.market,
            "version": self.version,
            "method": self.method,
            "fit_on": self.fit_on,
            "n_samples": self.n_samples,
            "points": [
                {"probability": p.probability, "calibrated": p.calibrated, "n": p.n}
                for p in self.points
            ],
        }


def _field(record: Any, name: str, default: Any = None) -> Any:
    if isinstance(record, Mapping):
        return record.get(name, default)
    if isinstance(record, pd.Series):
        return record.get(name, default)
    return getattr(record, name, default)


def _oos_records(
    records: Iterable[Any], market: str, config: Config
) -> tuple[list[float], list[float]]:
    """Keep only walk-forward out-of-sample rows for this market."""
    allowed = set(config.calibration_oos_splits)
    probabilities: list[float] = []
    outcomes: list[float] = []
    for record in records:
        if str(_field(record, "market", "")) != market:
            continue
        split = str(_field(record, "split", ""))
        if split not in allowed:
            continue
        won = _field(record, "won", None)
        if won is None:
            won = _field(record, "outcome", None)
        if won is None:
            continue
        probability = _field(record, "probability", None)
        if probability is None:
            probability = _field(record, "model_prob", None)
        try:
            p = float(probability)
            y = float(bool(won))
        except (TypeError, ValueError):
            continue
        if np.isfinite(p) and 0.0 <= p <= 1.0:
            probabilities.append(p)
            outcomes.append(y)
    return probabilities, outcomes


def fit_calibration(
    records: Iterable[Any],
    market: str,
    *,
    config: Config | None = None,
    method: str | None = None,
) -> CalibrationTable:
    """Fit one monotonic calibration map from OOS forecasts for ``market``.

    Rows labelled `holdout` or `in_sample` are deliberately ignored: they are
    for testing or training the goal model, not for fitting calibration.
    """
    cfg = config or CONFIG
    approach = (method or cfg.calibration_method).lower()
    probabilities, outcomes = _oos_records(records, market, cfg)
    if len(probabilities) < int(cfg.calibration_min_n):
        raise ValueError(
            f"Not enough out-of-sample forecasts for {market}: "
            f"{len(probabilities)} < {cfg.calibration_min_n}"
        )

    x = np.asarray(probabilities, dtype=float)
    y = np.asarray(outcomes, dtype=float)
    if approach == "platt":
        classifier = LogisticRegression(C=1e6, solver="lbfgs", max_iter=1000)
        logits = logit(np.clip(x, 1e-6, 1 - 1e-6)).reshape(-1, 1)
        classifier.fit(logits, y)
        predicted = classifier.predict_proba(logits)[:, 1]
    elif approach == "isotonic":
        model = IsotonicRegression(
            y_min=cfg.calibration_y_min, y_max=cfg.calibration_y_max, out_of_bounds="clip"
        )
        model.fit(x, y)
        predicted = model.predict(x)
    else:
        raise ValueError(f"Unknown calibration method: {approach!r}")

    observed = pd.DataFrame({"probability": x, "calibrated": np.asarray(predicted, dtype=float)})
    grouped = observed.groupby("probability", as_index=False).agg(
        calibrated=("calibrated", "mean"), n=("calibrated", "size")
    )
    points = tuple(
        CalibrationPoint(
            probability=float(row.probability),
            calibrated=float(np.clip(row.calibrated, cfg.calibration_y_min, cfg.calibration_y_max)),
            n=int(row.n),
        )
        for row in grouped.itertuples(index=False)
    )
    signature = "|".join(
        [market, approach, str(len(x))]
        + [f"{p.probability:.6f}:{p.calibrated:.6f}" for p in points]
    )
    version = hashlib.sha256(signature.encode("utf-8")).hexdigest()[:12]
    return CalibrationTable(
        market=market,
        version=version,
        method=approach,
        fit_on="walk_forward_out_of_sample",
        n_samples=len(x),
        points=points,
    )


def fit_all_calibrations(
    records: Iterable[Any], config: Config | None = None
) -> dict[str, CalibrationTable]:
    """Fit one table per market with enough OOS data; skip the rest honestly."""
    cfg = config or CONFIG
    rows = list(records)
    markets = sorted({str(_field(record, "market", "")) for record in rows} - {""})
    tables: dict[str, CalibrationTable] = {}
    for market in markets:
        try:
            tables[market] = fit_calibration(rows, market, config=cfg)
        except ValueError as exc:
            log.warning("Calibration skipped for %s: %s", market, exc)
    return tables


def apply_calibration(probability: float, table: CalibrationTable) -> float:
    """Return the calibrated probability, never the raw one."""
    return table.apply(probability)
