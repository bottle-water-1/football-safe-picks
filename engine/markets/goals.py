"""Goals over/under market (lines 0.5 to 4.5 by default)."""

from __future__ import annotations

from engine.markets.base import register
from engine.markets.goals_common import GoalFamilyModule


@register
class GoalsModule(GoalFamilyModule):
    name = "goals"

    def predict(self, fixture: dict) -> dict[str, float]:
        grid = self._grid(fixture)
        result: dict[str, float] = {}
        for line in self.config.goals_lines:
            result.update(grid.over_under(line))
        return result

    def selections(self) -> list[str]:
        return [
            f"{direction}_{line}"
            for line in self.config.goals_lines
            for direction in ("over", "under")
        ]
