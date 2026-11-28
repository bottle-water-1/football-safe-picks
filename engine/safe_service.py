"""Build Safe Picks from the live snapshot, local history and backtest verdicts.

The service is shared by the API and the daily job. It never uses a match's own
result: the goal model and all features are fitted strictly before kickoff.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence

import pandas as pd

from engine.analysis.calibration import CalibrationPoint, CalibrationTable
from engine.analysis.features import build_features
from engine.analysis.safe_markets import (
    calibrate_probabilities,
    league_base_rates,
    market_probabilities,
)
from engine.backtest import load_history_locally
from engine.brief import build_research_brief
from engine.config import CONFIG, PROCESSED_DIR, Config
from engine.data.clean import TeamNormalizer
from engine.logging_config import get_logger
from engine.models.goal_model import GoalModel
from engine.picker import DailyPicks, PickCandidate, pick_daily
from engine.research import MatchRef

log = get_logger(__name__)

SAFE_BACKTEST_PATH = PROCESSED_DIR / "safe_backtest.json"
ODDS_KEYS = {"home": "1", "draw": "X", "away": "2"}


def _load_local_safe_report() -> dict[str, Any]:
    if not SAFE_BACKTEST_PATH.exists():
        return {}
    try:
        data = json.loads(SAFE_BACKTEST_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError) as exc:
        log.warning("Safe backtest report unreadable: %s", type(exc).__name__)
        return {}


def _json_value(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return None


def _load_hosted_safe_report() -> dict[str, Any]:
    """Rebuild the verdicts persisted by a hosted backtest from Supabase.

    The deployed API has no local ``safe_backtest.json``; the daily job stores
    the approval detail there instead. Without this fallback Model health would
    show stale or empty verdicts even after a fresh hosted backtest.
    """
    try:
        from api import repository
        statuses = repository.load_hosted_market_status()
        if not statuses:
            statuses = repository.load_snapshot().get("market_status") or {}
    except Exception as exc:
        log.warning("Could not read hosted market verdicts: %s", type(exc).__name__)
        return {}
    if not isinstance(statuses, Mapping) or not statuses:
        return {}
    markets: dict[str, dict[str, Any]] = {}
    generated: list[str] = []
    for market, row in statuses.items():
        if not isinstance(row, Mapping):
            continue
        approval = _json_value(row.get("approval_detail")) or {}
        detail = _json_value(row.get("detail")) or {}
        if not isinstance(approval, Mapping):
            approval = {}
        if not isinstance(detail, Mapping):
            detail = {}
        markets[str(market)] = {
            "market": str(market),
            "approved_for_picks": bool(row.get("approved_for_picks")),
            "status": str(row.get("status") or "not_approved"),
            "reason": str(approval.get("reason") or "No safe backtest verdict available."),
            "calibration_version": str(row.get("calibration_version") or ""),
            "plain_english": str(detail.get("plain_english") or ""),
            "high_probability": approval.get("high_probability") or {},
            "validation": approval.get("validation") or {},
            "buckets": _json_value(row.get("buckets")) or {},
            "holdout": _json_value(row.get("holdout_stats")) or {},
            "calibration": detail.get("calibration") or {},
        }
        stamp = str(row.get("updated_at") or row.get("created_at") or "")
        if stamp:
            generated.append(stamp)
    if not markets:
        return {}
    return {
        "generated_at": max(generated) if generated else None,
        "source": "supabase market_status",
        "markets": markets,
        "approved_markets": sorted(
            market for market, row in markets.items() if row["approved_for_picks"]
        ),
        "approvals": {
            market: bool(row["approved_for_picks"]) for market, row in markets.items()
        },
        "calibration_tables": {
            market: row["calibration"] for market, row in markets.items()
            if isinstance(row.get("calibration"), Mapping) and row["calibration"]
        },
    }


def load_safe_report() -> dict[str, Any]:
    """Use the freshest available verdicts: hosted Supabase first, local file second."""
    local = _load_local_safe_report()
    hosted = _load_hosted_safe_report()
    if not hosted:
        return local
    if not local:
        return hosted
    local_stamp = str(local.get("generated_at") or "")
    hosted_stamp = str(hosted.get("generated_at") or "")
    return hosted if hosted_stamp >= local_stamp else local


def calibration_tables(report: Mapping[str, Any] | None = None) -> dict[str, CalibrationTable]:
    raw = (report or load_safe_report()).get("calibration_tables") or {}
    tables: dict[str, CalibrationTable] = {}
    for market, payload in raw.items():
        if not isinstance(payload, Mapping):
            continue
        points = tuple(
            CalibrationPoint(
                probability=float(point["probability"]),
                calibrated=float(point["calibrated"]),
                n=int(point.get("n", 0)),
            )
            for point in payload.get("points", [])
            if isinstance(point, Mapping)
        )
        if points:
            tables[str(market)] = CalibrationTable(
                market=str(market), version=str(payload.get("version", "")),
                method=str(payload.get("method", "")),
                fit_on=str(payload.get("fit_on", "")),
                n_samples=int(payload.get("n_samples", 0)), points=points,
            )
    return tables


def approved_markets(report: Mapping[str, Any] | None = None) -> dict[str, bool]:
    source = report or load_safe_report()
    rows = source.get("markets") or {}
    approvals: dict[str, bool] = {}
    for market, payload in rows.items():
        if isinstance(payload, Mapping):
            approvals[str(market)] = bool(
                payload.get("approved_for_picks", payload.get("status") == "approved")
            )
    for market, value in (source.get("approvals") or {}).items():
        if isinstance(value, Mapping):
            approvals[str(market)] = bool(
                value.get("approved_for_picks", value.get("status") == "approved")
            )
        else:
            approvals[str(market)] = bool(value)
    return approvals


def _utc(value: Any) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if not parsed.tzinfo:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _utc_date_key(value: Any) -> str:
    """Kickoff day in UTC, never the raw string's local offset."""
    parsed = _utc(value)
    return parsed.date().isoformat() if parsed is not None else ""


def _matches_for_date(snapshot: Mapping[str, Any], date: str | None) -> list[dict[str, Any]]:
    matches = [dict(row) for row in snapshot.get("matches", []) if isinstance(row, Mapping)]
    keyed = [(row, _utc_date_key(row.get("kickoff"))) for row in matches]
    if date:
        return [row for row, key in keyed if key == date]
    today = datetime.now(timezone.utc).date().isoformat()
    selected = [row for row, key in keyed if key == today]
    if selected:
        return selected
    kicks = [_utc(row.get("kickoff")) for row in matches]
    latest = max((value for value in kicks if value is not None), default=None)
    if latest is None:
        return matches[:20]
    day = latest.date().isoformat()
    return [row for row, key in keyed if key == day]


def fixture_data_status(
    snapshot: Mapping[str, Any], date: str | None = None
) -> dict[str, Any]:
    """Distinguish 'no fixtures' from 'no qualifying pick', in UTC."""
    keyed = [
        (row, _utc_date_key(row.get("kickoff")))
        for row in snapshot.get("matches", []) if isinstance(row, Mapping)
    ]
    dates = sorted(key for _, key in keyed if key)
    today = datetime.now(timezone.utc).date().isoformat()
    requested = date or today
    matches = [row for row, key in keyed if key == requested]
    generated = str(snapshot.get("generated_at") or "unknown")
    source = str(snapshot.get("source") or "unknown")
    has_fixtures = bool(matches)
    return {
        "requested_date": requested,
        "latest_fixture_date": dates[-1] if dates else None,
        "fixture_count": len(matches),
        "snapshot_from": generated,
        "snapshot_source": source,
        "has_fixtures": has_fixtures,
        "stale": not has_fixtures,
        "message": "" if has_fixtures else (
            f"No fixture data for this date (snapshot from {generated})"
        ),
    }


def snapshot_date(snapshot: Mapping[str, Any] | None) -> str:
    """The date of the relevant snapshot day (today, else the latest available)."""
    from api.repository import load_snapshot

    matches = _matches_for_date(snapshot or load_snapshot(), None)
    if matches:
        return _utc_date_key(matches[0].get("kickoff"))
    return datetime.now(timezone.utc).date().isoformat()


def _fit_as_of(matches: Sequence[Mapping[str, Any]]) -> pd.Timestamp:
    """Cutoff shared by every fixture in the slate.

    Using the earliest kickoff means no fixture can see its own result. For a
    future slate, ``now`` is earlier still, so it is equally strict. The old
    historical-demo shortcut of fitting after the last kickoff leaked same-day
    results into the picks and is deliberately not used here.
    """
    kicks = [_utc(row.get("kickoff")) for row in matches]
    valid = [value for value in kicks if value is not None]
    now = datetime.now(timezone.utc)
    candidates = [now, *valid]
    return pd.Timestamp(min(candidates))


def _odds_map(match_id: Any, snapshot: Mapping[str, Any]) -> dict[str, float]:
    best: dict[str, float] = {}
    for row in snapshot.get("odds", []):
        if not isinstance(row, Mapping) or str(row.get("match_id")) != str(match_id):
            continue
        if row.get("is_closing"):
            continue
        market = str(row.get("market", ""))
        selection = str(row.get("selection", ""))
        key = ODDS_KEYS.get(selection) if market == "1x2" else (
            selection if market == "ou_goals" else ""
        )
        if not key:
            continue
        try:
            odds = float(row.get("odds"))
        except (TypeError, ValueError):
            continue
        if odds > 1.0 and (key not in best or odds > best[key]):
            best[key] = odds
    return best


def _skipped_team_rows(
    match: Mapping[str, Any],
    home: str,
    away: str,
    *,
    model: Any = None,
    config: Config | None = None,
    teams: Sequence[str] | None = None,
) -> list[dict[str, Any]]:
    """Explain a fixture the model had to leave out, one row per missing team."""
    cfg = config or CONFIG
    minimum = int(cfg.min_team_matches)
    rows: list[dict[str, Any]] = []
    for team in teams or (home, away):
        rows.append({
            "team": team,
            "home": home,
            "away": away,
            "fixture": f"{home} vs {away}",
            "league": str(match.get("league") or match.get("league_code") or ""),
            "kickoff": str(match.get("kickoff") or ""),
            "reason": "no data, skipped",
            "sample_size": int(getattr(model, "team_matches", {}).get(team, 0)) if model else 0,
            "required_sample_size": minimum,
        })
    return rows


def build_candidates(
    date: str | None,
    snapshot: Mapping[str, Any] | None = None,
    config: Config | None = None,
    skipped_out: list[dict[str, Any]] | None = None,
) -> list[PickCandidate]:
    """One calibrated candidate per fixture with enough prior history."""
    from api.repository import load_snapshot

    cfg = config or CONFIG
    snapshot = snapshot or load_snapshot()
    matches = _matches_for_date(snapshot, date)
    if not matches:
        return []
    normalizer = TeamNormalizer(warn=False)
    skipped = skipped_out if skipped_out is not None else []

    def record_skip(
        match: Mapping[str, Any],
        home: str,
        away: str,
        *,
        model: Any = None,
        teams: Sequence[str] | None = None,
    ) -> None:
        skipped.extend(_skipped_team_rows(match, home, away, model=model, config=cfg, teams=teams))

    report = load_safe_report()
    tables = calibration_tables(report)
    if not tables:
        log.warning("No safe calibration tables; refusing to rank uncalibrated probabilities")
        for match in matches:
            record_skip(
                match,
                normalizer.normalize(match.get("home_team", "")),
                normalizer.normalize(match.get("away_team", "")),
            )
        return []
    history, _ = load_history_locally()
    if history.empty:
        for match in matches:
            record_skip(
                match,
                normalizer.normalize(match.get("home_team", "")),
                normalizer.normalize(match.get("away_team", "")),
            )
        return []
    as_of = _fit_as_of(matches)
    try:
        model = GoalModel(cfg).fit(history, as_of)
    except (ValueError, RuntimeError, KeyError) as exc:
        log.warning("Safe picks goal model not fitted: %s", exc)
        for match in matches:
            record_skip(
                match,
                normalizer.normalize(match.get("home_team", "")),
                normalizer.normalize(match.get("away_team", "")),
            )
        return []
    approvals = approved_markets(report)
    version = ""
    for row in (report.get("markets") or {}).values():
        if isinstance(row, Mapping) and row.get("calibration_version"):
            version = str(row["calibration_version"])
            break
    base_cache: dict[str, dict[str, float]] = {}
    candidates: list[PickCandidate] = []
    for match in matches:
        home = normalizer.normalize(match.get("home_team", ""))
        away = normalizer.normalize(match.get("away_team", ""))
        if not model.can_predict(home, away):
            minimum = int(cfg.min_team_matches)
            missing = [
                team for team in (home, away)
                if int(getattr(model, "team_matches", {}).get(team, 0)) < minimum
            ]
            record_skip(match, home, away, model=model, teams=missing or [home, away])
            continue
        league = str(match.get("league") or match.get("league_code") or "")
        if league not in base_cache:
            base_cache[league] = league_base_rates(history, league, as_of, config=cfg)
        match_input = {
            "home_team": home, "away_team": away, "league_code": league,
            "season": match.get("season"), "kickoff": match.get("kickoff"),
            "referee": match.get("referee"),
        }
        try:
            features = build_features(history, match_input, as_of=as_of, config=cfg, model=model)
            grid = model.predict(home, away)
            odds = _odds_map(match.get("id"), snapshot)
            probabilities = calibrate_probabilities(
                market_probabilities(
                    grid, features, odds=odds, base_rates=base_cache[league], config=cfg
                ),
                tables,
            )
        except (ValueError, RuntimeError, KeyError) as exc:
            log.warning("Safe analysis skipped for %s vs %s: %s", home, away, type(exc).__name__)
            record_skip(match, home, away, model=model)
            continue
        candidates.append(PickCandidate(
            match=MatchRef(
                home=home, away=away, league=league,
                kickoff=str(match.get("kickoff", "")),
                match_id=match.get("id"),
            ),
            grid=grid, probabilities=probabilities, approved_markets=approvals,
            features=features, odds=odds, base_rates=base_cache[league],
            calibration_tables=tables,
            calibration_version=version,
        ))
    return candidates


def _dedupe_skipped(rows: Sequence[Mapping[str, Any]]) -> tuple[dict[str, Any], ...]:
    seen: set[tuple[str, str]] = set()
    unique: list[dict[str, Any]] = []
    for row in rows:
        key = (str(row.get("team", "")), str(row.get("fixture", "")))
        if key in seen:
            continue
        seen.add(key)
        unique.append(dict(row))
    return tuple(unique)


def build_daily(
    date: str | None,
    snapshot: Mapping[str, Any] | None = None,
    config: Config | None = None,
) -> DailyPicks:
    from api.repository import load_snapshot

    snapshot = snapshot or load_snapshot()
    fixture = fixture_data_status(snapshot, date)
    skipped: list[dict[str, Any]] = []
    candidates = build_candidates(date, snapshot, config, skipped_out=skipped)
    daily = pick_daily(
        candidates,
        date or datetime.now(timezone.utc).date().isoformat(),
        config,
        fixture_data=fixture,
        skipped_teams=_dedupe_skipped(skipped),
    )
    if fixture["message"]:
        daily = replace(daily, message=fixture["message"])
    return daily


def rows_from_daily(daily: DailyPicks) -> list[dict[str, Any]]:
    """Tracker rows shared by the API and the daily job (no result data)."""
    rows: list[dict[str, Any]] = []
    for pick in daily.picks:
        data = pick.as_dict()
        match = data["match"]
        rows.append({
            "match_id": match["match_id"],
            "match": match,
            "market": data["market"],
            "selection": data["selection"],
            "line": data["line"],
            "raw_prob": data["raw_prob"],
            "calibrated_prob": data["calibrated_prob"],
            "safety_score": data["safety_score"],
            "penalties": data["penalties"],
            "fair_odds": data["fair_odds"],
            "stage": data["stage"],
            "reasons": data["reasons"],
            "risks": data["risks"],
            "warnings": data["warnings"],
            "sample_size": data["sample_size"],
            "model_version": data["model_version"],
            "calibration_version": data["calibration_version"],
            "created_at": data["created_at"],
            "xg_home": data["xg_home"],
            "xg_away": data["xg_away"],
            "research_penalty": data["research_penalty"],
            "volatility_penalty": data["volatility_penalty"],
        })
    return rows


def build_brief(
    date: str | None,
    snapshot: Mapping[str, Any] | None = None,
    config: Config | None = None,
) -> str:
    candidates = build_candidates(date, snapshot, config)
    daily = pick_daily(
        candidates, date or datetime.now(timezone.utc).date().isoformat(), config
    )
    return build_research_brief(daily.picks, daily.date, config)


def analyze_match(
    match_id: str,
    snapshot: Mapping[str, Any] | None = None,
    config: Config | None = None,
) -> dict[str, Any] | None:
    """Full analysis for one match, using only prior data."""
    from api.repository import load_snapshot

    snapshot = snapshot or load_snapshot()
    match = next(
        (row for row in snapshot.get("matches", [])
         if str(row.get("id")) == str(match_id)),
        None,
    )
    if match is None:
        return None
    candidates = build_candidates(_utc_date_key(match.get("kickoff")), snapshot, config)
    candidate = next(
        (row for row in candidates if str(row.match.match_id) == str(match_id)), None
    )
    if candidate is None:
        return {
            "match": dict(match), "factors": {}, "probabilities": [],
            "importance": {"flags": []}, "note": None,
            "message": "Not enough prior data to analyse this match.",
        }
    factors = {
        key: {
            "value": feature.value, "sample_size": int(feature.sample_size),
            "missing": list(feature.missing), "source": feature.source,
        }
        for key, feature in (candidate.features or {}).items()
    }
    return {
        "match": dict(match),
        "factors": factors,
        "probabilities": [row.as_dict() for row in candidate.probabilities],
        "importance": factors.get("importance", {}).get("value", {}),
        "note": None,
    }


def market_pick_status() -> list[dict[str, Any]]:
    report = load_safe_report()
    rows: list[dict[str, Any]] = []
    for market, approved in approved_markets(report).items():
        detail = (report.get("markets") or {}).get(market, {})
        if not isinstance(detail, Mapping):
            detail = {}
        rows.append({
            "market": market, "approved_for_picks": approved,
            "status": detail.get("status", "not_approved"),
            "reason": detail.get("reason", "No safe backtest verdict available."),
            "plain_english": detail.get("plain_english", ""),
            "high_probability": detail.get("high_probability", {}),
            "calibration_version": detail.get("calibration_version", ""),
        })
    return sorted(rows, key=lambda row: row["market"])
