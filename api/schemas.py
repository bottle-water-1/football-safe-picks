"""Response/request schemas for the read-only owner API."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict


class Flexible(BaseModel):
    model_config = ConfigDict(extra="allow")


class HealthOut(Flexible):
    status: str
    source: str
    generated_at: str | None = None


class PredictionOut(Flexible):
    market: str
    selection: str
    line: float = 0.0
    model_prob: float
    model_version: str = ""


class OddsOut(Flexible):
    bookmaker: str
    market: str
    selection: str
    line: float = 0.0
    odds: float
    is_closing: bool = False


class FixtureOut(Flexible):
    id: str | int
    league: str = ""
    season: str = ""
    kickoff: str
    home_team: str
    away_team: str
    status: str = "scheduled"
    home_goals: int | None = None
    away_goals: int | None = None
    home_corners: int | None = None
    away_corners: int | None = None
    predictions: list[dict[str, Any]] = []
    odds: list[dict[str, Any]] = []


class ValueBetOut(Flexible):
    id: str | int | None = None
    match_id: str | int
    market: str
    selection: str
    line: float = 0.0
    bookmaker: str = ""
    odds: float
    model_prob: float
    market_prob: float
    edge: float
    ev: float
    suggested_stake_pct: float
    match: dict[str, Any] | None = None


class HistoryPickOut(Flexible):
    id: str | int | None = None
    match_id: str | int
    market: str
    selection: str
    line: float = 0.0
    bookmaker: str = ""
    odds: float
    model_prob: float
    market_prob: float
    edge: float = 0.0
    ev: float = 0.0
    stake_pct: float = 0.0
    won: bool
    closing_odds: float | None = None
    kickoff: str | None = None
    league: str = ""
    season: str = ""
    home_team: str = ""
    away_team: str = ""
    home_goals: float | None = None
    away_goals: float | None = None
    score: str = ""
    split: str = "validation"
    simulated: bool = True


class MarketStatusOut(Flexible):
    market: str
    status: str
    brier: float | None = None
    log_loss: float | None = None
    roi: float | None = None
    n_bets: int | None = None
    detail: str | None = None


class PaperBetIn(Flexible):
    match_id: str | int
    market: str
    selection: str
    line: float = 0.0
    odds: float
    value_bet_id: str | int | None = None
    stake: float | None = None
    stake_pct: float | None = None
    league: str | None = None


class PaperBetOut(Flexible):
    id: str | int
    match_id: str | int
    market: str
    selection: str
    line: float = 0.0
    odds: float
    stake: float
    result: str = "pending"
    profit: float | None = None
    closing_odds: float | None = None
    placed_at: str | None = None
    match: dict[str, Any] | None = None


class PerformanceOut(Flexible):
    bankroll: float
    current_bankroll: float
    total_staked: float
    profit: float
    roi: float | None = None
    hit_rate: float | None = None
    n_bets: int
    clv: float | None = None
    bankroll_curve: list[float]
    by_market: dict[str, Any]
    by_league: dict[str, Any]


class SettingsOut(Flexible):
    settings: dict[str, str]
    source: str
