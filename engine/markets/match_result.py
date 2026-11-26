"""1X2 market: home / draw / away from the shared score grid."""

from __future__ import annotations

from engine.markets.base import register
from engine.markets.goals_common import GoalFamilyModule


@register
class MatchResultModule(GoalFamilyModule):
    name = "match_result"

    def predict(self, fixture: dict) -> dict[str, float]:
        return self._grid(fixture).outcomes()

    def selections(self) -> list[str]:
        return ["home", "draw", "away"]
