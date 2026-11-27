"""Team-name normalization and cleaning of football-data.co.uk CSV files.

Missing columns are tolerated: every optional field becomes nullable instead of
breaking the import. Unmatched team names are reported, never silently merged.
"""

from __future__ import annotations

import json
import re
import unicodedata
import warnings
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Mapping

import numpy as np
import pandas as pd

from engine.config import Config
from engine.data.fetch_history import season_label

ALIASES_PATH = Path(__file__).with_name("aliases.json")

KNOWN_BOOKMAKERS = ("B365", "BW", "PS", "WH", "IW", "VC", "Avg", "Max", "BF", "SB")
GOALS_LINE_MAX = 5.5  # lines above this in CSV column names are corner lines


class UnmatchedTeamWarning(UserWarning):
    """Raised when a source team name has no canonical alias."""


def normalize_key(name: object) -> str:
    """Lowercase, accent-free, punctuation-free key for name matching."""
    text = unicodedata.normalize("NFKD", str(name)).encode("ascii", "ignore").decode()
    text = text.lower().replace("&", " and ")
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


class TeamNormalizer:
    """Maps source names to canonical names using one alias table.

    Unmatched names are collected in ``unmatched`` and can be reported with
    ``report()``; callers decide whether to warn immediately or in aggregate.
    """

    def __init__(
        self,
        aliases: Mapping[str, str] | None = None,
        path: Path = ALIASES_PATH,
        warn: bool = False,
    ) -> None:
        raw = dict(aliases) if aliases is not None else json.loads(path.read_text(encoding="utf-8"))
        self.aliases: dict[str, str] = {normalize_key(k): v for k, v in raw.items()}
        self.unmatched: set[str] = set()
        self.warn = warn

    def normalize(self, name: object) -> str:
        display = re.sub(r"\s+", " ", str(name)).strip()
        key = normalize_key(display)
        if key in self.aliases:
            return self.aliases[key]
        self.unmatched.add(display)
        if self.warn:
            warnings.warn(
                f"Unmatched team name {display!r}: using it as-is. "
                "Add an alias to engine/data/aliases.json if this is a duplicate.",
                UnmatchedTeamWarning,
                stacklevel=2,
            )
        return display

    def add_alias(self, variant: str, canonical: str) -> None:
        self.aliases[normalize_key(variant)] = canonical

    def report(self) -> list[str]:
        return sorted(self.unmatched)


@dataclass
class HistoryFrame:
    """Tidy matches plus long-form historical odds."""

    matches: pd.DataFrame
    odds: pd.DataFrame
    unmatched: list[str] = field(default_factory=list)


def _numeric(frame: pd.DataFrame, column: str) -> pd.Series:
    if column not in frame.columns:
        return pd.Series(np.nan, index=frame.index, dtype="float64")
    return pd.to_numeric(frame[column], errors="coerce")


def _text(frame: pd.DataFrame, column: str) -> pd.Series:
    if column not in frame.columns:
        return pd.Series(pd.NA, index=frame.index, dtype="string")
    return frame[column].astype("string")


def _odds_columns(frame: pd.DataFrame) -> list[tuple[int, str, str, str, float | None, bool]]:
    """Find (row, bookmaker, market, selection, line, closing) odds records."""
    found: list[tuple[int, str, str, str, float | None, bool]] = []
    columns = list(frame.columns)
    for bookmaker in KNOWN_BOOKMAKERS:
        for closing in (False, True):
            infix = "C" if closing else ""
            for code, selection in (("H", "home"), ("D", "draw"), ("A", "away")):
                col = f"{bookmaker}{infix}{code}"
                if col in columns:
                    found.extend((i, bookmaker, "1x2", selection, 0.0, closing) for i in range(len(frame)))
            for yes_no, selection in (("Yes", "yes"), ("No", "no")):
                col = f"{bookmaker}{infix}BTTS{yes_no}"
                if col in columns:
                    found.extend((i, bookmaker, "btts", selection, 0.0, closing) for i in range(len(frame)))
        # Over/under columns: B365>2.5, B365<2.5, B365C>2.5, ...
        for col in columns:
            match = re.fullmatch(rf"{re.escape(bookmaker)}(C)?([<>])([0-9]+\.[0-9]+)", col)
            if not match:
                continue
            closing = match.group(1) == "C"
            direction, line_text = match.group(2), match.group(3)
            line = float(line_text)
            market = "ou_goals" if line <= GOALS_LINE_MAX else "ou_corners"
            selection = f"{'over' if direction == '>' else 'under'}_{line:g}"
            found.extend((i, bookmaker, market, selection, line, closing) for i in range(len(frame)))
    return found


def _extract_odds(raw: pd.DataFrame, match_keys: pd.Series) -> pd.DataFrame:
    records = _odds_columns(raw)
    if not records:
        return pd.DataFrame(
            columns=["match_key", "bookmaker", "market", "selection", "line", "odds", "is_closing"]
        )
    rows: list[dict[str, object]] = []
    for row, bookmaker, market, selection, line, closing in records:
        if market == "1x2":
            code = {"home": "H", "draw": "D", "away": "A"}[selection]
            value = raw.iloc[row].get(f"{bookmaker}{'C' if closing else ''}{code}")
        elif market == "btts":
            value = raw.iloc[row].get(
                f"{bookmaker}{'C' if closing else ''}BTTS{'Yes' if selection == 'yes' else 'No'}"
            )
        else:
            value = raw.iloc[row].get(f"{bookmaker}{'C' if closing else ''}{'>' if selection.startswith('over') else '<'}{line}")
        try:
            odds = float(value)
        except (TypeError, ValueError):
            continue
        if not np.isfinite(odds) or odds <= 1.0:
            continue
        rows.append(
            {
                "match_key": match_keys.iloc[row],
                "bookmaker": bookmaker,
                "market": market,
                "selection": selection,
                "line": line,
                "odds": odds,
                "is_closing": closing,
            }
        )
    return pd.DataFrame.from_records(rows)


def load_history_csv(
    path: Path,
    league: str | None = None,
    season: str | None = None,
    normalizer: TeamNormalizer | None = None,
) -> HistoryFrame:
    """Read one historical CSV into tidy matches + long-form odds."""
    path = Path(path)
    league = league or path.stem
    season = season or path.parent.name
    normalizer = normalizer or TeamNormalizer()
    raw = pd.read_csv(path, encoding="latin-1", low_memory=False)

    dates = pd.to_datetime(_text(raw, "Date"), format="%d/%m/%Y", errors="coerce")
    home = _text(raw, "HomeTeam").map(normalizer.normalize)
    away = _text(raw, "AwayTeam").map(normalizer.normalize)
    match_keys = pd.Series(
        [f"{league}|{season}|{i}" for i in range(len(raw))], index=raw.index, dtype="string"
    )

    matches = pd.DataFrame(
        {
            "match_key": match_keys,
            "league_code": league,
            "season": season_label(season),
            "kickoff": dates,
            "home_team": home,
            "away_team": away,
            "referee": _text(raw, "Referee"),
            "home_goals": _numeric(raw, "FTHG").astype("Int64"),
            "away_goals": _numeric(raw, "FTAG").astype("Int64"),
            "home_first_half_goals": _numeric(raw, "HTHG").astype("Int64"),
            "away_first_half_goals": _numeric(raw, "HTAG").astype("Int64"),
            "home_shots_on_target": _numeric(raw, "HST").astype("Int64"),
            "away_shots_on_target": _numeric(raw, "AST").astype("Int64"),
            "home_corners": _numeric(raw, "HC").astype("Int64"),
            "away_corners": _numeric(raw, "AC").astype("Int64"),
            "home_fouls": _numeric(raw, "HF").astype("Int64"),
            "away_fouls": _numeric(raw, "AF").astype("Int64"),
            "home_yellows": _numeric(raw, "HY").astype("Int64"),
            "away_yellows": _numeric(raw, "AY").astype("Int64"),
            "home_reds": _numeric(raw, "HR").astype("Int64"),
            "away_reds": _numeric(raw, "AR").astype("Int64"),
            "home_xg": _numeric(raw, "HxG"),
            "away_xg": _numeric(raw, "AxG"),
        }
    )
    matches = matches.dropna(subset=["kickoff", "home_team", "away_team"]).copy()
    valid_keys = set(matches["match_key"])
    odds = _extract_odds(raw, match_keys)
    odds = odds[odds["match_key"].isin(valid_keys)].copy()
    return HistoryFrame(matches=matches.reset_index(drop=True), odds=odds, unmatched=normalizer.report())


def load_all_history(
    paths: Iterable[Path],
    normalizer: TeamNormalizer | None = None,
    config: Config | None = None,
) -> HistoryFrame:
    """Load many CSVs into one HistoryFrame with unique match keys."""
    normalizer = normalizer or TeamNormalizer()
    match_frames: list[pd.DataFrame] = []
    odds_frames: list[pd.DataFrame] = []
    for path in paths:
        frame = load_history_csv(path, normalizer=normalizer)
        if frame.matches.empty:
            continue
        match_frames.append(frame.matches)
        odds_frames.append(frame.odds)
    matches = (
        pd.concat(match_frames, ignore_index=True)
        if match_frames
        else pd.DataFrame(columns=["match_key", "league_code", "season", "kickoff"])
    )
    odds = (
        pd.concat(odds_frames, ignore_index=True)
        if odds_frames
        else pd.DataFrame(columns=["match_key", "bookmaker", "market", "selection"])
    )
    return HistoryFrame(matches=matches, odds=odds, unmatched=normalizer.report())
