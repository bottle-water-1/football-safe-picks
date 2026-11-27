"""Safe Picks API: daily picks, brief, research notes, prices and tracking."""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any, Mapping

from fastapi import APIRouter, HTTPException
from fastapi.responses import PlainTextResponse

from api import repository
from engine.config import CONFIG
from engine.data.clean import TeamNormalizer, normalize_key
from engine.picker import evaluate_user_odds
from engine.research import (
    apply_research_notes,
    match_identity,
    parse_research_note,
    save_research_note,
)
from engine import safe_service

router = APIRouter(tags=["safe-picks"])
VALID_RESULTS = frozenset({"won", "lost", "void"})


def _config():
    return repository.effective_config()


def _decorate(row: Mapping[str, Any]) -> dict[str, Any]:
    result = dict(row)
    if result.get("user_odds") is not None:
        try:
            target = SimpleNamespace(
                fair_odds=float(result["fair_odds"]),
                calibrated_prob=float(result["calibrated_prob"]),
            )
            result["odds_verdict"] = evaluate_user_odds(
                target, float(result["user_odds"]), _config()
            ).as_dict()
        except (TypeError, ValueError, KeyError):
            result["odds_verdict"] = None
    return result


def _rows_from_daily(daily: Any) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for pick in daily.picks:
        data = pick.as_dict()
        rows.append({
            "match_id": data["match"]["match_id"],
            "match": data["match"],
            "market": data["market"], "selection": data["selection"], "line": data["line"],
            "raw_prob": data["raw_prob"], "calibrated_prob": data["calibrated_prob"],
            "safety_score": data["safety_score"], "penalties": data["penalties"],
            "fair_odds": data["fair_odds"], "stage": data["stage"],
            "reasons": data["reasons"], "risks": data["risks"],
            "sample_size": data["sample_size"],
            "model_version": data["model_version"],
            "calibration_version": data["calibration_version"],
            "created_at": data["created_at"],
            "xg_home": data["xg_home"], "xg_away": data["xg_away"],
        })
    return rows


def _view(date: str) -> dict[str, Any]:
    snapshot = repository.load_snapshot()
    stored = repository.load_safe_picks()
    meta = stored.get("meta", {}).get(date, {})
    existing = [row for row in stored["picks"] if row.get("pick_date") == date]
    if existing and meta.get("snapshot_generated_at") == snapshot.get("generated_at"):
        rows = existing
        combined = float(meta.get("combined_probability", 0.0))
        reality = meta.get("reality_check", {})
        message = str(meta.get("message", ""))
    else:
        daily = safe_service.build_daily(date, snapshot, _config())
        meta = {
            "snapshot_generated_at": snapshot.get("generated_at"),
            "combined_probability": daily.combined_probability,
            "reality_check": dict(daily.reality_check),
            "message": daily.message,
        }
        rows = repository.upsert_safe_picks(date, _rows_from_daily(daily), meta)
        combined = daily.combined_probability
        reality = daily.reality_check
        message = daily.message
    return {
        "date": date,
        "picks": [_decorate(row) for row in rows],
        "combined_probability": combined,
        "reality_check": reality,
        "message": message,
        # The UI uses this to judge entered prices without hardcoding a buffer.
        "odds_margin_buffer": float(_config().odds_margin_buffer),
    }


def _find_pick(pick_id: str) -> dict[str, Any]:
    for row in repository.load_safe_picks()["picks"]:
        if str(row.get("id")) == str(pick_id):
            return row
    raise HTTPException(status_code=404, detail="Safe pick not found")


@router.get("/safe-picks")
def safe_picks(date: str | None = None) -> dict[str, Any]:
    snapshot = repository.load_snapshot()
    target = date or safe_service.snapshot_date(snapshot)
    return _view(target)


@router.get("/safe-picks/performance")
def safe_picks_performance() -> dict[str, Any]:
    settled = [
        row for row in repository.load_safe_picks()["picks"]
        if row.get("result") in VALID_RESULTS
    ]
    wins = sum(1 for row in settled if row.get("result") == "won")
    by_market: dict[str, dict[str, int]] = {}
    for row in settled:
        entry = by_market.setdefault(str(row.get("market")), {"picks": 0, "wins": 0})
        entry["picks"] += 1
        entry["wins"] += int(row.get("result") == "won")
    streak = 0
    longest = 0
    for row in settled:
        streak = streak + 1 if row.get("result") == "won" else 0
        longest = max(longest, streak)
    return {
        "tracked_picks": len(repository.load_safe_picks()["picks"]),
        "settled_picks": len(settled),
        "wins": wins,
        "hit_rate": (wins / len(settled)) if settled else None,
        "longest_win_streak": longest,
        "by_market": by_market,
        "note": "Only picks marked played and settled are counted; backtest picks are simulated.",
    }


@router.get("/safe-picks/history")
def safe_picks_history() -> dict[str, Any]:
    """All stored picks, newest first, with the running settled hit rate."""
    rows = sorted(
        repository.load_safe_picks()["picks"],
        key=lambda row: (str(row.get("pick_date", "")), int(row.get("rank", 0) or 0)),
        reverse=True,
    )
    return {
        "picks": [_decorate(row) for row in rows],
        "performance": safe_picks_performance(),
    }


@router.get("/safe-picks/model-health")
def safe_picks_model_health() -> dict[str, Any]:
    """Calibration points, market approvals and the honest daily simulation."""
    report = safe_service.load_safe_report()
    tables = safe_service.calibration_tables(report)
    markets: list[dict[str, Any]] = []
    for status in safe_service.market_pick_status():
        market = str(status["market"])
        table = tables.get(market)
        markets.append({
            **status,
            "n_samples": int(getattr(table, "n_samples", 0) or 0),
            "calibration_method": str(getattr(table, "method", "")),
            "points": [
                {
                    "probability": float(point.probability),
                    "calibrated": float(point.calibrated),
                    "n": int(point.n),
                }
                for point in (table.points if table is not None else ())
            ],
        })
    return {
        "markets": markets,
        "daily_top": dict(report.get("daily_top") or {}),
        "generated_at": report.get("generated_at"),
        "note": "Simulation only: no research, no placed bets and no promised outcomes.",
    }


@router.get("/markets/pick-status")
def markets_pick_status() -> list[dict[str, Any]]:
    return safe_service.market_pick_status()


@router.get("/research-notes")
def get_research_notes() -> dict[str, Any]:
    """Applied manual notes, newest first, for the Research screen."""
    entries: list[dict[str, Any]] = []
    for date, notes in repository.load_research_notes().items():
        for note in notes:
            matches = note.get("matches") or []
            summary = []
            for item in matches:
                match = item.get("match") or {}
                summary.append({
                    "home": match.get("home", ""),
                    "away": match.get("away", ""),
                    "league": match.get("league", ""),
                    "confidence": item.get("researcher_confidence", ""),
                    "source_count": len(item.get("sources") or []),
                })
            entries.append({"date": date, "matches": summary})
    entries.sort(key=lambda row: str(row.get("date", "")), reverse=True)
    return {"notes": entries, "count": len(entries)}


@router.get("/research-brief")
def research_brief(date: str | None = None) -> PlainTextResponse:
    snapshot = repository.load_snapshot()
    target = date or safe_service.snapshot_date(snapshot)
    return PlainTextResponse(
        safe_service.build_brief(target, snapshot, _config())
    )


@router.post("/research-notes")
def post_research_note(payload: dict[str, Any]) -> dict[str, Any]:
    raw = payload.get("note", payload)
    result = parse_research_note(raw)
    if not result.valid or result.note is None:
        raise HTTPException(
            status_code=400,
            detail=[str(error) for error in result.errors] or ["Invalid research note."],
        )
    note = result.note
    config = _config()
    snapshot = repository.load_snapshot()
    daily = safe_service.build_daily(note.date, snapshot, config)
    updated = apply_research_notes(daily.picks, note, config=config)
    normalizer = TeamNormalizer(warn=False)
    by_match = {
        match_identity(pick.match.home, pick.match.away, normalizer): pick for pick in updated
    }
    stored = repository.load_safe_picks()
    if not any(row.get("pick_date") == note.date for row in stored["picks"]):
        _view(note.date)  # materialise provisional picks before applying a note
        stored = repository.load_safe_picks()
    applied = 0
    for row in stored["picks"]:
        if row.get("pick_date") != note.date:
            continue
        match = row.get("match") or {}
        key = match_identity(match.get("home", ""), match.get("away", ""), normalizer)
        pick = by_match.get(key)
        if pick is None:
            continue
        row.update({
            "raw_prob": pick.raw_prob, "calibrated_prob": pick.calibrated_prob,
            "fair_odds": pick.fair_odds, "safety_score": pick.safety_score,
            "stage": pick.stage, "reasons": list(pick.reasons),
            "risks": list(pick.risks), "penalties": dict(pick.penalties),
            "research_penalty": pick.research_penalty,
        })
        applied += 1
    repository.save_safe_picks(stored)
    repository.append_research_note(note.date, note.as_dict())
    numeric_ids = {
        match_identity(m.home, m.away, normalizer): int(m.match_id)
        for m in note.matches
        if m.match.match_id is not None and str(m.match.match_id).isdigit()
    }
    if numeric_ids:
        try:
            save_research_note(note, numeric_ids, normalizer, config)
        except Exception:
            pass  # the local JSON note is already stored
    return {
        "date": note.date, "applied": applied,
        "warnings": list(result.warnings),
        "picks": [
            _decorate(row) for row in stored["picks"] if row.get("pick_date") == note.date
        ],
    }


@router.put("/safe-picks/{pick_id}/odds")
def set_user_odds(pick_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    row = _find_pick(pick_id)
    try:
        odds = float(payload.get("odds"))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="odds must be a number greater than 1")
    target = SimpleNamespace(
        fair_odds=float(row["fair_odds"]), calibrated_prob=float(row["calibrated_prob"])
    )
    verdict = evaluate_user_odds(target, odds, _config())
    updated = repository.update_safe_pick(
        pick_id, {"user_odds": odds, "odds_verdict": verdict.as_dict()}
    )
    return {"id": pick_id, "odds_verdict": verdict.as_dict(), "pick": _decorate(updated or row)}


@router.post("/safe-picks/{pick_id}/played")
def mark_played(pick_id: str) -> dict[str, Any]:
    updated = repository.update_safe_pick(pick_id, {"played": True})
    if updated is None:
        raise HTTPException(status_code=404, detail="Safe pick not found")
    return {"id": pick_id, "played": True}


@router.post("/safe-picks/{pick_id}/settle")
def settle_pick(pick_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    result = str(payload.get("result", "")).lower()
    if result not in VALID_RESULTS:
        raise HTTPException(status_code=400, detail="result must be won, lost or void")
    values: dict[str, Any] = {"result": result, "played": True}
    if payload.get("score") is not None:
        values["score"] = str(payload["score"])
    updated = repository.update_safe_pick(pick_id, values)
    if updated is None:
        raise HTTPException(status_code=404, detail="Safe pick not found")
    return {"id": pick_id, **values}


@router.get("/matches/{match_id}/analysis")
def match_analysis(match_id: str) -> dict[str, Any]:
    result = safe_service.analyze_match(match_id, repository.load_snapshot(), _config())
    if result is None:
        raise HTTPException(status_code=404, detail="Match not found")
    match = result.get("match") or {}
    normalizer = TeamNormalizer(warn=False)
    identity = match_identity(match.get("home_team", ""), match.get("away_team", ""), normalizer)
    for notes in repository.load_research_notes().values():
        for note in notes:
            note_match = (note.get("matches") or [{}])[0].get("match") or {}
            note_identity = match_identity(
                note_match.get("home", ""), note_match.get("away", ""), normalizer
            )
            if note_identity == identity:
                result["note"] = note
                break
    return result
