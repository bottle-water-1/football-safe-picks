"""Read/write access to predictions, value bets and paper bets.

Prefers Supabase; falls back to the JSON snapshot produced by ``run_daily.py``
so the whole app is usable before the owner applies the SQL schema.
"""

from __future__ import annotations

import hashlib
import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

from engine.config import CONFIG, PROCESSED_DIR, Config
from engine.data.clean import normalize_key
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


def _as_utc(value: Any) -> datetime | None:
    if value in (None, ""):
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if not parsed.tzinfo:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _newest_timestamp(rows: Sequence[Mapping[str, Any]], keys: Sequence[str]) -> datetime | None:
    values = [
        parsed for row in rows for key in keys
        if (parsed := _as_utc(row.get(key))) is not None
    ]
    return max(values) if values else None


def _db_snapshot() -> dict[str, Any] | None:
    if not is_available():
        return None
    try:
        client = db()
        teams = {
            int(row["id"]): str(row["name"])
            for row in client.select("teams", columns="id,name", limit=5000)
        }
        leagues = {
            int(row["id"]): str(row.get("code") or row.get("name") or row["id"])
            for row in client.select("leagues", columns="id,code,name", limit=500)
        }
        raw_matches = client.select("matches", order="kickoff.desc", limit=1000)
        matches: list[dict[str, Any]] = []
        for row in raw_matches:
            item = dict(row)
            home_id = int(item["home_team_id"]) if item.get("home_team_id") is not None else None
            away_id = int(item["away_team_id"]) if item.get("away_team_id") is not None else None
            league_id = int(item["league_id"]) if item.get("league_id") is not None else None
            item["home_team"] = teams.get(home_id, item.get("home_team") or str(home_id or ""))
            item["away_team"] = teams.get(away_id, item.get("away_team") or str(away_id or ""))
            item["league"] = leagues.get(league_id, item.get("league") or str(league_id or ""))
            matches.append(item)
        predictions = client.select("predictions", order="created_at.desc", limit=10000)
        odds = client.select("odds", limit=20000)
        value_bets = client.select("value_bets", order="created_at.desc", limit=1000)
        paper_bets = client.select("paper_bets", order="placed_at.desc", limit=1000)
        settings = {
            str(row["key"]): row.get("value")
            for row in client.select("settings", limit=500)
        }
        generated = settings.get("snapshot_generated_at") or settings.get("generated_at")
        if not generated:
            latest = _newest_timestamp(
                odds, ("captured_at", "created_at")
            ) or _newest_timestamp(
                predictions + value_bets, ("created_at",)
            ) or _newest_timestamp(
                paper_bets, ("placed_at", "created_at")
            ) or _newest_timestamp(matches, ("kickoff",))
            generated = latest.isoformat() if latest else datetime.now(timezone.utc).isoformat()
        return {
            "generated_at": str(generated).strip('"'),
            "source": "supabase",
            "matches": matches,
            "predictions": predictions,
            "odds": odds,
            "value_bets": value_bets,
            "paper_bets": paper_bets,
            "market_status": {r["market"]: r for r in client.select("market_status")},
            "settings": settings,
        }
    except Exception as exc:
        log.warning("Could not read Supabase snapshot: %s", type(exc).__name__)
        return None


def load_hosted_market_status() -> dict[str, Any] | None:
    """Read market verdicts straight from Supabase, without local overrides."""
    if not is_available():
        return None
    try:
        rows = db(CONFIG).select("market_status", limit=500)
        statuses = {
            str(row["market"]): row for row in rows if row.get("market") is not None
        }
        return statuses or None
    except Exception as exc:
        log.warning("Could not read hosted market status: %s", type(exc).__name__)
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
    # Supabase is the source of truth. The local file is a fallback for offline
    # use only; it must never shadow a live hosted snapshot.
    snapshot: dict[str, Any] | None = _db_snapshot()
    if snapshot is None and SNAPSHOT_PATH.exists():
        try:
            data = json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                snapshot = data
        except Exception as exc:
            log.warning("Snapshot file unreadable: %s", type(exc).__name__)
    snapshot = snapshot or empty_snapshot()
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


_SAFE_RESULTS = frozenset({"won", "lost", "void"})


def _safe_pick_identity(row: Mapping[str, Any]) -> tuple[str, ...]:
    """Natural key for a pick, independent of its daily rank."""
    match = row.get("match") or {}
    match_id = row.get("match_id") or match.get("match_id") or ""
    return (
        normalize_key(str(match_id)),
        normalize_key(str(match.get("home") or "")),
        normalize_key(str(match.get("away") or "")),
        str(row.get("market") or ""),
        str(row.get("selection") or ""),
        f"{float(row.get('line') or 0):.2f}",
    )


def _safe_pick_id(date: str, row: Mapping[str, Any]) -> str:
    raw = "|".join([date, *_safe_pick_identity(row)])
    digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:10]
    return f"local-{date}-{digest}"


def upsert_safe_picks(
    date: str, rows: Sequence[Mapping[str, Any]], meta: Mapping[str, Any] | None = None
) -> list[dict[str, Any]]:
    """Replace one date's picks without losing owner-entered tracker state."""
    payload = load_safe_picks()
    now = datetime.now(timezone.utc).isoformat()
    previous: dict[tuple[str, ...], dict[str, Any]] = {}
    for row in payload["picks"]:
        if row.get("pick_date") == date:
            previous.setdefault(_safe_pick_identity(row), row)

    stored: list[dict[str, Any]] = []
    active_identities: set[tuple[str, ...]] = set()
    for rank, row in enumerate(rows, 1):
        identity = _safe_pick_identity(row)
        active_identities.add(identity)
        item = dict(row)
        old = previous.get(identity)
        if old is not None:
            # Generated fields change; played/result/price and the stable id do not.
            item = {**old, **item}
            item["id"] = old.get("id") or item.get("id") or _safe_pick_id(date, item)
            item["created_at"] = old.get("created_at") or item.get("created_at") or now
        else:
            item["id"] = item.get("id") or _safe_pick_id(date, item)
            item["created_at"] = item.get("created_at") or now
        item.update({
            "pick_date": date,
            "rank": rank,
            "played": bool(old.get("played", False)) if old is not None else bool(item.get("played", False)),
            "result": (old.get("result") if old is not None else item.get("result")) or "pending",
            "user_odds": old.get("user_odds") if old is not None else item.get("user_odds"),
            "superseded": False,
        })
        stored.append(item)

    # A rerun can drop a pick that no longer qualifies. Keep it in the tracker
    # when the owner already priced/played/settled it, but hide it from today's list.
    archived: list[dict[str, Any]] = []
    for row in payload["picks"]:
        if row.get("pick_date") != date:
            continue
        identity = _safe_pick_identity(row)
        if identity in active_identities:
            continue
        if row.get("played") or row.get("result") in _SAFE_RESULTS or row.get("user_odds") is not None:
            archived.append({**row, "superseded": True})

    remaining = [row for row in payload["picks"] if row.get("pick_date") != date]
    date_rows = stored + archived
    payload["picks"] = date_rows + remaining
    payload["meta"] = {
        **payload["meta"],
        date: {**(payload["meta"].get(date) or {}), **(meta or {})},
    }
    payload["generated_at"] = now
    payload["source"] = "local-json"
    save_safe_picks(payload)
    if is_available():
        try:
            client = db()
            client.delete("safe_picks", {"pick_date": date})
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
                for row in date_rows
            ]
            if db_rows:
                client.insert("safe_picks", db_rows)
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
    if is_available():
        try:
            kicks = [
                str(row.get("kickoff"))[:10] for row in snapshot.get("matches", [])
                if row.get("kickoff")
            ]
            db().insert("settings", [
                {"key": "snapshot_generated_at", "value": str(snapshot.get("generated_at", ""))},
                {"key": "snapshot_source", "value": str(snapshot.get("source", ""))},
                {"key": "snapshot_date", "value": max(kicks) if kicks else ""},
            ], upsert=True, on_conflict="key")
        except Exception as exc:
            log.warning("Could not publish snapshot metadata to Supabase: %s", type(exc).__name__)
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
