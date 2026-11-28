"""Daily orchestration: fetch -> fit -> predict -> value bets -> Safe Picks -> settle.

Run locally with ``python -m engine.run_daily --dry-run`` (no live API calls)
or from GitHub Actions with live keys. Provisional Safe Picks are stored in the
tracker and past picks are settled from real results. Supabase is used when its
schema is applied; otherwise the API reads the JSON files written here.
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterable, Mapping, Sequence

import pandas as pd

from api import repository
from engine import safe_service
from engine.backtest import GOAL_MODULES, MODULE_TO_MARKET, load_history_locally
from engine.config import CONFIG, PROCESSED_DIR, Config
from engine.data.fetch_fixtures import fetch_live_fixtures, load_cached_fixtures
from engine.data.fetch_odds import (
    closing_odds_map,
    fetch_live_odds,
    fixtures_from_events,
    load_cached_odds,
    request_odds_events,
)
from engine.data.clean import normalize_key
from engine.data.import_history import LEAGUE_INFO, import_history
from engine.db import db, is_available
from engine.logging_config import get_logger
from engine.markets import registered_factories
from engine.models.corner_model import CornerModel
from engine.models.goal_model import GoalModel
from engine.paper import settle_paper_bet
from engine.safe_backtest import selection_outcome
from engine.value import OddsQuote, find_value_bets

log = get_logger(__name__)

SNAPSHOT_PATH = PROCESSED_DIR / "snapshot.json"
MARKET_STATUS_PATH = PROCESSED_DIR / "market_status.json"


# ---- snapshot helpers -----------------------------------------------------
def empty_snapshot() -> dict[str, Any]:
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": "empty",
        "matches": [], "predictions": [], "odds": [], "value_bets": [],
        "market_status": {}, "paper_bets": [], "settings": {},
        "safe_picks_run": {},
    }


def load_snapshot(path: Path | None = None) -> dict[str, Any]:
    path = Path(path or SNAPSHOT_PATH)
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except (OSError, ValueError) as exc:
            log.warning("Snapshot unreadable: %s", type(exc).__name__)
    return empty_snapshot()


def save_snapshot(snapshot: Mapping[str, Any], path: Path | None = None) -> Path:
    path = Path(path or SNAPSHOT_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = dict(snapshot)
    payload.setdefault("generated_at", datetime.now(timezone.utc).isoformat())
    path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    log.info("Wrote %s (%d matches, %d value bets)", path, len(payload.get("matches", [])), len(payload.get("value_bets", [])))
    return path


def runtime_config(snapshot: Mapping[str, Any]) -> Config:
    return CONFIG.with_overrides(snapshot.get("settings") or {})


def _load_status_rows() -> dict[str, dict[str, Any]]:
    """Full market verdict rows, including calibration detail for the UI."""
    if not MARKET_STATUS_PATH.exists():
        log.warning("No market status file; all markets will be treated as experimental")
        return {}
    try:
        data = json.loads(MARKET_STATUS_PATH.read_text(encoding="utf-8"))
        return {
            str(market): dict(row) if isinstance(row, dict) else {"status": str(row)}
            for market, row in data.items()
        }
    except (OSError, ValueError) as exc:
        log.warning("Market status unreadable: %s", type(exc).__name__)
        return {}


def _load_statuses() -> dict[str, str]:
    return {
        market: str(row.get("status", "experimental"))
        for market, row in _load_status_rows().items()
    }


def _load_history() -> tuple[pd.DataFrame, pd.DataFrame]:
    matches, odds = load_history_locally()
    if matches.empty:
        stats = import_history()
        log.info("History storage: %s", stats.get("storage"))
        matches, odds = load_history_locally()
    return matches, odds


# ---- fixtures and historical demo ----------------------------------------
def _timestamp(value: Any) -> pd.Timestamp | None:
    try:
        stamp = pd.Timestamp(value)
        return stamp.tz_localize("UTC") if stamp.tzinfo is None else stamp.tz_convert("UTC")
    except (TypeError, ValueError):
        return None


def demo_fixtures(history: pd.DataFrame, odds: pd.DataFrame) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Use the latest real CSV date when no live fixtures/keys are available.

    This is clearly labelled as a historical demo; it never pretends to be a
    future fixture. It exists so the whole app can be verified offline.
    """
    frame = history.copy()
    frame["kickoff_dt"] = frame["kickoff"].map(_timestamp)
    frame = frame.dropna(subset=["kickoff_dt"])
    if frame.empty:
        return [], []
    latest_day = frame["kickoff_dt"].map(lambda value: value.date()).max()
    day_rows = frame[frame["kickoff_dt"].map(lambda value: value.date()) == latest_day].copy()
    fixtures: list[dict[str, Any]] = []
    for row in day_rows.itertuples(index=False):
        fixtures.append({
            "id": str(row.match_key), "match_key": row.match_key,
            "league": row.league_code, "season": row.season,
            "kickoff": row.kickoff_dt.isoformat(), "home_team": row.home_team,
            "away_team": row.away_team, "status": "scheduled",
            "home_goals": None, "away_goals": None,
            "home_corners": None, "away_corners": None,
        })
    wanted = {str(row.match_key) for row in day_rows.itertuples(index=False)}
    quotes: list[dict[str, Any]] = []
    if not odds.empty:
        selected = odds[odds["match_key"].astype(str).isin(wanted)]
        for row in selected.itertuples(index=False):
            quotes.append({
                "match_id": str(row.match_key), "bookmaker": str(row.bookmaker),
                "market": str(row.market), "selection": str(row.selection),
                "line": float(row.line) if pd.notna(row.line) else 0.0,
                "odds": float(row.odds), "is_closing": bool(row.is_closing),
            })
    return fixtures, quotes


def _future_fixtures(fixtures: Iterable[Mapping[str, Any]], now: pd.Timestamp) -> list[dict[str, Any]]:
    result = []
    for fixture in fixtures:
        status = str(fixture.get("status") or "scheduled")
        if status in {"finished", "postponed", "cancelled"}:
            continue
        kickoff = _timestamp(fixture.get("kickoff"))
        if kickoff is not None and kickoff >= now - pd.Timedelta(hours=1):
            result.append(dict(fixture))
    return result


# ---- fitting and prediction ----------------------------------------------
def fit_modules(
    history: pd.DataFrame, as_of: pd.Timestamp, config: Config
) -> tuple[dict[str, Any], GoalModel | None, CornerModel | None]:
    modules: dict[str, Any] = {}
    try:
        goal_model = GoalModel(config).fit(history, as_of)
    except (ValueError, RuntimeError) as exc:
        log.warning("Goal model not fitted: %s", exc)
        goal_model = None
    corner_model = CornerModel(config)
    try:
        corner_model.fit(history, as_of)
    except (ValueError, RuntimeError) as exc:
        log.warning("Corners model not fitted: %s", exc)
        corner_model = None

    for name, factory in registered_factories().items():
        try:
            if name in GOAL_MODULES and goal_model is not None:
                module = factory(config, model=goal_model)
            elif name == "ou_corners" and corner_model is not None:
                module = factory(config, model=corner_model)
            else:
                module = factory(config)
            module.fit(history, as_of)
            if module.fitted:
                modules[name] = module
        except (ValueError, RuntimeError, TypeError) as exc:
            log.warning("Module %s unavailable: %s", name, exc)
    return modules, goal_model, corner_model


def predict_fixtures(
    fixtures: Sequence[dict[str, Any]],
    history: pd.DataFrame,
    config: Config,
    statuses: Mapping[str, str],
) -> tuple[list[dict[str, Any]], dict[Any, dict[str, dict[str, float]]]]:
    """Produce model probabilities for every fixture with enough history."""
    kickoffs = [_timestamp(f.get("kickoff")) for f in fixtures]
    kickoffs = [value for value in kickoffs if value is not None]
    if not fixtures or not kickoffs:
        return [], {}
    as_of = min(kickoffs)
    modules, goal_model, corner_model = fit_modules(history, as_of, config)
    rows: list[dict[str, Any]] = []
    by_match: dict[Any, dict[str, dict[str, float]]] = {}
    for fixture in fixtures:
        per_match: dict[str, dict[str, float]] = {}
        for name, module in modules.items():
            if not module.can_predict(fixture):
                continue
            try:
                probabilities = module.predict(fixture)
            except Exception as exc:
                log.warning("Prediction failed for %s / %s: %s", fixture.get("id"), name, type(exc).__name__)
                continue
            market = MODULE_TO_MARKET.get(name, name)
            if not probabilities:
                continue
            per_match[market] = probabilities
            status = str(statuses.get(market, "experimental"))
            for selection, probability in probabilities.items():
                rows.append({
                    "match_id": fixture.get("id"), "market": market, "selection": selection,
                    "line": _line_from_selection(selection), "model_prob": float(probability),
                    "model_version": config.model_version, "status": status,
                })
        if per_match:
            by_match[fixture.get("id")] = per_match
        if goal_model is not None and goal_model.can_predict(
            str(fixture.get("home_team")), str(fixture.get("away_team"))
        ):
            home, away = goal_model.lambdas(str(fixture["home_team"]), str(fixture["away_team"]))
            fixture["expected_home_goals"] = round(home, 2)
            fixture["expected_away_goals"] = round(away, 2)
        if corner_model is not None and corner_model.can_predict(
            str(fixture.get("home_team")), str(fixture.get("away_team"))
        ):
            home_corners, away_corners = corner_model.lambdas(
                str(fixture["home_team"]), str(fixture["away_team"])
            )
            fixture["expected_home_corners"] = round(home_corners, 2)
            fixture["expected_away_corners"] = round(away_corners, 2)
    return rows, by_match


def _line_from_selection(selection: str) -> float:
    parts = selection.rsplit("_", 1)
    if len(parts) == 2:
        try:
            return float(parts[1])
        except ValueError:
            return 0.0
    return 0.0


def quotes_from_dicts(rows: Iterable[Mapping[str, Any]]) -> list[OddsQuote]:
    return [
        OddsQuote(
            match_id=row["match_id"], bookmaker=str(row.get("bookmaker") or "unknown"),
            market=str(row.get("market")), selection=str(row.get("selection")),
            odds=float(row["odds"]), line=float(row.get("line") or 0),
            is_closing=bool(row.get("is_closing")),
        )
        for row in rows
        if row.get("odds")
    ]


# ---- settlement -----------------------------------------------------------
def settle_pending_bets(
    snapshot: dict[str, Any],
    fixtures: Iterable[Mapping[str, Any]],
    history: pd.DataFrame,
    odds: Iterable[Mapping[str, Any]],
) -> int:
    matches: dict[str, dict[str, Any]] = {
        str(f.get("id")): dict(f) for f in fixtures
    }
    if not history.empty:
        for row in history.itertuples(index=False):
            matches.setdefault(str(row.match_key), {
                "id": str(row.match_key), "status": "finished",
                "home_goals": row.home_goals, "away_goals": row.away_goals,
                "home_corners": row.home_corners, "away_corners": row.away_corners,
            })
    closes = closing_odds_map(odds)
    settled = 0
    for bet in snapshot.get("paper_bets", []):
        if str(bet.get("result") or "pending") != "pending":
            continue
        match = matches.get(str(bet.get("match_id")))
        if not match:
            continue
        updated = settle_paper_bet(bet, match)
        if updated.get("result") == "pending":
            continue
        key = (
            bet.get("match_id"), str(bet.get("market")), str(bet.get("selection")),
            float(bet.get("line") or 0),
        )
        if key in closes:
            updated["closing_odds"] = closes[key]
        bet.update(updated)
        settled += 1
        if is_available() and str(bet.get("id") or "").isdigit():
            try:
                db().update("paper_bets", {"id": int(bet["id"])}, {
                    "result": updated["result"], "profit": updated.get("profit"),
                    "closing_odds": updated.get("closing_odds"),
                })
            except Exception as exc:
                log.warning("Could not sync settled paper bet: %s", type(exc).__name__)
    if settled:
        log.info("Auto-settled %d paper bets", settled)
    return settled


# ---- Safe Picks automation -------------------------------------------------
def _safe_actual(row: Any) -> SimpleNamespace | None:
    """Only a finished result with both goal counts can settle a pick."""
    try:
        home = int(row.home_goals)
        away = int(row.away_goals)
    except (AttributeError, TypeError, ValueError):
        return None
    return SimpleNamespace(home_goals=home, away_goals=away)


def _safe_result_lookup(
    fixtures: Iterable[Mapping[str, Any]], history: pd.DataFrame
) -> tuple[dict[str, SimpleNamespace], dict[tuple[str, str, str], SimpleNamespace]]:
    by_id: dict[str, SimpleNamespace] = {}
    by_identity: dict[tuple[str, str, str], SimpleNamespace] = {}

    def add(row: Any, fallback_id: Any = None) -> None:
        actual = _safe_actual(row)
        if actual is None:
            return
        match_id = str(fallback_id or getattr(row, "id", None) or getattr(row, "get", lambda _: None)("id") or "")
        if match_id and match_id != "None":
            by_id.setdefault(match_id, actual)
        home = normalize_key(getattr(row, "home_team", None) or getattr(row, "get", lambda _: None)("home_team") or "")
        away = normalize_key(getattr(row, "away_team", None) or getattr(row, "get", lambda _: None)("away_team") or "")
        kickoff = _timestamp(getattr(row, "kickoff", None) or getattr(row, "get", lambda _: None)("kickoff"))
        if home and away and kickoff is not None:
            by_identity.setdefault((home, away, kickoff.date().isoformat()), actual)

    for fixture in fixtures:
        add(fixture)
    if not history.empty:
        for row in history.itertuples(index=False):
            add(row, str(row.match_key))
    return by_id, by_identity


def settle_pending_safe_picks(
    snapshot: Mapping[str, Any],
    fixtures: Iterable[Mapping[str, Any]],
    history: pd.DataFrame,
    now: pd.Timestamp | None = None,
) -> int:
    """Settle past picks from real results; the manual endpoint stays available."""
    by_id, by_identity = _safe_result_lookup(fixtures, history)
    cutoff = now or pd.Timestamp.now(tz="UTC")
    settled = 0
    for row in repository.load_safe_picks()["picks"]:
        if str(row.get("result") or "pending") != "pending":
            continue
        match = row.get("match") or {}
        kickoff = _timestamp(match.get("kickoff"))
        if kickoff is None or kickoff >= cutoff:
            continue
        identity = (
            normalize_key(match.get("home") or ""),
            normalize_key(match.get("away") or ""),
            kickoff.date().isoformat(),
        )
        actual = by_id.get(str(row.get("match_id") or match.get("match_id") or ""))
        if actual is None:
            actual = by_identity.get(identity)
        if actual is None:
            continue
        outcome = selection_outcome(str(row.get("selection") or ""), actual)
        result = "won" if outcome is True else ("lost" if outcome is False else "void")
        updated = repository.update_safe_pick(str(row.get("id")), {
            "result": result,
            "score": f"{actual.home_goals}-{actual.away_goals}",
            "settled_at": datetime.now(timezone.utc).isoformat(),
            "settled_by": "results",
        })
        if updated is not None:
            settled += 1
    if settled:
        log.info("Auto-settled %d Safe Picks from results", settled)
    return settled


def store_daily_safe_picks(
    snapshot: dict[str, Any], config: Config, history: pd.DataFrame
) -> dict[str, Any]:
    """Build and store today's provisional picks, then settle older picks."""
    date = safe_service.snapshot_date(snapshot)
    daily = safe_service.build_daily(date, snapshot, config)
    rows = safe_service.rows_from_daily(daily)
    meta = {
        "snapshot_generated_at": snapshot.get("generated_at"),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": snapshot.get("source"),
        "picks": len(rows),
        "combined_probability": daily.combined_probability,
        "reality_check": dict(daily.reality_check),
        "message": daily.message,
    }
    stored = repository.upsert_safe_picks(daily.date, rows, meta)
    settled = settle_pending_safe_picks(
        snapshot, snapshot.get("matches", []), history
    )
    summary = {
        "date": daily.date,
        "stored": len(stored),
        "settled": settled,
        "source": snapshot.get("source"),
    }
    log.info(
        "Safe Picks %s: %d stored, %d settled from results",
        daily.date, len(stored), settled,
    )
    return summary


# ---- Supabase persistence (optional) --------------------------------------
def _db_match_ids(fixtures: Iterable[Mapping[str, Any]], config: Config) -> dict[str, int]:
    client = db(config)
    fixtures = list(fixtures)
    teams = {str(row["name"]): int(row["id"]) for row in client.select("teams", "id,name")}
    leagues = {str(row["code"]): int(row["id"]) for row in client.select("leagues", "id,code")}

    # Live feeds can include competitions outside the historical CSVs (e.g. UCL).
    # Create their league/team rows so those fixtures can still be persisted.
    unknown_leagues = sorted({
        str(fixture["league"]) for fixture in fixtures
        if fixture.get("league") and str(fixture["league"]) not in leagues
    })
    if unknown_leagues:
        client.insert(
            "leagues",
            [
                {"code": code, "name": LEAGUE_INFO.get(code, (code, None))[0],
                 "country": LEAGUE_INFO.get(code, (None, None))[1]}
                for code in unknown_leagues
            ],
            upsert=True, on_conflict="code",
        )
        leagues = {str(row["code"]): int(row["id"]) for row in client.select("leagues", "id,code")}

    unknown_teams = sorted({
        (str(name), leagues[str(fixture["league"])])
        for fixture in fixtures if fixture.get("league")
        for name in (fixture.get("home_team"), fixture.get("away_team"))
        if name and str(name) not in teams
    })
    if unknown_teams:
        client.insert(
            "teams",
            [{"name": name, "league_id": league_id} for name, league_id in unknown_teams],
            upsert=True, on_conflict="name,league_id",
        )
        teams = {str(row["name"]): int(row["id"]) for row in client.select("teams", "id,name")}

    existing = client.select("matches", "id,league_id,kickoff,home_team_id,away_team_id")
    keys = {
        (int(row["league_id"]), str(row["kickoff"]), int(row["home_team_id"]), int(row["away_team_id"])): int(row["id"])
        for row in existing
    }
    mapping: dict[str, int] = {}
    for fixture in fixtures:
        league_id = leagues.get(str(fixture.get("league") or ""))
        home_id = teams.get(str(fixture.get("home_team") or ""))
        away_id = teams.get(str(fixture.get("away_team") or ""))
        if not league_id or not home_id or not away_id:
            continue
        kickoff = _timestamp(fixture.get("kickoff"))
        if kickoff is None:
            continue
        natural = (league_id, kickoff.tz_convert("UTC").isoformat(), home_id, away_id)
        match_id = keys.get(natural)
        if match_id is None:
            inserted = client.insert("matches", [{
                "league_id": league_id, "season": str(fixture.get("season") or ""),
                "kickoff": natural[1], "home_team_id": home_id, "away_team_id": away_id,
                "status": str(fixture.get("status") or "scheduled"),
                "home_goals": fixture.get("home_goals"), "away_goals": fixture.get("away_goals"),
                "home_corners": fixture.get("home_corners"), "away_corners": fixture.get("away_corners"),
                "api_football_id": fixture.get("api_football_id"),
            }], upsert=True, on_conflict="league_id,kickoff,home_team_id,away_team_id", returning=True)
            if inserted:
                match_id = int(inserted[0]["id"])
                keys[natural] = match_id
        if match_id is not None:
            mapping[str(fixture.get("id"))] = match_id
    return mapping


def persist_snapshot(snapshot: Mapping[str, Any], config: Config) -> bool:
    """Mirror the snapshot into Supabase when its schema exists."""
    if not is_available(config):
        return False
    try:
        client = db(config)
        mapping = _db_match_ids(snapshot.get("matches", []), config)
        odds_rows = [
            {
                "match_id": mapping[str(row["match_id"])], "bookmaker": str(row.get("bookmaker") or "unknown"),
                "market": str(row["market"]), "selection": str(row["selection"]),
                "line": float(row.get("line") or 0), "odds": float(row["odds"]),
                "is_closing": bool(row.get("is_closing")),
            }
            for row in snapshot.get("odds", [])
            if str(row.get("match_id")) in mapping and row.get("odds")
        ]
        prediction_rows = [
            {
                "match_id": mapping[str(row["match_id"])], "market": str(row["market"]),
                "selection": str(row["selection"]), "line": float(row.get("line") or 0),
                "model_prob": float(row["model_prob"]), "model_version": str(row.get("model_version") or config.model_version),
            }
            for row in snapshot.get("predictions", [])
            if str(row.get("match_id")) in mapping and row.get("model_prob") is not None
        ]
        bet_rows = [
            {
                "match_id": mapping[str(row["match_id"])], "market": str(row["market"]),
                "selection": str(row["selection"]), "line": float(row.get("line") or 0),
                "bookmaker": row.get("bookmaker"), "odds": float(row["odds"]),
                "model_prob": float(row["model_prob"]), "market_prob": float(row["market_prob"]),
                "edge": float(row["edge"]), "ev": float(row["ev"]),
                "suggested_stake_pct": float(row["suggested_stake_pct"]),
            }
            for row in snapshot.get("value_bets", [])
            if str(row.get("match_id")) in mapping
        ]
        client.insert("odds", odds_rows, upsert=True, on_conflict="match_id,bookmaker,market,selection,line,is_closing")
        client.insert("predictions", prediction_rows)
        client.insert("value_bets", bet_rows)
        # Publish the snapshot timestamp so the API can report "snapshot from …"
        # from Supabase instead of guessing from row created_at values.
        kickoff_days = [
            day for row in snapshot.get("matches", [])
            if (day := safe_service._utc_date_key(row.get("kickoff")))
        ]
        client.insert("settings", [
            {"key": "snapshot_generated_at", "value": str(snapshot.get("generated_at", ""))},
            {"key": "snapshot_source", "value": str(snapshot.get("source", ""))},
            {"key": "snapshot_date", "value": max(kickoff_days) if kickoff_days else ""},
        ], upsert=True, on_conflict="key")
        log.info("Mirrored %d odds, %d predictions and %d value bets to Supabase",
                 len(odds_rows), len(prediction_rows), len(bet_rows))
        return True
    except Exception as exc:
        log.warning("Supabase mirror failed; local snapshot remains authoritative: %s", type(exc).__name__)
        return False


# ---- entry point ----------------------------------------------------------
def run_daily(
    *,
    dry_run: bool = False,
    skip_live: bool = False,
    settle_only: bool = False,
    config: Config | None = None,
) -> dict[str, Any]:
    snapshot = load_snapshot()
    cfg = config or runtime_config(snapshot)
    statuses = _load_statuses()
    if settle_only:
        settle_pending_bets(snapshot, snapshot.get("matches", []), pd.DataFrame(), snapshot.get("odds", []))
        history, _ = _load_history()
        settled = settle_pending_safe_picks(snapshot, snapshot.get("matches", []), history)
        snapshot["safe_picks_run"] = {
            "date": safe_service.snapshot_date(snapshot),
            "stored": 0,
            "settled": settled,
            "source": "settle-only",
        }
        save_snapshot(snapshot)
        return snapshot

    history, history_odds = _load_history()
    now = pd.Timestamp.now(tz="UTC")
    fixtures: list[dict[str, Any]] = []
    odds: list[dict[str, Any]] = []
    source = "historical-demo"

    if not dry_run and not skip_live:
        fixtures = fetch_live_fixtures(cfg)
        if fixtures:
            odds = fetch_live_odds(fixtures, cfg)
    elif dry_run:
        fixtures = load_cached_fixtures()
        odds = load_cached_odds()

    upcoming = _future_fixtures(fixtures, now)
    if not upcoming and not dry_run and not skip_live:
        # API-Football's free plan can be restricted to older seasons. Real
        # Odds API events are still genuine fixtures, so use them as fallback.
        events = request_odds_events(cfg)
        if events:
            fixtures = fixtures_from_events(events, cfg)
            odds = fetch_live_odds(fixtures, cfg, events=events)
            upcoming = _future_fixtures(fixtures, now)
            if upcoming:
                source = "the-odds-api"
    if not upcoming:
        fixtures, odds = demo_fixtures(history, history_odds)
        source = "historical-demo"
        log.warning("No upcoming fixtures available: using a labelled historical demo snapshot")

    prediction_rows, by_match = predict_fixtures(upcoming or fixtures, history, cfg, statuses)
    quotes = quotes_from_dicts(odds)
    allowed_ids = set(by_match)
    quotes = [q for q in quotes if q.match_id in allowed_ids]
    value_bets = find_value_bets(by_match, quotes, statuses, cfg)
    bet_rows = [
        {"id": f"vb-{i}", **bet.as_dict()} for i, bet in enumerate(value_bets, start=1)
    ]

    snapshot["generated_at"] = datetime.now(timezone.utc).isoformat()
    snapshot["source"] = source
    snapshot["matches"] = fixtures
    snapshot["predictions"] = prediction_rows
    snapshot["odds"] = [dict(row) for row in odds if row.get("match_id") in allowed_ids]
    snapshot["value_bets"] = bet_rows
    snapshot["market_status"] = _load_status_rows()
    settle_pending_bets(snapshot, fixtures, history, odds)
    snapshot["safe_picks_run"] = store_daily_safe_picks(snapshot, cfg, history)
    save_snapshot(snapshot)
    persist_snapshot(snapshot, cfg)
    log.info("Snapshot %s: %d predictions, %d value bets", source, len(prediction_rows), len(bet_rows))
    return snapshot


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="no live API calls; use cached data or historical demo")
    parser.add_argument("--skip-live", action="store_true", help="force the historical demo snapshot")
    parser.add_argument("--settle-only", action="store_true", help="settle pending paper bets and exit")
    args = parser.parse_args()
    snapshot = run_daily(dry_run=args.dry_run, skip_live=args.skip_live, settle_only=args.settle_only)
    print(f"Snapshot source: {snapshot.get('source')}")
    print(f"Value bets: {len(snapshot.get('value_bets', []))}")
    print(f" Predictions: {len(snapshot.get('predictions', []))}")
    safe_run = snapshot.get("safe_picks_run") or {}
    print(
        f" Safe Picks: {safe_run.get('stored', 0)} stored, "
        f"{safe_run.get('settled', 0)} settled from results"
    )


if __name__ == "__main__":
    main()
