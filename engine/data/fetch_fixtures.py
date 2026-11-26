"""Free-tier API-Football fixture/result fetch with caching and quota care.

Fixtures and finished results use the same endpoint. Nothing here invents data:
when a key is missing or quota is low, the cached fixture file (if any) is
returned and the caller is told through logs and the snapshot ``source`` field.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Mapping

import httpx
import pandas as pd

from engine.config import CONFIG, PROCESSED_DIR, Config
from engine.data.clean import TeamNormalizer, normalize_key
from engine.data.quota import record_call, remaining
from engine.logging_config import get_logger

log = get_logger(__name__)

BASE_URL = "https://v3.football.api-sports.io"
CACHE_PATH = PROCESSED_DIR / "fixtures.json"
STATUS_MAP = {
    "NS": "scheduled", "TBD": "scheduled", "1H": "live", "HT": "live",
    "2H": "live", "ET": "live", "PEN": "live", "FT": "finished",
    "AET": "finished", "PEN": "finished", "WO": "finished",
    "PST": "postponed", "CANC": "cancelled", "SUSP": "postponed",
}


def league_ids(config: Config | None = None) -> dict[str, int]:
    cfg = config or CONFIG
    result: dict[str, int] = {}
    for item in cfg.api_football_leagues:
        code, sep, value = item.partition(":")
        if not sep:
            continue
        try:
            result[code.strip()] = int(value.strip())
        except ValueError:
            log.warning("Ignoring invalid API_FOOTBALL_LEAGUES entry: %s", item)
    return result


def _normalizer() -> TeamNormalizer:
    """Alias map from the historical data so API names match fitted teams."""
    normalizer = TeamNormalizer()
    path = PROCESSED_DIR / "history_matches.csv"
    if path.exists():
        try:
            frame = pd.read_csv(path, usecols=["home_team", "away_team"])
            names = set(frame["home_team"].dropna().astype(str)) | set(frame["away_team"].dropna().astype(str))
            for name in names:
                normalizer.add_alias(name, name)
        except Exception as exc:
            log.warning("Could not load historical team names: %s", type(exc).__name__)
    return normalizer


def cache_fixtures(fixtures: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    data = [dict(item) for item in fixtures]
    CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    CACHE_PATH.write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")
    return data


def load_cached_fixtures() -> list[dict[str, Any]]:
    if not CACHE_PATH.exists():
        return []
    try:
        data = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, ValueError) as exc:
        log.warning("Fixture cache unreadable: %s", type(exc).__name__)
        return []


def _parse_one(item: Mapping[str, Any], normalizer: TeamNormalizer) -> dict[str, Any] | None:
    fixture = item.get("fixture") or {}
    teams = item.get("teams") or {}
    league = item.get("league") or {}
    home_raw = (teams.get("home") or {}).get("name")
    away_raw = (teams.get("away") or {}).get("name")
    kickoff = fixture.get("date")
    if not home_raw or not away_raw or not kickoff:
        return None
    home, away = normalizer.normalize(home_raw), normalizer.normalize(away_raw)
    status_raw = str(((fixture.get("status") or {}).get("short") or "NS")).upper()
    status = STATUS_MAP.get(status_raw, "scheduled")
    goals = item.get("goals") or {}
    finished = status == "finished"

    def optional_goal(side: str) -> int | None:
        if not finished:
            return None
        value = goals.get(side)
        return int(value) if value is not None else None

    code = str(league.get("code") or "")
    if not code:
        # API-Football occasionally omits the short league code.
        reverse = {v: k for k, v in league_ids().items()}
        code = reverse.get(int(league["id"]), str(league.get("id") or "")) if str(league.get("id") or "").isdigit() else ""
    return {
        "id": str(fixture.get("id") or f"api-{fixture.get('timestamp', '')}"),
        "api_football_id": fixture.get("id"),
        "league": code,
        "league_name": league.get("name") or code,
        "season": str(league.get("season") or ""),
        "kickoff": str(kickoff),
        "home_team": home,
        "away_team": away,
        "status": status,
        "home_goals": optional_goal("home"),
        "away_goals": optional_goal("away"),
        "referee": fixture.get("referee"),
    }


def fetch_live_fixtures(
    config: Config | None = None,
    *,
    days_back: int | None = None,
    days_ahead: int | None = None,
    leagues: Iterable[str] | None = None,
    client: httpx.Client | None = None,
) -> list[dict[str, Any]]:
    """Fetch fixtures/results from API-Football, respecting the daily quota."""
    cfg = config or CONFIG
    key = cfg.api_football_key or os.getenv("API_FOOTBALL_KEY", "")
    if not key:
        log.warning("API_FOOTBALL_KEY missing: using cached fixtures if present")
        return load_cached_fixtures()

    back = cfg.live_days_back if days_back is None else days_back
    ahead = cfg.live_days_ahead if days_ahead is None else days_ahead
    today = datetime.now(timezone.utc).date()
    params_base = {
        "season": cfg.api_football_season or str(datetime.now(timezone.utc).year),
        "from": (today - timedelta(days=back)).isoformat(),
        "to": (today + timedelta(days=ahead)).isoformat(),
        "timezone": "UTC",
    }
    wanted = set(leagues) if leagues else set(league_ids(cfg))
    normalizer = _normalizer()
    own_client = client is None
    session = client or httpx.Client(timeout=30.0)
    results: list[dict[str, Any]] = []
    try:
        for code, league_id in sorted(league_ids(cfg).items()):
            if wanted and code not in wanted:
                continue
            if remaining("football", cfg.football_quota_floor) <= cfg.football_quota_floor:
                log.warning("API-Football quota at/near floor: stopping after %d fixtures", len(results))
                break
            params = {**params_base, "league": league_id}
            try:
                response = session.get(
                    f"{BASE_URL}/fixtures",
                    headers={"x-apisports-key": key},
                    params=params,
                )
            except httpx.HTTPError as exc:
                log.warning("API-Football request failed for %s: %s", code, type(exc).__name__)
                continue
            meta = {}
            if response.status_code < 400:
                try:
                    meta = (response.json() or {}).get("meta") or {}
                except ValueError:
                    meta = {}
                quota_meta = meta.get("requests") or {}
                try:
                    left = int(quota_meta["remaining"])
                except (KeyError, TypeError, ValueError):
                    left = _header_int(response.headers, "x-ratelimit-requests-remaining")
                try:
                    limit = int(quota_meta["limit"])
                except (KeyError, TypeError, ValueError):
                    limit = _header_int(response.headers, "x-ratelimit-requests-limit")
                record_call("football", remaining_header=left, limit_header=limit)
            else:
                log.warning("API-Football HTTP %s for %s", response.status_code, code)
                record_call("football")
                continue
            try:
                payload = response.json() or {}
            except ValueError:
                payload = {}
            errors = payload.get("errors") or {}
            if isinstance(errors, dict):
                for message in errors.values():
                    log.warning("API-Football: %s", message)
            elif errors:
                log.warning("API-Football: %s", errors)
            for item in payload.get("response") or []:
                parsed = _parse_one(item, normalizer)
                if parsed is not None:
                    results.append(parsed)
        if results:
            cache_fixtures(results)
            if normalizer.report():
                log.warning("Unmatched live team names (used as-is): %s", ", ".join(sorted(normalizer.report())))
        else:
            log.warning("No live fixtures returned; keeping cached copy")
    finally:
        if own_client:
            session.close()
    return results or load_cached_fixtures()


def _header_int(headers: Mapping[str, str], name: str) -> int | None:
    raw = headers.get(name)
    try:
        return int(raw) if raw is not None else None
    except (TypeError, ValueError):
        return None


def main() -> None:
    fixtures = fetch_live_fixtures()
    print(f"Fetched/cached {len(fixtures)} fixtures")
    for fixture in fixtures[:10]:
        print(f"  {fixture['kickoff']} {fixture['home_team']} v {fixture['away_team']} ({fixture['status']})")


if __name__ == "__main__":
    main()
