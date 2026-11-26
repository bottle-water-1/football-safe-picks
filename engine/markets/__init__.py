"""Market plug-ins. Importing this package registers every available module."""

from engine.markets.base import MarketModule, build_module, register, registered_factories
from engine.markets import btts, corners, goals, match_result  # noqa: F401,E402

GOAL_FAMILY = ("match_result", "goals", "btts")

__all__ = [
    "MarketModule", "build_module", "register", "registered_factories", "GOAL_FAMILY",
]
