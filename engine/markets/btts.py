"""Both teams to score market from the shared score grid."""

from __future__ import annotations

from engine.markets.base import register
from engine.markets.goals_common import GoalFamilyModule


@register
class BTTSModule(GoalFamilyModule):
    name = "btts"

    def predict(self, fixture: dict) -> dict[str, float]:
        return self._grid(fixture).btts()

    def selections(self) -> list[str]:
        return ["yes", "no"]
