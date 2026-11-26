"""Free-tier The Odds API fetch with monthly quota tracking.

Only configured sports/markets are requested. Unsupported markets are skipped
silently by the API, so BTTS/corners are reported as experimental unless real
quotes arrive. No key or exhausted quota means: use the cached odds file.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping

import httpx

from engine.config import CONFIG, PROCESSED_DIR, Config
from engine.data.clean import TeamNormalizer
from engine.data.quota import record_call, remaining
from engine.logging_config import get_logger

log = get_logger(__name__)

BASE_URL = "https://api.the-odds-api.com/v4"
CACHE_PATH = PROCESSED_DIR / "live_odds.json"
SPORT_KEYS = {
    "E0": "soccer_epl",
    "E1": "soccer_efl_champ",
    "SP1": "soccer_spain_la_liga",
    "D1": "soccer_germany_bundesliga",
    "I1": "soccer_italy_serie_a",
    "F1": "soccer_france_ligue_one",
    "UCL": "soccer_uefa_champs_league",
    "UEL": "soccer_uefa_europa_league",
    "UECL": "soccer_uefa_europa_conference_league",
}


def cache_odds(quotes: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    data = [dict(q) for q in quotes]
    CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    CACHE_PATH.write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")
    return data


def load_cached_odds() -> list[dict[str, Any]]:
    if not CACHE_PATH.exists():
        return []
    try:
        data = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, ValueError) as exc:
        log.warning("Odds cache unreadable: %s", type(exc).__name__)
        return []


def _allowed_sports(config: Config) -> set[str]:
    allowed = set(config.odds_api_sports)
    # Accept "E0:soccer_epl" style entries as well as bare sport keys.
    return {item.partition(":")[2] or item.partition(":")[0] for item in allowed}


def _selection_for_h2h(name: str, home: str, away: str) -> str | None:
    key = name.strip().casefold()
    if key in {"draw", "tie", "draw/tie"}:
        return "draw"
    if key == home.casefold() or name == home:
        return "home"
    if key == away.casefold() or name == away:
        return "away"
    return None


def _quotes_from_event(
    event: Mapping[str, Any], match_id: str | int, home: str, away: str
) -> list[dict[str, Any]]:
    quotes: list[dict[str, Any]] = []
    for bookmaker in event.get("bookmakers") or []:
        bookmaker_name = str(bookmaker.get("title") or bookmaker.get("key") or "unknown")
        for market in bookmaker.get("markets") or []:
            market_key = str(market.get("key") or "")
            for outcome in market.get("outcomes") or []:
                name = str(outcome.get("name") or "")
                try:
                    odds = float(outcome.get("price"))
                except (TypeError, ValueError):
                    continue
                if odds <= 1.0:
                    continue
                selection: str | None = None
                line = 0.0
                db_market = ""
                if market_key == "h2h":
                    db_market = "1x2"
                    selection = _selection_for_h2h(name, home, away)
                elif market_key == "btts":
                    db_market = "btts"
                    selection = "yes" if name.casefold() in {"yes", "y"} else ("no" if name.casefold() in {"no", "n"} else None)
                elif market_key in {"totals", "alternate_totals", "corners", "alternate_corners"}:
                    try:
                        line = float(outcome.get("point"))
                    except (TypeError, ValueError):
                        continue
                    db_market = "ou_corners" if "corner" in market_key or line > 5.5 else "ou_goals"
                    side = "over" if name.casefold().startswith("over") else ("under" if name.casefold().startswith("under") else None)
                    selection = f"{side}_{line:g}" if side else None
                if selection is None:
                    continue
                quotes.append({
                    "match_id": match_id, "bookmaker": bookmaker_name, "market": db_market,
                    "selection": selection, "line": line, "odds": odds, "is_closing": False,
                })
    return quotes


def _header_int(headers: Mapping[str, str], name: str) -> int | None:
    raw = headers.get(name)
    try:
        return int(raw) if raw is not None else None
    except (TypeError, ValueError):
        return None


def _team_normalizer() -> TeamNormalizer:
    """Alias map that resolves Odds API names to the names the models saw."""
    normalizer = TeamNormalizer()
    from engine.data.fetch_fixtures import _normalizer as history_normalizer

    for canonical in set(history_normalizer().aliases.values()):
        normalizer.add_alias(canonical, canonical)
    return normalizer


def request_odds_events(
    config: Config | None = None, *, client: httpx.Client | None = None
) -> list[tuple[str, dict[str, Any]]]:
    """Fetch raw events once; callers can derive both fixtures and quotes."""
    cfg = config or CONFIG
    key = cfg.odds_api_key or os.getenv("ODDS_API_KEY", "")
    if not key:
        log.warning("ODDS_API_KEY missing: using cached odds if present")
        return []
    allowed = _allowed_sports(cfg)
    if not allowed:
        log.warning("No Odds API sports configured")
        return []
    params = {
        "apiKey": key,
        "regions": cfg.odds_api_regions,
        "markets": cfg.odds_api_markets,
        "oddsFormat": "decimal",
        "dateFormat": "iso",
    }
    events: list[tuple[str, dict[str, Any]]] = []
    own_client = client is None
    session = client or httpx.Client(timeout=30.0)
    try:
        for sport in sorted(allowed):
            if remaining("odds", cfg.odds_quota_floor) <= cfg.odds_quota_floor:
                log.warning("Odds API quota at/near floor: stopping after %d events", len(events))
                break
            url = f"{BASE_URL}/sports/{sport}/odds"
            try:
                response = session.get(url, params=params)
            except httpx.HTTPError as exc:
                log.warning("Odds API request failed for %s: %s", sport, type(exc).__name__)
                continue
            record_call(
                "odds",
                remaining_header=_header_int(response.headers, "x-quota-remaining"),
                limit_header=_header_int(response.headers, "x-quota-limit"),
            )
            if response.status_code == 422 and "," in params["markets"]:
                # Free keys often do not unlock btts/corners markets. Retry once
                # with universally available markets instead of losing the day.
                log.warning("Odds API rejected markets %s; retrying with h2h,totals", params["markets"])
                fallback = {**params, "markets": "h2h,totals"}
                try:
                    response = session.get(url, params=fallback)
                except httpx.HTTPError as exc:
                    log.warning("Odds API retry failed for %s: %s", sport, type(exc).__name__)
                    continue
                record_call(
                    "odds",
                    remaining_header=_header_int(response.headers, "x-quota-remaining"),
                    limit_header=_header_int(response.headers, "x-quota-limit"),
                )
            if response.status_code >= 400:
                log.warning("Odds API HTTP %s for %s", response.status_code, sport)
                continue
            try:
                payload = response.json() or []
            except ValueError:
                payload = []
            events.extend((sport, event) for event in payload if isinstance(event, dict))
    finally:
        if own_client:
            session.close()
    return events


def fixtures_from_events(
    events: Iterable[tuple[str, Mapping[str, Any]]], config: Config | None = None
) -> list[dict[str, Any]]:
    """Real upcoming fixtures derived from Odds API events (no invented data)."""
    normalizer = _team_normalizer()
    reverse = {sport: code for code, sport in SPORT_KEYS.items()}
    fixtures: list[dict[str, Any]] = []
    seen: set[str] = set()
    for sport, event in events:
        league = reverse.get(sport)
        if not league:
            continue
        home = normalizer.normalize(str(event.get("home_team") or ""))
        away = normalizer.normalize(str(event.get("away_team") or ""))
        kickoff = str(event.get("commence_time") or "")
        if not home or not away or not kickoff:
            continue
        event_id = str(event.get("id") or f"{sport}-{kickoff}-{home}-{away}")
        if event_id in seen:
            continue
        seen.add(event_id)
        try:
            season = str(datetime.fromisoformat(kickoff.replace("Z", "+00:00")).year)
        except ValueError:
            season = kickoff[:4]
        fixtures.append({
            "id": f"odds-{event_id}", "league": league, "season": season,
            "kickoff": kickoff, "home_team": home, "away_team": away,
            "status": "scheduled", "home_goals": None, "away_goals": None,
            "home_corners": None, "away_corners": None,
            "source": "the-odds-api",
        })
    return fixtures


def fetch_live_odds(
    fixtures: Iterable[Mapping[str, Any]],
    config: Config | None = None,
    *,
    client: httpx.Client | None = None,
    events: Iterable[tuple[str, Mapping[str, Any]]] | None = None,
) -> list[dict[str, Any]]:
    """Fetch current odds for fixtures in the configured free-tier sports."""
    cfg = config or CONFIG
    fixtures = list(fixtures)
    if events is None:
        events = request_odds_events(cfg, client=client)
    events = list(events)
    if not events:
        log.warning("No live odds events available; using cached odds if present")
        return load_cached_odds()

    normalizer = _team_normalizer()
    reverse = {sport: code for code, sport in SPORT_KEYS.items()}
    quotes: list[dict[str, Any]] = []
    for sport, event in events:
        league = reverse.get(sport)
        home = normalizer.normalize(str(event.get("home_team") or ""))
        away = normalizer.normalize(str(event.get("away_team") or ""))
        match = next(
            (
                f for f in fixtures
                if str(f.get("league") or "") == league
                and str(f.get("home_team")) == home and str(f.get("away_team")) == away
            ),
            None,
        )
        if match is None:
            continue
        quotes.extend(_quotes_from_event(event, match.get("id"), home, away))
    if quotes:
        cache_odds(quotes)
    else:
        log.warning("No live odds matched these fixtures; keeping cached copy")
    return quotes or load_cached_odds()


def closing_odds_map(quotes: Iterable[Mapping[str, Any]]) -> dict[tuple[Any, str, str, float], float]:
    result: dict[tuple[Any, str, str, float], float] = {}
    for quote in quotes:
        if not quote.get("is_closing"):
            continue
        key = (quote.get("match_id"), str(quote.get("market")), str(quote.get("selection")), float(quote.get("line") or 0))
        result[key] = float(quote["odds"])
    return result


def main() -> None:
    from engine.data.fetch_fixtures import load_cached_fixtures

    quotes = fetch_live_odds(load_cached_fixtures())
    print(f"Fetched/cached {len(quotes)} odds quotes")


if __name__ == "__main__":
    main()
