"""Overdispersed corner counts using a Negative Binomial model.

Corner totals are more variable than Poisson allows, so we fit team corner-for
and corner-against strengths with a time-weighted NB GLM and convolve the two
team distributions into a match-total distribution.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd
import statsmodels.api as sm
from scipy.stats import nbinom

from engine.config import CONFIG, Config
from engine.logging_config import get_logger

log = get_logger(__name__)
MAX_CORNERS = 40


@dataclass(frozen=True)
class CornerGrid:
    home: np.ndarray
    away: np.ndarray
    total: np.ndarray
    alpha: float

    def _probs(self, side: str) -> np.ndarray:
        return self.home if side == "home" else self.away

    def over_under(self, line: float) -> dict[str, float]:
        indices = np.arange(len(self.total))
        over = float(self.total[indices > line].sum())
        return {f"over_{line:g}": over, f"under_{line:g}": 1.0 - over}

    def team_over_under(self, side: str, line: float) -> dict[str, float]:
        probs = self._probs(side)
        indices = np.arange(len(probs))
        over = float(probs[indices > line].sum())
        return {f"{side}_over_{line:g}": over, f"{side}_under_{line:g}": 1.0 - over}


class CornerModel:
    def __init__(self, config: Config | None = None) -> None:
        self.config = config or CONFIG
        self.teams: list[str] = []
        self.team_matches: dict[str, int] = {}
        self.attack: dict[str, float] = {}
        self.defense: dict[str, float] = {}
        self.home_advantage: float = 0.0
        self.alpha: float = 0.2
        self.as_of: pd.Timestamp | None = None
        self.n_training: int = 0
        self.fitted = False

    def _training_rows(self, history: pd.DataFrame, as_of: pd.Timestamp) -> pd.DataFrame:
        required = {"kickoff", "home_team", "away_team", "home_corners", "away_corners"}
        missing = required.difference(history.columns)
        if missing:
            raise ValueError(f"History is missing corner columns: {sorted(missing)}")
        frame = history.copy()
        frame["kickoff"] = pd.to_datetime(frame["kickoff"], utc=True, errors="coerce")
        cutoff = pd.Timestamp(as_of)
        if cutoff.tzinfo is None:
            cutoff = cutoff.tz_localize("UTC")
        frame = frame[
            (frame["kickoff"] < cutoff)
            & frame["home_corners"].notna()
            & frame["away_corners"].notna()
        ].copy()
        max_days = self.config.train_max_days
        if max_days > 0:
            frame = frame[frame["kickoff"] >= cutoff - pd.Timedelta(days=max_days)]
        return frame

    def fit(self, history: pd.DataFrame, as_of: pd.Timestamp) -> "CornerModel":
        frame = self._training_rows(history, as_of)
        if len(frame) < 20:
            raise ValueError(f"Not enough corner samples before {as_of}: {len(frame)}")
        self.as_of = pd.Timestamp(as_of)
        self.n_training = len(frame)
        self.teams = sorted(set(frame["home_team"]) | set(frame["away_team"]))
        counts = {team: 0 for team in self.teams}
        for home, away in zip(frame["home_team"], frame["away_team"]):
            counts[home] += 1
            counts[away] += 1
        self.team_matches = counts

        n = len(self.teams)
        att = {team: i + 1 for i, team in enumerate(self.teams)}
        deff = {team: i + n + 1 for i, team in enumerate(self.teams)}
        n_cols = 1 + 2 * n
        rows: list[np.ndarray] = []
        targets: list[float] = []
        weights: list[float] = []
        half_life = max(self.config.decay_half_life_days, 1.0)
        for row in frame.itertuples(index=False):
            age = max((self.as_of - row.kickoff).total_seconds() / 86400.0, 0.0)
            weight = float(2 ** (-age / half_life))
            if weight < 1e-4:
                continue
            for side, scoring, conceding, corners in (
                ("home", row.home_team, row.away_team, row.home_corners),
                ("away", row.away_team, row.home_team, row.away_corners),
            ):
                x = np.zeros(n_cols)
                x[0] = 1.0 if side == "home" else 0.0
                x[att[scoring]] = 1.0
                x[deff[conceding]] = 1.0
                rows.append(x)
                targets.append(float(corners))
                weights.append(weight)
        for team in self.teams:
            for index in (att[team], deff[team]):
                x = np.zeros(n_cols)
                x[index] = 1.0
                rows.append(x)
                targets.append(4.0)  # weak prior towards roughly league-average corners
                weights.append(self.config.prior_strength_weight)

        X = np.asarray(rows)
        y = np.asarray(targets)
        w = np.asarray(weights)
        poisson = sm.GLM(y, X, family=sm.families.Poisson(), freq_weights=w).fit(maxiter=200)
        mu = np.exp(np.clip(X @ np.asarray(poisson.params), -10, 10))
        numerator = float(np.sum(w * ((y - mu) ** 2 - mu)))
        denominator = float(np.sum(w * mu**2))
        alpha = numerator / denominator if denominator > 0 else 0.2
        self.alpha = float(np.clip(alpha, 0.02, 1.5)) if self.config.corner_alpha is None else float(self.config.corner_alpha)
        try:
            result = sm.GLM(
                y, X, family=sm.families.NegativeBinomial(alpha=self.alpha), freq_weights=w
            ).fit(maxiter=200)
            params = np.asarray(result.params)
            if not np.all(np.isfinite(params)):
                raise RuntimeError("non-finite NB parameters")
        except Exception as exc:
            log.warning("NB corner fit fell back to Poisson parameters: %s", type(exc).__name__)
            params = np.asarray(poisson.params)
        self.home_advantage = float(params[0])
        self.attack = {team: float(params[att[team]]) for team in self.teams}
        self.defense = {team: float(params[deff[team]]) for team in self.teams}
        self.fitted = True
        return self

    def lambdas(self, home_team: str, away_team: str) -> tuple[float, float]:
        mh = np.exp(self.home_advantage + self.attack.get(home_team, 0.0) + self.defense.get(away_team, 0.0))
        ma = np.exp(self.attack.get(away_team, 0.0) + self.defense.get(home_team, 0.0))
        return float(mh), float(ma)

    def can_predict(self, home_team: str, away_team: str) -> bool:
        return self.fitted and all(
            self.team_matches.get(team, 0) >= self.config.min_team_matches
            for team in (home_team, away_team)
        )

    @staticmethod
    def _nb_pmf(mu: float, alpha: float) -> np.ndarray:
        size = 1.0 / alpha
        prob = size / (size + mu)
        return nbinom.pmf(np.arange(MAX_CORNERS + 1), size, prob)

    def predict(self, home_team: str, away_team: str) -> CornerGrid:
        if not self.fitted:
            raise RuntimeError("CornerModel.fit() must be called first")
        mh, ma = self.lambdas(home_team, away_team)
        home = self._nb_pmf(mh, self.alpha)
        away = self._nb_pmf(ma, self.alpha)
        total = np.convolve(home, away)[: MAX_CORNERS + 1]
        for array in (home, away, total):
            value = array.sum()
            if value > 0:
                array /= value
        return CornerGrid(home, away, total, self.alpha)
