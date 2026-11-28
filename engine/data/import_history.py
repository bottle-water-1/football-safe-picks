"""Import football-data.co.uk history into Supabase (or a local CSV fallback)."""

from __future__ import annotations

import argparse
import json
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

import pandas as pd

from engine.config import CONFIG, PROCESSED_DIR, Config
from engine.data.clean import HistoryFrame, TeamNormalizer, load_all_history
from engine.data.fetch_history import cached_path, download_history, season_is_active
from engine.db import db, is_available
from engine.logging_config import get_logger

log = get_logger(__name__)

LEAGUE_INFO = {
    "E0": ("Premier League", "England"),
    "E1": ("Championship", "England"),
    "SP1": ("La Liga", "Spain"),
    "SP2": ("Segunda Division", "Spain"),
    "D1": ("Bundesliga", "Germany"),
    "D2": ("2. Bundesliga", "Germany"),
    "I1": ("Serie A", "Italy"),
    "I2": ("Serie B", "Italy"),
    "F1": ("Ligue 1", "France"),
    "F2": ("Ligue 2", "France"),
    "UCL": ("UEFA Champions League", "Europe"),
    "UEL": ("UEFA Europa League", "Europe"),
    "UECL": ("UEFA Europa Conference League", "Europe"),
}


def sanity_stats(frame: HistoryFrame) -> dict[str, Any]:
    """Row counts, missing values and odds coverage; also printed to stdout."""
    matches = frame.matches
    by_league_season = (
        matches.groupby(["league_code", "season"], dropna=False).size().to_dict()
        if not matches.empty
        else {}
    )
    key_columns = [
        "kickoff", "home_goals", "away_goals", "home_first_half_goals",
        "away_first_half_goals", "home_shots_on_target", "away_shots_on_target",
        "home_corners", "away_corners", "home_fouls", "away_fouls",
        "home_xg", "away_xg", "referee",
    ]
    missing = {
        col: int(matches[col].isna().sum()) if col in matches.columns else len(matches)
        for col in key_columns
    }
    odds_by_market = frame.odds.groupby("market").size().to_dict() if not frame.odds.empty else {}
    odds_by_bookmaker = frame.odds.groupby("bookmaker").size().to_dict() if not frame.odds.empty else {}
    stats: dict[str, Any] = {
        "matches_total": int(len(matches)),
        "matches_per_league_season": {
            f"{league}/{season}": int(count) for (league, season), count in sorted(by_league_season.items())
        },
        "missing_values": missing,
        "odds_total": int(len(frame.odds)),
        "odds_by_market": {str(k): int(v) for k, v in sorted(odds_by_market.items())},
        "odds_by_bookmaker": {str(k): int(v) for k, v in sorted(odds_by_bookmaker.items())},
        "unmatched_team_names": frame.unmatched,
    }
    print("\n=== History sanity stats ===")
    print(f"Matches: {stats['matches_total']}")
    for key, count in stats["matches_per_league_season"].items():
        print(f"  {key}: {count}")
    print("Missing values:")
    for key, count in missing.items():
        print(f"  {key}: {count}")
    print(f"Odds rows: {stats['odds_total']}")
    for key, count in stats["odds_by_market"].items():
        print(f"  {key}: {count}")
    print(f"Unmatched team names (used as-is): {len(frame.unmatched)}")
    for name in frame.unmatched[:20]:
        print(f"  ! {name}")
    if len(frame.unmatched) > 20:
        print(f"  ... and {len(frame.unmatched) - 20} more")
    return stats


def _write_local_snapshot(
    frame: HistoryFrame, stats: dict[str, Any], *, warn: bool = True
) -> None:
    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    frame.matches.to_csv(PROCESSED_DIR / "history_matches.csv", index=False)
    frame.odds.to_csv(PROCESSED_DIR / "history_odds.csv", index=False)
    (PROCESSED_DIR / "import_stats.json").write_text(
        json.dumps(stats, indent=2, default=str), encoding="utf-8"
    )
    if warn:
        log.warning("Supabase unavailable or schema missing: saved history locally in %s", PROCESSED_DIR)


def _kickoff_key(value: Any) -> str:
    ts = pd.Timestamp(value)
    if ts.tzinfo is None:
        ts = ts.tz_localize(timezone.utc)
    return ts.tz_convert(timezone.utc).isoformat()


def _select_all(table: str, columns: str, order: str | None = None, page: int = 1000) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    while True:
        batch = db().select(table, columns=columns, limit=page, offset=len(rows), order=order)
        rows.extend(batch)
        if len(batch) < page:
            return rows


def _import_to_db(frame: HistoryFrame) -> None:
    """Upsert leagues, teams, aliases, matches and historical odds via PostgREST."""
    client = db()
    league_rows = [
        {"code": code, "name": LEAGUE_INFO.get(code, (code, None))[0], "country": LEAGUE_INFO.get(code, (None, None))[1]}
        for code in sorted(set(frame.matches["league_code"]))
    ]
    client.insert("leagues", league_rows, upsert=True, on_conflict="code")
    league_ids = {row["code"]: row["id"] for row in _select_all("leagues", "id,code")}

    pairs = pd.concat(
        [
            frame.matches[["league_code", "home_team"]].rename(columns={"home_team": "team"}),
            frame.matches[["league_code", "away_team"]].rename(columns={"away_team": "team"}),
        ],
        ignore_index=True,
    )
    team_pairs = sorted(set(map(tuple, pairs.dropna().itertuples(index=False, name=None))))
    team_rows = [
        {"name": name, "league_id": league_ids[code]} for code, name in team_pairs
    ]
    created = client.insert(
        "teams", team_rows, upsert=True, on_conflict="name,league_id", returning=True
    )
    team_ids = {(row["league_id"], row["name"]): row["id"] for row in created}
    if len(team_ids) < len(team_rows):
        existing = _select_all("teams", "id,name,league_id")
        team_ids.update({(row["league_id"], row["name"]): row["id"] for row in existing})

    canonical_to_id: dict[str, int] = {}
    for (_league_id, name), team_id in team_ids.items():
        canonical_to_id.setdefault(name, team_id)
    client.insert(
        "team_aliases",
        [
            {"alias": key, "team_id": canonical_to_id[value]}
            for key, value in TeamNormalizer().aliases.items()
            if value in canonical_to_id
        ],
        upsert=True,
        on_conflict="alias",
    )

    match_rows: list[dict[str, Any]] = []
    for row in frame.matches.itertuples(index=False):
        def optional_int(value: Any) -> int | None:
            return None if pd.isna(value) else int(value)

        match_rows.append(
            {
                "league_id": league_ids[row.league_code],
                "season": row.season,
                "kickoff": _kickoff_key(row.kickoff),
                "home_team_id": team_ids[(league_ids[row.league_code], row.home_team)],
                "away_team_id": team_ids[(league_ids[row.league_code], row.away_team)],
                "referee": None if pd.isna(row.referee) else str(row.referee),
                "status": "finished" if pd.notna(row.home_goals) else "scheduled",
                "home_goals": optional_int(row.home_goals),
                "away_goals": optional_int(row.away_goals),
                "home_corners": optional_int(row.home_corners),
                "away_corners": optional_int(row.away_corners),
                "home_fouls": optional_int(row.home_fouls),
                "away_fouls": optional_int(row.away_fouls),
                "home_yellows": optional_int(row.home_yellows),
                "away_yellows": optional_int(row.away_yellows),
                "home_reds": optional_int(row.home_reds),
                "away_reds": optional_int(row.away_reds),
                "home_xg": None if pd.isna(row.home_xg) else float(row.home_xg),
                "away_xg": None if pd.isna(row.away_xg) else float(row.away_xg),
            }
        )
    client.insert(
        "matches",
        match_rows,
        upsert=True,
        on_conflict="league_id,kickoff,home_team_id,away_team_id",
    )

    natural_to_id = {
        (
            row["league_id"], _kickoff_key(row["kickoff"]),
            row["home_team_id"], row["away_team_id"],
        ): row["id"]
        for row in _select_all("matches", "id,league_id,kickoff,home_team_id,away_team_id")
    }
    key_to_id: dict[str, int] = {}
    for row in frame.matches.itertuples(index=False):
        natural = (
            league_ids[row.league_code], _kickoff_key(row.kickoff),
            team_ids[(league_ids[row.league_code], row.home_team)],
            team_ids[(league_ids[row.league_code], row.away_team)],
        )
        if natural in natural_to_id:
            key_to_id[row.match_key] = natural_to_id[natural]

    odds_rows = [
        {
            "match_id": key_to_id[row.match_key],
            "bookmaker": str(row.bookmaker),
            "market": str(row.market),
            "selection": str(row.selection),
            "line": float(row.line) if pd.notna(row.line) else 0.0,
            "odds": float(row.odds),
            "is_closing": bool(row.is_closing),
        }
        for row in frame.odds.itertuples(index=False)
        if row.match_key in key_to_id
    ]
    client.insert(
        "odds",
        odds_rows,
        upsert=True,
        on_conflict="match_id,bookmaker,market,selection,line,is_closing",
    )
    log.info("Upserted %d matches and %d odds rows", len(match_rows), len(odds_rows))


def import_history(
    paths: list[Path] | None = None,
    config: Config | None = None,
    use_db: bool = True,
) -> dict[str, Any]:
    """Download (if needed), clean, import, and print sanity stats."""
    cfg = config or CONFIG
    paths = paths or download_history(config=cfg)
    normalizer = TeamNormalizer()
    frame = load_all_history(paths, normalizer=normalizer, config=cfg)
    stats = sanity_stats(frame)
    wrote_local = False
    if use_db and is_available(cfg):
        try:
            _import_to_db(frame)
            stats["storage"] = "supabase"
        except Exception as exc:
            log.error("Supabase import failed (%s); keeping local snapshot", type(exc).__name__)
            _write_local_snapshot(frame, stats)
            wrote_local = True
            stats["storage"] = "local-csv-fallback"
            stats["storage_error"] = str(exc)[:300]
    else:
        stats["storage"] = "local-csv-fallback"
    # Backtests replay from local CSVs even when Supabase import succeeds.
    if not wrote_local:
        _write_local_snapshot(frame, stats, warn=False)
    return stats


def history_summary(
    paths: list[Path] | None = None, config: Config | None = None
) -> dict[str, Any]:
    """Seasons present and the newest match date per league in the CSV history."""
    cfg = config or CONFIG
    paths = paths or download_history(config=cfg)
    frame = load_all_history(paths, normalizer=TeamNormalizer(warn=False), config=cfg)
    matches = frame.matches
    if matches.empty or "kickoff" not in matches.columns:
        return {"seasons": [], "newest_by_league": {}}
    kickoff = pd.to_datetime(matches["kickoff"], utc=True, errors="coerce")
    frame = matches.assign(_kickoff=kickoff).dropna(subset=["_kickoff"])
    newest = (
        frame.groupby("league_code")["_kickoff"].max().dt.date.astype(str).to_dict()
        if not frame.empty else {}
    )
    return {
        "seasons": sorted(str(value) for value in frame["season"].dropna().unique()),
        "newest_by_league": {str(k): str(v) for k, v in sorted(newest.items())},
    }


def cached_history_paths(
    leagues: Sequence[str] | None = None,
    seasons: Sequence[str] | None = None,
    config: Config | None = None,
) -> list[Path]:
    """Existing local CSVs only; useful for tests and offline checks."""
    cfg = config or CONFIG
    paths = [
        cached_path(league, season)
        for season in (seasons or cfg.history_seasons)
        for league in (leagues or cfg.history_leagues)
    ]
    return [path for path in paths if path.exists()]


def check_history_freshness(
    summary: Mapping[str, Any],
    now: datetime | None = None,
    max_age_days: int = 14,
) -> dict[str, Any]:
    """Fail when the season is active and the newest match is too old."""
    moment = now or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    dates = [date.fromisoformat(value) for value in summary.get("newest_by_league", {}).values()]
    if not dates:
        raise RuntimeError("No history CSVs were loaded; cannot check freshness")
    newest = max(dates)
    age_days = (moment.date() - newest).days
    active = season_is_active(moment)
    fresh = (not active) or age_days <= max_age_days
    result = {
        "newest_match": newest.isoformat(),
        "age_days": age_days,
        "season_active": active,
        "max_age_days": max_age_days,
        "fresh": fresh,
    }
    if not fresh:
        raise RuntimeError(
            f"History is stale during the season: newest match {newest.isoformat()} "
            f"is {age_days} days old (limit {max_age_days})."
        )
    return result


def _print_history_summary(summary: dict[str, Any]) -> None:
    print("Seasons in history: " + ", ".join(summary["seasons"]))
    print("Newest match per league (UTC):")
    for league, value in summary["newest_by_league"].items():
        print(f"  {league}: {value}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--leagues", default=",".join(CONFIG.history_leagues))
    parser.add_argument("--seasons", default=",".join(CONFIG.history_seasons))
    parser.add_argument("--local-only", action="store_true", help="skip Supabase and write CSVs")
    parser.add_argument("--no-download", action="store_true", help="use cached CSVs only")
    parser.add_argument("--summary", action="store_true", help="print season coverage and exit")
    parser.add_argument(
        "--check-fresh", action="store_true",
        help="with --summary, fail if the newest match is over 14 days old in season",
    )
    args = parser.parse_args()
    leagues = [x.strip() for x in args.leagues.split(",") if x.strip()]
    seasons = [x.strip() for x in args.seasons.split(",") if x.strip()]
    if args.summary:
        paths = cached_history_paths(leagues, seasons) if args.no_download else download_history(leagues, seasons)
        summary = history_summary(paths)
        _print_history_summary(summary)
        if args.check_fresh:
            check = check_history_freshness(summary)
            print(
                f"Freshness: newest match {check['newest_match']} "
                f"({check['age_days']} day(s) old, season_active={check['season_active']})"
            )
        return
    paths = None if args.no_download else download_history(leagues, seasons)
    import_history(paths, use_db=not args.local_only)


if __name__ == "__main__":
    main()
