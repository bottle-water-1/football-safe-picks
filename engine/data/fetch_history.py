"""Download free historical CSVs from football-data.co.uk.

Every download is cached on disk so repeat runs never re-request a file.
No credentials are needed for this source.
"""

from __future__ import annotations

import argparse
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence

from engine.config import CONFIG, RAW_DIR, Config
from engine.logging_config import get_logger

log = get_logger(__name__)

BASE_URL = "https://www.football-data.co.uk/mmz4281/{code}/{league}.csv"
USER_AGENT = "football-value-bet-finder/0.1 (personal research; free data only)"


def season_code(season: str) -> str:
    """'2024' (meaning 2024-25) -> '2425'."""
    start = int(season)
    return f"{start % 100:02d}{(start + 1) % 100:02d}"


def season_label(season: str) -> str:
    try:
        start = int(season)
    except (TypeError, ValueError):
        return str(season)
    return f"{start}-{str(start + 1)[-2:]}"


def current_season_year(now: datetime | None = None) -> int:
    """Football-data season year: 2026 means 2026-27, active from July."""
    moment = now or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.year if moment.month >= 7 else moment.year - 1


def recent_seasons(now: datetime | None = None) -> list[str]:
    """Current and previous football-data seasons, newest first."""
    current = current_season_year(now)
    return [str(current), str(current - 1)]


def season_is_active(now: datetime | None = None) -> bool:
    """True outside the June break, when a 14-day freshness check applies."""
    moment = now or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.month >= 7 or moment.month <= 5


def cached_path(league: str, season: str, dest: Path = RAW_DIR) -> Path:
    return Path(dest) / str(season) / f"{league}.csv"


def download_season(
    league: str,
    season: str,
    dest: Path = RAW_DIR,
    force: bool = False,
    retries: int = 3,
) -> Path | None:
    """Download one league-season CSV, or return the cached copy.

    Returns None (with a warning) when the source does not have that file.
    """
    path = cached_path(league, season, dest)
    if path.exists() and path.stat().st_size > 500 and not force:
        log.debug("Using cached %s %s", league, season)
        return path

    url = BASE_URL.format(code=season_code(season), league=league)
    path.parent.mkdir(parents=True, exist_ok=True)
    for attempt in range(1, retries + 1):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(request, timeout=45) as response:
                payload = response.read()
            if len(payload) < 500:
                raise ValueError(f"suspiciously small CSV ({len(payload)} bytes)")
            path.write_bytes(payload)
            log.info("Downloaded %s %s (%d bytes)", league, season, len(payload))
            return path
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                log.warning("No CSV at source for %s %s (404)", league, season)
                return None
            log.warning("HTTP %s for %s %s, attempt %d/%d", exc.code, league, season, attempt, retries)
        except Exception as exc:
            log.warning(
                "Download failed for %s %s, attempt %d/%d: %s",
                league, season, attempt, retries, type(exc).__name__,
            )
        if attempt < retries:
            time.sleep(2 * attempt)
    log.error("Giving up on %s %s", league, season)
    return None


def download_history(
    leagues: Sequence[str] | None = None,
    seasons: Sequence[str] | None = None,
    dest: Path = RAW_DIR,
    config: Config | None = None,
    force: bool = False,
) -> list[Path]:
    cfg = config or CONFIG
    leagues = list(leagues or cfg.history_leagues)
    seasons = list(seasons or cfg.history_seasons)
    paths: list[Path] = []
    for season in seasons:
        for league in leagues:
            path = download_season(league, season, dest, force)
            if path is not None:
                paths.append(path)
    log.info("Historical CSVs ready: %d of %d requested", len(paths), len(leagues) * len(seasons))
    return paths


def refresh_recent_seasons(
    leagues: Sequence[str] | None = None,
    dest: Path = RAW_DIR,
    config: Config | None = None,
) -> list[Path]:
    """Re-download the current and previous season before every daily run."""
    cfg = config or CONFIG
    seasons = recent_seasons()
    log.info("Refreshing current/previous seasons %s (forced)", ",".join(seasons))
    return download_history(leagues, seasons, dest, cfg, force=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--leagues", default=",".join(CONFIG.history_leagues))
    parser.add_argument("--seasons", default=",".join(CONFIG.history_seasons))
    parser.add_argument("--dest", default=str(RAW_DIR))
    parser.add_argument("--force", action="store_true", help="re-download cached files")
    parser.add_argument(
        "--recent", action="store_true",
        help="force-refresh the current and previous season CSVs",
    )
    args = parser.parse_args()
    leagues = [x.strip() for x in args.leagues.split(",") if x.strip()]
    if args.recent:
        paths = refresh_recent_seasons(leagues, Path(args.dest))
    else:
        paths = download_history(
            leagues,
            [x.strip() for x in args.seasons.split(",") if x.strip()],
            Path(args.dest),
            force=args.force,
        )
    print(f"Downloaded/cached {len(paths)} CSV files")


if __name__ == "__main__":
    main()
