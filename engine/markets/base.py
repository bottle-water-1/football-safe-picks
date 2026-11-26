"""Plug-in interface for markets (section 4 of the spec).

New markets (cards, fouls, shots) only need to implement this interface and be
registered; run_daily.py and backtest.py loop over the registry.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Callable

import pandas as pd

from engine.config import CONFIG, Config

Fixtures = dict[str, Any]


class MarketModule(ABC):
    name: str

    def __init__(self, config: Config | None = None) -> None:
        self.config = config or CONFIG
        self.fitted = False

    @abstractmethod
    def fit(self, history_df: pd.DataFrame, as_of: pd.Timestamp | None = None) -> None:
        """Train using only information available strictly before ``as_of``."""

    @abstractmethod
    def predict(self, fixture: Fixtures) -> dict[str, float]:
        """Return {selection: probability} for one fixture."""

    @abstractmethod
    def selections(self) -> list[str]:
        """Selections this module can produce."""

    def can_predict(self, fixture: Fixtures) -> bool:
        return self.fitted


_REGISTRY: dict[str, Callable[..., MarketModule]] = {}


def register(factory: Callable[..., MarketModule]) -> Callable[..., MarketModule]:
    _REGISTRY[factory.name] = factory  # type: ignore[attr-defined]
    return factory


def registered_factories() -> dict[str, Callable[..., MarketModule]]:
    return dict(_REGISTRY)


def build_module(name: str, config: Config | None = None) -> MarketModule:
    if name not in _REGISTRY:
        raise KeyError(f"Unknown market module: {name}. Registered: {sorted(_REGISTRY)}")
    return _REGISTRY[name](config)
