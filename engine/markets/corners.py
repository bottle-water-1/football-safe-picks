"""Corners plug-in: match totals and team totals from a Negative Binomial grid."""

from __future__ import annotations

import pandas as pd

from engine.config import Config
from engine.logging_config import get_logger
from engine.markets.base import MarketModule, register
from engine.models.corner_model import CornerModel

log = get_logger(__name__)


@register
class CornersModule(MarketModule):
    # 'ou_corners' matches the market name used in sql/schema.sql and odds data.
    name = "ou_corners"

    def __init__(self, config: Config | None = None, model: CornerModel | None = None) -> None:
        super().__init__(config)
        self.model = model or CornerModel(self.config)

    def fit(self, history_df: pd.DataFrame, as_of: pd.Timestamp | None = None) -> None:
        if as_of is None:
            kickoff = pd.to_datetime(history_df["kickoff"], utc=True, errors="coerce")
            as_of = kickoff.max()
        if self.model.fitted and self.model.as_of == pd.Timestamp(as_of):
            self.fitted = True
            return
        try:
            self.model.fit(history_df, as_of)
            self.fitted = True
        except (ValueError, RuntimeError) as exc:
            log.warning("Corners model not fitted: %s", exc)
            self.fitted = False

    def predict(self, fixture: dict) -> dict[str, float]:
        grid = self.model.predict(str(fixture["home_team"]), str(fixture["away_team"]))
        result: dict[str, float] = {}
        for line in self.config.corner_lines:
            result.update(grid.over_under(line))
        for line in self.config.team_corner_lines:
            result.update(grid.team_over_under("home", line))
            result.update(grid.team_over_under("away", line))
        return result

    def selections(self) -> list[str]:
        result = [
            f"{direction}_{line:g}"
            for line in self.config.corner_lines
            for direction in ("over", "under")
        ]
        for line in self.config.team_corner_lines:
            for side in ("home", "away"):
                result.extend([f"{side}_over_{line:g}", f"{side}_under_{line:g}"])
        return result

    def can_predict(self, fixture: dict) -> bool:
        return super().can_predict(fixture) and self.model.can_predict(
            str(fixture["home_team"]), str(fixture["away_team"])
        )
