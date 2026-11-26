"""Time-weighted Poisson / Dixon-Coles model for football goals.

The same fitted score grid powers 1X2, goals over/under and BTTS, so those
markets are consistent with each other. Fitting is strict about no lookahead:
only matches with kickoff strictly before ``as_of`` are used.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

import numpy as np
import pandas as pd
import statsmodels.api as sm
from scipy.optimize import minimize_scalar
from scipy.stats import poisson

from engine.config import CONFIG, Config
from engine.logging_config import get_logger

log = get_logger(__name__)


def dixon_coles_tau(x: int, y: int, lambda_home: float, lambda_away: float, rho: float) -> float:
    """Low-score correction factor (positive rho lifts 0-0 and 1-1)."""
    if x == 0 and y == 0:
        return 1.0 - lambda_home * lambda_away * rho
    if x == 0 and y == 1:
        return 1.0 + lambda_home * rho
    if x == 1 and y == 0:
        return 1.0 + lambda_away * rho
    if x == 1 and y == 1:
        return 1.0 - rho
    return 1.0


@dataclass(frozen=True)
class GoalGrid:
    """Probability grid over scorelines 0..max x 0..max."""

    probabilities: np.ndarray
    lambda_home: float
    lambda_away: float
    rho: float

    def outcomes(self) -> dict[str, float]:
        grid = self.probabilities
        return {
            "home": float(np.tril(grid, k=-1).sum()),
            "draw": float(np.trace(grid)),
            "away": float(np.triu(grid, k=1).sum()),
        }

    def over_under(self, line: float) -> dict[str, float]:
        totals = np.add.outer(np.arange(self.probabilities.shape[0]), np.arange(self.probabilities.shape[1]))
        over = float(self.probabilities[totals > line].sum())
        return {f"over_{line}": over, f"under_{line}": 1.0 - over}

    def btts(self) -> dict[str, float]:
        grid = self.probabilities
        yes = float(grid[1:, 1:].sum())
        return {"yes": yes, "no": 1.0 - yes}

    def team_over_under(self, side: str, line: float) -> dict[str, float]:
        marginal = (
            self.probabilities.sum(axis=1) if side == "home" else self.probabilities.sum(axis=0)
        )
        over = float(marginal[np.arange(len(marginal)) > line].sum())
        return {f"over_{line}": over, f"under_{line}": 1.0 - over}


class GoalModel:
    """Poisson strength model with exponential time decay."""

    def __init__(self, config: Config | None = None) -> None:
        self.config = config or CONFIG
        self.teams: list[str] = []
        self.team_matches: dict[str, int] = {}
        self.attack: dict[str, float] = {}
        self.defense: dict[str, float] = {}
        self.home_advantage: float = 0.0
        self.rho: float = 0.0
        self.as_of: pd.Timestamp | None = None
        self.n_training: int = 0
        self.fitted = False

    # ---- fitting ---------------------------------------------------------
    def _training_rows(self, history: pd.DataFrame, as_of: pd.Timestamp) -> pd.DataFrame:
        required = {"kickoff", "home_team", "away_team", "home_goals", "away_goals"}
        missing = required.difference(history.columns)
        if missing:
            raise ValueError(f"History is missing columns: {sorted(missing)}")
        frame = history.copy()
        frame["kickoff"] = pd.to_datetime(frame["kickoff"], utc=True, errors="coerce")
        cutoff = pd.Timestamp(as_of)
        if cutoff.tzinfo is None:
            cutoff = cutoff.tz_localize("UTC")
        # Strict inequality: a match at exactly kickoff time is never training data.
        frame = frame[
            (frame["kickoff"] < cutoff)
            & frame["home_goals"].notna()
            & frame["away_goals"].notna()
        ].copy()
        max_days = self.config.train_max_days
        if max_days > 0:
            earliest = cutoff - pd.Timedelta(days=max_days)
            frame = frame[frame["kickoff"] >= earliest].copy()
        return frame

    def fit(self, history: pd.DataFrame, as_of: pd.Timestamp) -> "GoalModel":
        frame = self._training_rows(history, as_of)
        if len(frame) < 20:
            raise ValueError(f"Not enough finished matches before {as_of}: {len(frame)}")
        self.as_of = pd.Timestamp(as_of)
        self.n_training = len(frame)
        self.teams = sorted(set(frame["home_team"]) | set(frame["away_team"]))

        counts: dict[str, int] = {team: 0 for team in self.teams}
        for home, away in zip(frame["home_team"], frame["away_team"]):
            counts[home] += 1
            counts[away] += 1
        self.team_matches = counts

        n_teams = len(self.teams)
        att_index = {team: i + 1 for i, team in enumerate(self.teams)}
        def_index = {team: i + n_teams + 1 for i, team in enumerate(self.teams)}
        n_cols = 1 + 2 * n_teams
        rows: list[np.ndarray] = []
        targets: list[float] = []
        weights: list[float] = []
        cutoff = pd.Timestamp(as_of)
        if cutoff.tzinfo is None:
            cutoff = cutoff.tz_localize("UTC")
        half_life = max(self.config.decay_half_life_days, 1.0)

        for row in frame.itertuples(index=False):
            age_days = max((cutoff - row.kickoff).total_seconds() / 86400.0, 0.0)
            weight = float(2.0 ** (-age_days / half_life))
            if weight < 1e-4:
                continue
            for side, scoring, conceding, goals in (
                ("home", row.home_team, row.away_team, row.home_goals),
                ("away", row.away_team, row.home_team, row.away_goals),
            ):
                x = np.zeros(n_cols)
                x[0] = 1.0 if side == "home" else 0.0
                x[att_index[scoring]] = 1.0
                x[def_index[conceding]] = 1.0
                rows.append(x)
                targets.append(float(goals))
                weights.append(weight)

        # Weak priors: each team's attack/defence is pulled towards average.
        for team in self.teams:
            for index in (att_index[team], def_index[team]):
                x = np.zeros(n_cols)
                x[index] = 1.0
                rows.append(x)
                targets.append(1.0)
                weights.append(self.config.prior_strength_weight)

        X = np.asarray(rows, dtype=float)
        y = np.asarray(targets, dtype=float)
        w = np.asarray(weights, dtype=float)
        model = sm.GLM(y, X, family=sm.families.Poisson(link=sm.families.links.Log()), freq_weights=w)
        result = model.fit(maxiter=200)
        params = np.asarray(result.params, dtype=float)
        if not np.all(np.isfinite(params)):
            raise RuntimeError("Poisson fit produced non-finite parameters")
        self.home_advantage = float(params[0])
        self.attack = {team: float(params[att_index[team]]) for team in self.teams}
        self.defense = {team: float(params[def_index[team]]) for team in self.teams}
        self.rho = self._fit_rho(frame, half_life)
        self.fitted = True
        return self

    def _fit_rho(self, frame: pd.DataFrame, half_life: float) -> float:
        """Fit Dixon-Coles rho by weighted maximum likelihood (0 if unstable)."""
        if len(frame) < 100:
            return 0.0
        records: list[tuple[int, int, float, float, float]] = []
        cutoff = self.as_of
        assert cutoff is not None
        for row in frame.itertuples(index=False):
            age_days = max((cutoff - row.kickoff).total_seconds() / 86400.0, 0.0)
            weight = float(2.0 ** (-age_days / half_life))
            if weight < 1e-4:
                continue
            if row.home_team not in self.attack or row.away_team not in self.defense:
                continue
            lh, la = self.lambdas(row.home_team, row.away_team)
            records.append((int(row.home_goals), int(row.away_goals), lh, la, weight))

        def objective(rho: float) -> float:
            total = 0.0
            for x, y, lh, la, weight in records:
                tau = dixon_coles_tau(x, y, lh, la, rho)
                total -= weight * np.log(max(tau, 1e-8))
            return total

        try:
            result = minimize_scalar(objective, bounds=(-0.15, 0.15), method="bounded")
            return float(result.x) if result.success and np.isfinite(result.x) else 0.0
        except Exception:
            return 0.0

    # ---- prediction ------------------------------------------------------
    def lambdas(self, home_team: str, away_team: str) -> tuple[float, float]:
        lh = np.exp(self.home_advantage + self.attack.get(home_team, 0.0) + self.defense.get(away_team, 0.0))
        la = np.exp(self.attack.get(away_team, 0.0) + self.defense.get(home_team, 0.0))
        return float(lh), float(la)

    def can_predict(self, home_team: str, away_team: str) -> bool:
        minimum = self.config.min_team_matches
        return (
            self.fitted
            and self.team_matches.get(home_team, 0) >= minimum
            and self.team_matches.get(away_team, 0) >= minimum
        )

    def predict(self, home_team: str, away_team: str) -> GoalGrid:
        if not self.fitted:
            raise RuntimeError("GoalModel.fit() must be called before predict()")
        lh, la = self.lambdas(home_team, away_team)
        size = self.config.max_goals_grid + 1
        home_pmf = poisson.pmf(np.arange(size), lh)
        away_pmf = poisson.pmf(np.arange(size), la)
        grid = np.outer(home_pmf, away_pmf)
        for x in range(min(2, size)):
            for y in range(min(2, size)):
                grid[x, y] *= dixon_coles_tau(x, y, lh, la, self.rho)
        total = grid.sum()
        if total <= 0 or not np.isfinite(total):
            raise RuntimeError("Invalid score grid")
        grid /= total
        return GoalGrid(grid, lh, la, self.rho)

    def summary(self) -> dict[str, Any]:
        return {
            "model_version": self.config.model_version,
            "n_training": self.n_training,
            "n_teams": len(self.teams),
            "home_advantage": self.home_advantage,
            "rho": self.rho,
            "as_of": self.as_of.isoformat() if self.as_of is not None else None,
        }
