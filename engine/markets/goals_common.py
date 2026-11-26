"""Shared goal-model plumbing for the 1X2, goals and BTTS plug-ins."""

from __future__ import annotations

import pandas as pd

from engine.config import Config
from engine.logging_config import get_logger
from engine.markets.base import MarketModule
from engine.models.goal_model import GoalModel

log = get_logger(__name__)


class GoalFamilyModule(MarketModule):
    """A market whose probabilities come from one Dixon-Coles score grid."""

    def __init__(self, config: Config | None = None, model: GoalModel | None = None) -> None:
        super().__init__(config)
        self.model = model or GoalModel(self.config)

    def fit(self, history_df: pd.DataFrame, as_of: pd.Timestamp | None = None) -> None:
        if as_of is None:
            kickoff = pd.to_datetime(history_df["kickoff"], utc=True, errors="coerce")
            as_of = kickoff.max()
            if pd.isna(as_of):
                raise ValueError("No usable kickoff timestamps in history")
        # Several modules may share one model; only fit it once per cutoff.
        if self.model.fitted and self.model.as_of == pd.Timestamp(as_of):
            self.fitted = True
            return
        self.model.fit(history_df, as_of)
        self.fitted = True

    def can_predict(self, fixture: dict) -> bool:
        return super().can_predict(fixture) and self.model.can_predict(
            str(fixture["home_team"]), str(fixture["away_team"])
        )

    def _grid(self, fixture: dict):
        return self.model.predict(str(fixture["home_team"]), str(fixture["away_team"]))
