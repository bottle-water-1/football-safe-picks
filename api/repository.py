"""Read/write access to predictions, value bets and paper bets.

Prefers Supabase; falls back to the JSON snapshot produced by ``run_daily.py``
so the whole app is usable before the owner applies the SQL schema.
"""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from engine.config import CONFIG, PROCESSED_DIR, Config
from engine.db import db, is_available
from engine.logging_config import get_logger

log = get_logger(__name__)

SNAPSHOT_PATH = PROCESSED_DIR / "snapshot.json"
HISTORY_PATH = PROCESSED_DIR / "backtest_picks.json"
MARKET_STATUS_PATH = PROCESSED_DIR / "market_status.json"
SAFE_PICKS_PATH = PROCESSED_DIR / "safe_picks.json"
RESEARCH_NOTES_PATH = PROCESSED_DIR / "research_notes.json"
_LOCK = threading.Lock()


def empty_snapshot() -> dict[str, Any]:
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": "empty",
        "matches": [], "predictions": [], "odds": [], "value_bets": [],
        "paper_bets": [], "market_status": {}, "settings": {},
    }


def _db_snapshot() -> dict[str, Any] | None:
    if not is_available():
        return None
    try:
        client = db()
        matches = client.select("matches", order="kickoff.desc", limit=1000)
        return {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "source": "supabase",
            "matches": matches,
            "predictions": client.select("predictions", order="created_at.desc", limit=10000),
            "odds": client.select("odds", limit=20000),
            "value_bets": client.select("value_bets", order="created_at.desc", limit=1000),
            "paper_bets": client.select("paper_bets", order="placed_at.desc", limit=1000),
            "market_status": {r["market"]: r for r in client.select("market_status")},
            "settings": {r["key"]: r["value"] for r in client.select("settings")},
        }
    except Exception as exc:
        log.warning("Could not read Supabase snapshot: %s", type(exc).__name__)
        return None


def load_market_status() -> dict[str, Any] | None:
    if MARKET_STATUS_PATH.exists():
        try:
            data = json.loads(MARKET_STATUS_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception as exc:
            log.warning("Market status file unreadable: %s", type(exc).__name__)
    return None


def load_snapshot() -> dict[str, Any]:
    snapshot: dict[str, Any] | None = None
    if SNAPSHOT_PATH.exists():
        try:
            data = json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                snapshot = data
        except Exception as exc:
            log.warning("Snapshot file unreadable: %s", type(exc).__name__)
    snapshot = snapshot or _db_snapshot() or empty_snapshot()
    # The backtest owns verdicts, so its dedicated file wins over the copy
    # embedded in a daily snapshot generated before the latest backtest.
    statuses = load_market_status()
    if statuses is not None:
        snapshot["market_status"] = statuses
    return snapshot


def empty_history() -> dict[str, Any]:
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": "empty",
        "note": "No walk-forward picks have been generated yet.",
        "count": 0,
        "picks": [],
    }


def load_backtest_picks() -> dict[str, Any]:
    if HISTORY_PATH.exists():
        try:
            data = json.loads(HISTORY_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("picks"), list):
                return data
        except Exception as exc:
            log.warning("Backtest picks file unreadable: %s", type(exc).__name__)
    return empty_history()


def empty_safe_picks() -> dict[str, Any]:
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": "empty",
        "picks": [],
        "meta": {},
    }


def load_safe_picks() -> dict[str, Any]:
    if SAFE_PICKS_PATH.exists():
        try:
            data = json.loads(SAFE_PICKS_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("picks"), list):
                data.setdefault("meta", {})
                return data
        except Exception as exc:
            log.warning("Safe picks file unreadable: %s", type(exc).__name__)
    return empty_safe_picks()


def save_safe_picks(payload: Mapping[str, Any]) -> Path:
    SAFE_PICKS_PATH.parent.mkdir(parents=True, exist_ok=True)
    with _LOCK:
        SAFE_PICKS_PATH.write_text(
            json.dumps(dict(payload), indent=2, default=str), encoding="utf-8"
        )
    return SAFE_PICKS_PATH


def upsert_safe_picks(
    date: str, rows: Sequence[Mapping[str, Any]], meta: Mapping[str, Any] | None = None
) -> list[dict[str, Any]]:
    """Replace one date's picks while keeping the rest of the tracker history."""
    payload = load_safe_picks()
    stored: list[dict[str, Any]] = []
    for rank, row in enumerate(rows, 1):
        item = dict(row)
        item.update({
            "id": item.get("id") or f"local-{date}-{rank}",
            "pick_date": date,
            "rank": rank,
            "played": bool(item.get("played", False)),
            "result": item.get("result") or "pending",
            "user_odds": item.get("user_odds"),
            "created_at": item.get("created_at") or datetime.now(timezone.utc).isoformat(),
        })
        stored.append(item)
    remaining = [row for row in payload["picks"] if row.get("pick_date") != date]
    payload["picks"] = stored + remaining
    payload["meta"] = {**payload["meta"], date: dict(meta or {})}
    payload["generated_at"] = datetime.now(timezone.utc).isoformat()
    payload["source"] = "local-json"
    save_safe_picks(payload)
    if is_available():
        try:
            db_rows = [
                {
                    key: row[key] for key in (
                        "match_id", "market", "selection", "raw_prob", "calibrated_prob",
                        "safety_score", "penalties", "fair_odds", "stage", "reasons",
                        "risks", "rank", "model_version", "calibration_version",
                        "user_odds", "played", "result", "pick_date",
                    )
                    if key in row and not (key == "match_id" and not str(row[key]).isdigit())
                }
                for row in stored
            ]
            if db_rows:
                db().insert("safe_picks", db_rows)
        except Exception as exc:
            log.warning("Could not save safe picks to Supabase: %s", type(exc).__name__)
    return stored


def update_safe_pick(pick_id: str, values: Mapping[str, Any]) -> dict[str, Any] | None:
    payload = load_safe_picks()
    updated: dict[str, Any] | None = None
    for row in payload["picks"]:
        if str(row.get("id")) == str(pick_id):
            row.update(dict(values))
            updated = row
            break
    if updated is not None:
        save_safe_picks(payload)
        if is_available() and str(pick_id).isdigit():
            try:
                db().update(
                    "safe_picks", {"id": int(pick_id)},
                    {key: value for key, value in values.items() if key in {
                        "user_odds", "played", "result", "stage", "calibrated_prob",
                        "safety_score", "fair_odds", "reasons", "risks", "penalties",
                    }},
                )
            except Exception as exc:
                log.warning("Could not update safe pick in Supabase: %s", type(exc).__name__)
    return updated


def load_research_notes() -> dict[str, list[dict[str, Any]]]:
    if RESEARCH_NOTES_PATH.exists():
        try:
            data = json.loads(RESEARCH_NOTES_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception as exc:
            log.warning("Research notes file unreadable: %s", type(exc).__name__)
    return {}


def append_research_note(date: str, note: Mapping[str, Any]) -> None:
    payload = load_research_notes()
    entries = payload.setdefault(date, [])
    entries.append(dict(note))
    RESEARCH_NOTES_PATH.parent.mkdir(parents=True, exist_ok=True)
    with _LOCK:
        RESEARCH_NOTES_PATH.write_text(
            json.dumps(payload, indent=2, default=str), encoding="utf-8"
        )


def save_snapshot(snapshot: Mapping[str, Any], path: Path | None = None) -> Path:
    target = Path(path or SNAPSHOT_PATH)
    target.parent.mkdir(parents=True, exist_ok=True)
    with _LOCK:
        target.write_text(json.dumps(dict(snapshot), indent=2, default=str), encoding="utf-8")
    return target


def effective_config(snapshot: Mapping[str, Any] | None = None) -> Config:
    data = dict(snapshot or load_snapshot()).get("settings") or {}
    return CONFIG.with_overrides(data)


def add_paper_bet(bet: Mapping[str, Any]) -> dict[str, Any]:
    stored = dict(bet)
    stored.setdefault("placed_at", datetime.now(timezone.utc).isoformat())
    stored.setdefault("id", f"local-{int(datetime.now(timezone.utc).timestamp() * 1000)}")
    if is_available():
        try:
            payload = {
                key: value for key, value in stored.items()
                if key in {"value_bet_id", "match_id", "market", "selection", "line", "odds", "stake", "result", "profit", "closing_odds"}
            }
            rows = db().insert("paper_bets", [payload], returning=True)
            if rows:
                return rows[0]
        except Exception as exc:
            log.warning("Supabase paper bet insert failed: %s", type(exc).__name__)
    snapshot = load_snapshot()
    snapshot.setdefault("paper_bets", []).insert(0, stored)
    save_snapshot(snapshot)
    return stored


def update_paper_bet(bet_id: str | int, updates: Mapping[str, Any]) -> dict[str, Any] | None:
    snapshot = load_snapshot()
    found: dict[str, Any] | None = None
    for bet in snapshot.get("paper_bets", []):
        if str(bet.get("id")) == str(bet_id):
            bet.update(updates)
            found = bet
            break
    if found is None:
        return None
    if is_available() and str(bet_id).isdigit():
        try:
            db().update("paper_bets", {"id": int(bet_id)}, dict(updates))
        except Exception as exc:
            log.warning("Supabase paper bet update failed: %s", type(exc).__name__)
    save_snapshot(snapshot)
    return found


def update_setting(key: str, value: str) -> dict[str, str]:
    if is_available():
        try:
            db().insert("settings", [{"key": key, "value": str(value)}], upsert=True, on_conflict="key")
        except Exception as exc:
            log.warning("Supabase settings write failed: %s", type(exc).__name__)
    snapshot = load_snapshot()
    snapshot.setdefault("settings", {})[key] = str(value)
    save_snapshot(snapshot)
    return {"key": key, "value": str(value)}
