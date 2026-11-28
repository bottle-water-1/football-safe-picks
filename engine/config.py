"""Single source of truth for thresholds and runtime configuration.

Values come from environment variables (including a local .env file) with sane
defaults. The `settings` database table can override thresholds at runtime;
`Config.with_overrides()` applies those overrides without mutating the original.
No threshold is hardcoded in the modeling or value code.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, fields, replace
from pathlib import Path
from typing import Any, Mapping

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
PROCESSED_DIR = DATA_DIR / "processed"
SQL_DIR = ROOT / "sql"


def load_env(path: Path | None = None) -> None:
    """Populate os.environ from a .env file without adding a dependency.

    Existing environment variables win; real secrets are never logged.
    """
    path = path or (ROOT / ".env")
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


load_env()


def _env_float(key: str, default: float) -> float:
    try:
        return float(os.getenv(key, str(default)))
    except (TypeError, ValueError):
        return default


def _env_int(key: str, default: int) -> int:
    try:
        return int(os.getenv(key, str(default)))
    except (TypeError, ValueError):
        return default


def _env_list(key: str, default: str) -> list[str]:
    return [part.strip() for part in os.getenv(key, default).split(",") if part.strip()]


def _env_bool(key: str, default: bool) -> bool:
    value = os.getenv(key)
    if value is None or not value.strip():
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Config:
    # Value-bet thresholds (section 6 of the spec).
    min_edge: float = _env_float("MIN_EDGE", 0.03)
    min_ev: float = _env_float("MIN_EV", 0.05)
    min_odds: float = _env_float("MIN_ODDS", 1.5)
    max_odds: float = _env_float("MAX_ODDS", 6.0)
    kelly_fraction: float = _env_float("KELLY_FRACTION", 0.25)
    max_stake_pct: float = _env_float("MAX_STAKE_PCT", 0.02)
    bankroll: float = _env_float("BANKROLL", 1000.0)

    # History and data collection.
    # Include second divisions so promoted clubs have prior history.
    history_leagues: tuple[str, ...] = tuple(
        _env_list("HISTORY_LEAGUES", "E0,E1,SP1,SP2,D1,D2,I1,I2,F1,F2")
    )
    history_seasons: tuple[str, ...] = tuple(
        _env_list("HISTORY_SEASONS", "2019,2020,2021,2022,2023,2024,2025,2026")
    )
    min_team_matches: int = _env_int("MIN_TEAM_MATCHES", 8)
    history_pick_limit: int = _env_int("HISTORY_PICK_LIMIT", 2000)

    # Models.
    decay_half_life_days: float = _env_float("DECAY_HALF_LIFE_DAYS", 365.0)
    train_max_days: float = _env_float("TRAIN_MAX_DAYS", 730.0)
    prior_strength_weight: float = _env_float("PRIOR_STRENGTH_WEIGHT", 2.0)
    max_goals_grid: int = _env_int("MAX_GOALS_GRID", 10)
    goals_lines: tuple[float, ...] = tuple(
        float(x) for x in _env_list("GOALS_LINES", "0.5,1.5,2.5,3.5,4.5")
    )
    corner_lines: tuple[float, ...] = tuple(
        float(x) for x in _env_list("CORNER_LINES", "8.5,9.5,10.5,11.5,12.5")
    )
    team_corner_lines: tuple[float, ...] = tuple(
        float(x) for x in _env_list("TEAM_CORNER_LINES", "3.5,4.5,5.5")
    )
    corner_alpha: float | None = (
        float(os.environ["CORNER_ALPHA"]) if os.getenv("CORNER_ALPHA") else None
    )
    model_version: str = os.getenv("MODEL_VERSION", "poisson-dc-v1")

    # Backtesting.
    backtest_frequency: str = os.getenv("BACKTEST_FREQUENCY", "M")
    holdout_seasons: tuple[str, ...] = tuple(_env_list("HOLDOUT_SEASONS", "2025,2026"))
    margin_removal: str = os.getenv("MARGIN_REMOVAL", "proportional")  # or "shin"

    # Live data quota protection and free-tier scope.
    odds_quota_floor: int = _env_int("ODDS_QUOTA_FLOOR", 2)
    football_quota_floor: int = _env_int("FOOTBALL_QUOTA_FLOOR", 10)
    odds_api_sports: tuple[str, ...] = tuple(
        _env_list(
            "ODDS_API_SPORTS",
            "soccer_epl,soccer_spain_la_liga,soccer_germany_bundesliga,"
            "soccer_italy_serie_a,soccer_france_ligue_one,soccer_uefa_champs_league,"
            "soccer_uefa_europa_league,soccer_uefa_europa_conference_league",
        )
    )
    api_football_leagues: tuple[str, ...] = tuple(
        _env_list(
            "API_FOOTBALL_LEAGUES",
            "E0:39,E1:40,SP1:135,D1:78,I1:90,F1:61,UCL:2",
        )
    )
    api_football_season: str = os.getenv("API_FOOTBALL_SEASON", "")
    live_days_ahead: int = _env_int("LIVE_DAYS_AHEAD", 7)
    live_days_back: int = _env_int("LIVE_DAYS_BACK", 2)

    # Safe Picks (V2). Defaults live here; no threshold is hardcoded elsewhere.
    min_safe_prob: float = _env_float("MIN_SAFE_PROB", 0.80)
    min_fair_odds: float = _env_float("MIN_FAIR_ODDS", 1.12)
    odds_margin_buffer: float = _env_float("ODDS_MARGIN_BUFFER", 1.03)
    picks_per_day: int = _env_int("PICKS_PER_DAY", 3)
    min_picks_per_day: int = _env_int("MIN_PICKS_PER_DAY", 2)
    max_picks_per_day: int = _env_int("MAX_PICKS_PER_DAY", 3)
    require_research: bool = _env_bool("REQUIRE_RESEARCH", True)
    model_weight: float = _env_float("MODEL_WEIGHT", 0.7)
    market_blend_weight: float = _env_float("MARKET_BLEND_WEIGHT", 0.5)
    dispute_gap: float = _env_float("DISPUTE_GAP", 0.12)
    brief_max_matches: int = _env_int("BRIEF_MAX_MATCHES", 6)
    enable_corners: bool = _env_bool("ENABLE_CORNERS", False)
    enable_btts: bool = _env_bool("ENABLE_BTTS", False)
    approval_min_n: int = _env_int("APPROVAL_MIN_N", 300)
    approval_max_gap: float = _env_float("APPROVAL_MAX_GAP", 0.03)
    form_matches: int = _env_int("FORM_MATCHES", 6)
    h2h_matches: int = _env_int("H2H_MATCHES", 8)
    max_research_adjustment: float = _env_float("MAX_RESEARCH_ADJUSTMENT", 0.20)
    adj_attacker_high: float = _env_float("ADJ_ATTACKER_HIGH", 0.90)
    adj_attacker_medium: float = _env_float("ADJ_ATTACKER_MEDIUM", 0.95)
    adj_defender_high: float = _env_float("ADJ_DEFENDER_HIGH", 1.08)
    adj_goalkeeper_high: float = _env_float("ADJ_GOALKEEPER_HIGH", 1.10)
    importance_points: int = _env_int("IMPORTANCE_POINTS", 6)
    late_season_matchday: int = _env_int("LATE_SEASON_MATCHDAY", 30)
    european_spots: int = _env_int("EUROPEAN_SPOTS", 4)
    relegation_spots: int = _env_int("RELEGATION_SPOTS", 3)
    congestion_days: int = _env_int("CONGESTION_DAYS", 3)
    profile_goal_lines: tuple[float, ...] = tuple(
        float(x) for x in _env_list("PROFILE_GOAL_LINES", "1.5,2.5,3.5")
    )
    high_scoring_goals: int = _env_int("HIGH_SCORING_GOALS", 4)
    referee_bias_min_n: int = _env_int("REFEREE_BIAS_MIN_N", 30)

    # Safe-market probabilities and calibration (Phase 2).
    safe_markets: tuple[str, ...] = tuple(
        _env_list("SAFE_MARKETS", "singles,double_chance,dnb,totals,team_goals")
    )
    safe_goals_lines: tuple[float, ...] = tuple(
        float(x) for x in _env_list("SAFE_GOALS_LINES", "1.5,2.5")
    )
    safe_team_goals_lines: tuple[float, ...] = tuple(
        float(x) for x in _env_list("SAFE_TEAM_GOALS_LINES", "0.5")
    )
    base_rate_shrink: float = _env_float("BASE_RATE_SHRINK", 0.30)
    calibration_method: str = os.getenv("CALIBRATION_METHOD", "isotonic")
    calibration_min_n: int = _env_int("CALIBRATION_MIN_N", 30)
    calibration_y_min: float = _env_float("CALIBRATION_Y_MIN", 0.01)
    calibration_y_max: float = _env_float("CALIBRATION_Y_MAX", 0.99)
    calibration_oos_splits: tuple[str, ...] = tuple(
        _env_list("CALIBRATION_OOS_SPLITS", "validation,walk_forward")
    )
    calibration_bucket_edges: tuple[float, ...] = tuple(
        float(x) for x in _env_list("CALIBRATION_BUCKET_EDGES", "0.70,0.75,0.80,0.85,0.90,1.00")
    )
    safe_backtest_frequency: str = os.getenv("SAFE_BACKTEST_FREQUENCY", "YS")

    # Safety scoring and daily simulation (Phase 3); reused by the picker later.
    min_pick_sample_size: int = _env_int("MIN_PICK_SAMPLE_SIZE", 20)
    safety_sample_min_n: int = _env_int("SAFETY_SAMPLE_MIN_N", 40)
    safety_sample_penalty: float = _env_float("SAFETY_SAMPLE_PENALTY", 0.08)
    safety_dispute_penalty: float = _env_float("SAFETY_DISPUTE_PENALTY", 0.05)
    safety_research_penalty: float = _env_float("SAFETY_RESEARCH_PENALTY", 0.10)
    safety_volatility_penalty: float = _env_float("SAFETY_VOLATILITY_PENALTY", 0.02)
    volatility_high_scoring_rate: float = _env_float("VOLATILITY_HIGH_SCORING_RATE", 0.50)
    diversity_score_tolerance: float = _env_float("DIVERSITY_SCORE_TOLERANCE", 0.01)

    # Research notes (Phase 4); every multiplier and penalty is configurable.
    adj_rotation_likely: float = _env_float("ADJ_ROTATION_LIKELY", 0.95)
    research_penalty_rotation: float = _env_float("RESEARCH_PENALTY_ROTATION", 0.03)
    research_penalty_unconfirmed_lineup: float = _env_float(
        "RESEARCH_PENALTY_UNCONFIRMED_LINEUP", 0.01
    )
    research_penalty_low_confidence: float = _env_float(
        "RESEARCH_PENALTY_LOW_CONFIDENCE", 0.04
    )
    research_penalty_medium_confidence: float = _env_float(
        "RESEARCH_PENALTY_MEDIUM_CONFIDENCE", 0.01
    )
    max_research_penalty: float = _env_float("MAX_RESEARCH_PENALTY", 0.10)

    # Service configuration.
    database_url: str = os.getenv("DATABASE_URL", "")
    supabase_url: str = os.getenv("SUPABASE_URL", "")
    api_football_key: str = os.getenv("API_FOOTBALL_KEY", "")
    odds_api_key: str = os.getenv("ODDS_API_KEY", "")
    odds_api_regions: str = os.getenv("ODDS_API_REGIONS", "uk")
    odds_api_markets: str = os.getenv("ODDS_API_MARKETS", "h2h,totals,btts,corners")
    log_level: str = os.getenv("LOG_LEVEL", "INFO")

    # Security: env-only, never returned by /settings or exposed to the browser.
    api_access_key: str = os.getenv("API_ACCESS_KEY", "")
    cors_origins: tuple[str, ...] = tuple(
        _env_list("CORS_ORIGINS", "http://localhost:3000")
    )
    environment: str = os.getenv("ENVIRONMENT", "development")

    def with_overrides(self, overrides: Mapping[str, Any]) -> "Config":
        """Return a copy with validated overrides from the settings table."""
        valid = {f.name for f in fields(self)}
        clean: dict[str, Any] = {}
        for key, value in overrides.items():
            # Secrets must stay env-only: never let a DB row rewrite them.
            if key not in valid or key == "api_access_key":
                continue
            current = getattr(self, key)
            try:
                if isinstance(current, bool):
                    clean[key] = str(value).lower() in {"1", "true", "yes", "on"}
                elif isinstance(current, float):
                    clean[key] = float(value)
                elif isinstance(current, int):
                    clean[key] = int(value)
                elif isinstance(current, tuple):
                    clean[key] = tuple(
                        part.strip() for part in str(value).split(",") if part.strip()
                    )
                else:
                    clean[key] = str(value)
            except (TypeError, ValueError):
                continue
        return replace(self, **clean)

    def as_settings_dict(self) -> dict[str, str]:
        names = [
            # V1 value-finder settings (kept under Advanced).
            "min_edge", "min_ev", "min_odds", "max_odds", "kelly_fraction",
            "max_stake_pct", "bankroll", "decay_half_life_days", "min_team_matches",
            # V2 Safe Picks thresholds, weights and penalties.
            "min_safe_prob", "min_fair_odds", "odds_margin_buffer", "picks_per_day",
            "min_picks_per_day", "max_picks_per_day", "require_research",
            "model_weight", "market_blend_weight", "dispute_gap", "brief_max_matches",
            "enable_corners", "enable_btts", "approval_min_n", "approval_max_gap",
            "form_matches", "h2h_matches", "max_research_adjustment",
            "adj_attacker_high", "adj_attacker_medium", "adj_defender_high",
            "adj_goalkeeper_high", "safety_sample_penalty", "safety_dispute_penalty",
            "safety_research_penalty", "safety_volatility_penalty",
            "research_penalty_rotation", "research_penalty_unconfirmed_lineup",
            "research_penalty_low_confidence", "research_penalty_medium_confidence",
            "max_research_penalty",
        ]
        # Keep whole-number settings friendly in the UI and on round-trips:
        # a bankroll of 2000 should not come back as "2000.0".
        return {
            name: f"{getattr(self, name):g}" if isinstance(getattr(self, name), float)
            else str(getattr(self, name))
            for name in names
        }


CONFIG = Config()
