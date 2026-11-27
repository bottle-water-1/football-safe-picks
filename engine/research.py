"""Manual research notes: validation, adjustments and provisional/final logic.

Research mode "A" is deliberately manual. The app produces a copyable brief, the
owner pastes it to Claude, and Claude's JSON is pasted back here. Nothing is
invented: an unmatched team is a warning, an absent team entry causes no
adjustment, and a note with no reported absences says exactly that.

``LLMSearchProvider`` exists only as a documented stub; automatic web search is
not built and needs no new API key.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence

import numpy as np
from scipy.stats import poisson

from engine.analysis.calibration import CalibrationTable
from engine.analysis.features import FeatureValue
from engine.analysis.safe_markets import (
    calibrate_probabilities,
    fair_odds,
    market_probabilities,
    safety_score,
)
from engine.config import CONFIG, Config
from engine.data.clean import TeamNormalizer, normalize_key
from engine.db import db
from engine.logging_config import get_logger
from engine.models.goal_model import GoalGrid, dixon_coles_tau

log = get_logger(__name__)

ROLES = frozenset({"goalkeeper", "defender", "midfielder", "attacker"})
STATUSES = frozenset({"out", "doubtful"})
IMPACTS = frozenset({"high", "medium", "low"})
ROTATION_RISKS = frozenset({"none", "possible", "likely"})
CONFIDENCES = frozenset({"high", "medium", "low"})
LINE_TOLERANCE = 1e-9  # comparison only, not a business threshold


# ---------------------------------------------------------------------------
# Parsed note structures
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class MatchRef:
    home: str
    away: str
    league: str
    kickoff: str = ""
    match_id: int | None = None


@dataclass(frozen=True)
class Absence:
    player: str
    role: str
    status: str
    impact: str
    note: str = ""


@dataclass(frozen=True)
class TeamNote:
    absences: tuple[Absence, ...] = ()
    rotation_risk: str = "none"
    tactics: str = ""
    motivation: str = ""


@dataclass(frozen=True)
class MatchFlags:
    derby: bool = False
    european_or_cup_context: str = ""
    lineup_confirmed: bool = False


@dataclass(frozen=True)
class Source:
    title: str
    url: str
    date: str = ""


@dataclass(frozen=True)
class MatchResearch:
    match: MatchRef
    teams: Mapping[str, TeamNote]
    match_flags: MatchFlags
    sources: tuple[Source, ...] = ()
    researcher_confidence: str = "medium"

    def as_dict(self) -> dict[str, Any]:
        return {
            "match": {
                "home": self.match.home, "away": self.match.away, "league": self.match.league
            },
            "teams": {
                name: {
                    "absences": [
                        {
                            "player": a.player, "role": a.role, "status": a.status,
                            "impact": a.impact, "note": a.note,
                        }
                        for a in team.absences
                    ],
                    "rotation_risk": team.rotation_risk,
                    "tactics": team.tactics,
                    "motivation": team.motivation,
                }
                for name, team in self.teams.items()
            },
            "match_flags": {
                "derby": self.match_flags.derby,
                "european_or_cup_context": self.match_flags.european_or_cup_context,
                "lineup_confirmed": self.match_flags.lineup_confirmed,
            },
            "sources": [
                {"title": s.title, "url": s.url, "date": s.date} for s in self.sources
            ],
            "researcher_confidence": self.researcher_confidence,
        }


@dataclass(frozen=True)
class ResearchNote:
    date: str
    matches: tuple[MatchResearch, ...]

    def as_dict(self) -> dict[str, Any]:
        return {"date": self.date, "matches": [m.as_dict() for m in self.matches]}


@dataclass(frozen=True)
class ValidationIssue:
    path: str
    message: str

    def __str__(self) -> str:
        return f"{self.path}: {self.message}"


@dataclass(frozen=True)
class ValidationResult:
    note: ResearchNote | None
    errors: tuple[ValidationIssue, ...] = ()
    warnings: tuple[str, ...] = ()

    @property
    def valid(self) -> bool:
        return self.note is not None and not self.errors


# ---------------------------------------------------------------------------
# Strict validation. All errors are collected; nothing is half-applied.
# ---------------------------------------------------------------------------


def _require_text(value: Any, path: str, errors: list[ValidationIssue]) -> str | None:
    if not isinstance(value, str) or not value.strip():
        errors.append(ValidationIssue(path, "must be a non-empty string"))
        return None
    return value.strip()


def _optional_text(value: Any, path: str, errors: list[ValidationIssue]) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        errors.append(ValidationIssue(path, "must be a string"))
        return ""
    return value.strip()


def _require_choice(
    value: Any, allowed: frozenset[str], path: str, errors: list[ValidationIssue]
) -> str | None:
    text = _require_text(value, path, errors)
    if text is None:
        return None
    if text not in allowed:
        errors.append(ValidationIssue(path, f"must be one of {sorted(allowed)}"))
        return None
    return text


def _require_bool(value: Any, path: str, errors: list[ValidationIssue]) -> bool:
    if not isinstance(value, bool):
        errors.append(ValidationIssue(path, "must be true or false"))
        return False
    return value


def _iso_date(value: Any, path: str, errors: list[ValidationIssue]) -> str | None:
    text = _require_text(value, path, errors)
    if text is None:
        return None
    try:
        datetime.strptime(text, "%Y-%m-%d")
    except ValueError:
        errors.append(ValidationIssue(path, "must be a date in YYYY-MM-DD format"))
        return None
    return text


def _validate_absence(
    raw: Any, path: str, errors: list[ValidationIssue]
) -> Absence | None:
    if not isinstance(raw, Mapping):
        errors.append(ValidationIssue(path, "must be an object"))
        return None
    player = _require_text(raw.get("player"), f"{path}.player", errors)
    role = _require_choice(raw.get("role"), ROLES, f"{path}.role", errors)
    status = _require_choice(raw.get("status"), STATUSES, f"{path}.status", errors)
    impact = _require_choice(raw.get("impact"), IMPACTS, f"{path}.impact", errors)
    note = _optional_text(raw.get("note"), f"{path}.note", errors)
    if None in (player, role, status, impact):
        return None
    return Absence(player, role, status, impact, note)  # type: ignore[arg-type]


def _validate_team(raw: Any, path: str, errors: list[ValidationIssue]) -> TeamNote | None:
    if not isinstance(raw, Mapping):
        errors.append(ValidationIssue(path, "must be an object"))
        return None
    raw_absences = raw.get("absences", [])
    if not isinstance(raw_absences, list):
        errors.append(ValidationIssue(f"{path}.absences", "must be a list"))
        raw_absences = []
    absences = tuple(
        parsed
        for index, item in enumerate(raw_absences)
        if (parsed := _validate_absence(item, f"{path}.absences[{index}]", errors)) is not None
    )
    rotation = _require_choice(
        raw.get("rotation_risk", "none"), ROTATION_RISKS, f"{path}.rotation_risk", errors
    )
    tactics = _optional_text(raw.get("tactics"), f"{path}.tactics", errors)
    motivation = _optional_text(raw.get("motivation"), f"{path}.motivation", errors)
    if rotation is None:
        return None
    return TeamNote(absences, rotation, tactics, motivation)


def _validate_match(
    raw: Any, index: int, errors: list[ValidationIssue]
) -> MatchResearch | None:
    path = f"$.matches[{index}]"
    if not isinstance(raw, Mapping):
        errors.append(ValidationIssue(path, "must be an object"))
        return None
    ref = raw.get("match")
    if not isinstance(ref, Mapping):
        errors.append(ValidationIssue(f"{path}.match", "must be an object"))
        ref = {}
    home = _require_text(ref.get("home"), f"{path}.match.home", errors)
    away = _require_text(ref.get("away"), f"{path}.match.away", errors)
    league = _require_text(ref.get("league"), f"{path}.match.league", errors)

    teams_raw = raw.get("teams")
    if not isinstance(teams_raw, Mapping):
        errors.append(ValidationIssue(f"{path}.teams", "must be an object of team names"))
        teams_raw = {}
    teams: dict[str, TeamNote] = {}
    for name, team_raw in teams_raw.items():
        team_path = f"{path}.teams.{name}"
        if not isinstance(name, str) or not name.strip():
            errors.append(ValidationIssue(f"{path}.teams", "team names must be non-empty strings"))
            continue
        team = _validate_team(team_raw, team_path, errors)
        if team is not None:
            teams[name.strip()] = team

    flags_raw = raw.get("match_flags", {})
    if not isinstance(flags_raw, Mapping):
        errors.append(ValidationIssue(f"{path}.match_flags", "must be an object"))
        flags_raw = {}
    flags = MatchFlags(
        derby=_require_bool(flags_raw.get("derby", False), f"{path}.match_flags.derby", errors),
        european_or_cup_context=_optional_text(
            flags_raw.get("european_or_cup_context"),
            f"{path}.match_flags.european_or_cup_context", errors,
        ),
        lineup_confirmed=_require_bool(
            flags_raw.get("lineup_confirmed", False),
            f"{path}.match_flags.lineup_confirmed", errors,
        ),
    )

    sources_raw = raw.get("sources", [])
    if not isinstance(sources_raw, list):
        errors.append(ValidationIssue(f"{path}.sources", "must be a list"))
        sources_raw = []
    sources: list[Source] = []
    for source_index, source_raw in enumerate(sources_raw):
        source_path = f"{path}.sources[{source_index}]"
        if not isinstance(source_raw, Mapping):
            errors.append(ValidationIssue(source_path, "must be an object"))
            continue
        title = _require_text(source_raw.get("title"), f"{source_path}.title", errors)
        url = _require_text(source_raw.get("url"), f"{source_path}.url", errors)
        date = _iso_date(source_raw.get("date"), f"{source_path}.date", errors)
        if title and url and date:
            sources.append(Source(title, url, date))

    confidence = _require_choice(
        raw.get("researcher_confidence", "medium"),
        CONFIDENCES, f"{path}.researcher_confidence", errors,
    )
    if None in (home, away, league) or confidence is None:
        return None
    return MatchResearch(
        MatchRef(home, away, league), teams, flags, tuple(sources), confidence  # type: ignore[arg-type]
    )


def parse_research_note(
    payload: str | Mapping[str, Any],
    normalizer: TeamNormalizer | None = None,
    config: Config | None = None,
) -> ValidationResult:
    """Validate a Claude note completely. A malformed note is rejected whole."""
    del config  # reserved for future thresholds; validation rules are fixed by spec
    errors: list[ValidationIssue] = []
    warnings: list[str] = []
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except json.JSONDecodeError as exc:
            return ValidationResult(
                None,
                (ValidationIssue("$.json", f"invalid JSON: {exc.msg} at line {exc.lineno}"),),
            )
    if not isinstance(payload, Mapping):
        return ValidationResult(None, (ValidationIssue("$", "must be a JSON object"),))

    note_date = _iso_date(payload.get("date"), "$.date", errors)
    matches_raw = payload.get("matches")
    if not isinstance(matches_raw, list):
        errors.append(ValidationIssue("$.matches", "must be a list"))
        matches_raw = []
    matches = tuple(
        parsed
        for index, item in enumerate(matches_raw)
        if (parsed := _validate_match(item, index, errors)) is not None
    )
    if errors:
        return ValidationResult(None, tuple(errors), tuple(warnings))

    normalizer = normalizer or TeamNormalizer(warn=False)
    for match in matches:
        sides = {
            normalize_key(normalizer.normalize(match.match.home)): "home",
            normalize_key(normalizer.normalize(match.match.away)): "away",
        }
        seen: set[str] = set()
        for name in match.teams:
            key = normalize_key(normalizer.normalize(name))
            if key in sides:
                seen.add(sides[key])
            else:
                warnings.append(
                    f"{match.match.home} vs {match.match.away}: unmatched team {name!r} "
                    "in research note; no adjustment applied for it"
                )
        for side in ("home", "away"):
            if side not in seen:
                team_name = match.match.home if side == "home" else match.match.away
                warnings.append(
                    f"{match.match.home} vs {match.match.away}: no research entry for "
                    f"{team_name}; no adjustment applied for it"
                )
    return ValidationResult(ResearchNote(note_date, matches), tuple(errors), tuple(warnings))  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Adjustments
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class XgAdjustment:
    home_multiplier: float
    away_multiplier: float
    research_penalty: float
    reasons: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()


def _toward_one(value: float, divisor: int) -> float:
    """Halve (or quarter) an effect, keeping >1 multipliers above 1."""
    return 1.0 + (float(value) - 1.0) / float(divisor)


def _absence_factor(absence: Absence, config: Config) -> float:
    if absence.role == "attacker":
        if absence.impact == "high":
            factor = config.adj_attacker_high
        elif absence.impact == "medium":
            factor = config.adj_attacker_medium
        else:
            factor = _toward_one(config.adj_attacker_medium, 2)
    else:
        high = config.adj_goalkeeper_high if absence.role == "goalkeeper" else config.adj_defender_high
        if absence.impact == "high":
            factor = high
        elif absence.impact == "medium":
            factor = _toward_one(high, 2)
        else:
            factor = _toward_one(high, 4)
    return _toward_one(factor, 2) if absence.status == "doubtful" else float(factor)


def _clamp_multiplier(value: float, config: Config) -> float:
    cap = min(0.99, max(0.0, float(config.max_research_adjustment)))
    return float(min(max(value, 1.0 - cap), 1.0 + cap))


def team_entry(
    match_note: MatchResearch,
    side: str,
    normalizer: TeamNormalizer | None = None,
) -> TeamNote | None:
    normalizer = normalizer or TeamNormalizer(warn=False)
    target = normalizer.normalize(match_note.match.home if side == "home" else match_note.match.away)
    key = normalize_key(target)
    for name, team in match_note.teams.items():
        if normalize_key(normalizer.normalize(name)) == key:
            return team
    return None


def adjust_xg(
    match_note: MatchResearch,
    home: str,
    away: str,
    normalizer: TeamNormalizer | None = None,
    config: Config | None = None,
) -> XgAdjustment:
    """Apply the spec's multipliers, then cap the total xG change."""
    del home, away  # sides come from the validated note; kept for call-site clarity
    cfg = config or CONFIG
    normalizer = normalizer or TeamNormalizer(warn=False)
    home_multiplier, away_multiplier = 1.0, 1.0
    penalty = 0.0
    reasons: list[str] = []
    warnings: list[str] = []
    absence_count = 0

    for side in ("home", "away"):
        team = team_entry(match_note, side, normalizer)
        if team is None:
            warnings.append(f"No research entry for the {side} team; no adjustment applied")
            continue
        for absence in team.absences:
            absence_count += 1
            factor = _absence_factor(absence, cfg)
            if absence.role == "attacker":
                home_multiplier *= factor if side == "home" else 1.0
                away_multiplier *= factor if side == "away" else 1.0
                affected = side
            else:
                opponent = "away" if side == "home" else "home"
                if opponent == "home":
                    home_multiplier *= factor
                else:
                    away_multiplier *= factor
                affected = opponent
            detail = f" ({absence.note})" if absence.note else ""
            reasons.append(
                f"{absence.player} {absence.role} {absence.status} ({absence.impact})"
                f"{detail}: {side} xG factor {factor:.2f} applied to {affected} xG"
            )
        if team.rotation_risk == "likely":
            home_multiplier *= cfg.adj_rotation_likely
            away_multiplier *= cfg.adj_rotation_likely
            penalty += cfg.research_penalty_rotation
            reasons.append("Likely rotation: both teams' xG shrunk toward average and penalty added")
        if not match_note.match_flags.lineup_confirmed:
            penalty += cfg.research_penalty_unconfirmed_lineup
            reasons.append("Lineup not confirmed in the research note: small penalty added")
    if match_note.researcher_confidence == "low":
        penalty += cfg.research_penalty_low_confidence
        reasons.append("Researcher confidence low: additional penalty added")
    elif match_note.researcher_confidence == "medium":
        penalty += cfg.research_penalty_medium_confidence
    if absence_count == 0:
        reasons.append("No absences reported in the research notes")

    return XgAdjustment(
        home_multiplier=_clamp_multiplier(home_multiplier, cfg),
        away_multiplier=_clamp_multiplier(away_multiplier, cfg),
        research_penalty=float(min(max(penalty, 0.0), max(0.0, cfg.max_research_penalty))),
        reasons=tuple(reasons),
        warnings=tuple(warnings),
    )


def rescale_grid(
    grid: GoalGrid,
    home_multiplier: float,
    away_multiplier: float,
    config: Config | None = None,
) -> GoalGrid:
    """Rebuild the score grid from adjusted expected goals, keeping rho."""
    cfg = config or CONFIG
    lh = max(1e-6, float(grid.lambda_home) * float(home_multiplier))
    la = max(1e-6, float(grid.lambda_away) * float(away_multiplier))
    size = int(cfg.max_goals_grid) + 1
    index = np.arange(size)
    adjusted = np.outer(poisson.pmf(index, lh), poisson.pmf(index, la))
    for x in range(min(2, size)):
        for y in range(min(2, size)):
            adjusted[x, y] *= dixon_coles_tau(x, y, lh, la, grid.rho)
    total = adjusted.sum()
    if not np.isfinite(total) or total <= 0:
        raise ValueError("Adjusted goal grid is invalid")
    adjusted /= total
    return GoalGrid(adjusted, lh, la, grid.rho)


def match_identity(
    home: str, away: str, normalizer: TeamNormalizer | None = None
) -> str:
    normalizer = normalizer or TeamNormalizer(warn=False)
    return f"{normalize_key(normalizer.normalize(home))}|{normalize_key(normalizer.normalize(away))}"


# ---------------------------------------------------------------------------
# Picks and application
# ---------------------------------------------------------------------------


@dataclass(frozen=True, eq=False)
class ResearchablePick:
    """A provisional pick carrying everything needed to recompute after a note."""

    match: MatchRef
    market: str
    selection: str
    line: float
    grid: GoalGrid
    calibrated_prob: float
    raw_prob: float
    fair_odds: float
    safety_score: float
    features: Mapping[str, FeatureValue] = field(default_factory=dict)
    odds: Mapping[str, float] | None = None
    base_rates: Mapping[str, float] | None = None
    calibration_tables: Mapping[str, CalibrationTable] = field(default_factory=dict)
    stage: str = "provisional"
    research_penalty: float = 0.0
    volatility_penalty: float = 0.0
    sample_size: int = 0
    disputed: bool = False
    penalties: Mapping[str, float] = field(default_factory=dict)
    model_version: str = field(default_factory=lambda: CONFIG.model_version)
    calibration_version: str = ""
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    reasons: tuple[str, ...] = ()
    risks: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    adjustment: XgAdjustment | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "match": {
                "home": self.match.home, "away": self.match.away,
                "league": self.match.league, "kickoff": self.match.kickoff,
                "match_id": self.match.match_id,
            },
            "market": self.market, "selection": self.selection, "line": self.line,
            "xg_home": self.grid.lambda_home, "xg_away": self.grid.lambda_away,
            "raw_prob": self.raw_prob, "calibrated_prob": self.calibrated_prob,
            "fair_odds": self.fair_odds, "safety_score": self.safety_score,
            "stage": self.stage, "research_penalty": self.research_penalty,
            "volatility_penalty": self.volatility_penalty,
            "reasons": list(self.reasons), "risks": list(self.risks),
            "warnings": list(self.warnings),
            "sample_size": int(self.sample_size), "disputed": self.disputed,
            "penalties": dict(self.penalties), "model_version": self.model_version,
            "calibration_version": self.calibration_version, "created_at": self.created_at,
        }


def _find_match_note(
    pick: ResearchablePick, note: ResearchNote, normalizer: TeamNormalizer
) -> MatchResearch | None:
    identity = match_identity(pick.match.home, pick.match.away, normalizer)
    league = normalize_key(pick.match.league)
    for match_note in note.matches:
        note_identity = match_identity(match_note.match.home, match_note.match.away, normalizer)
        if identity == note_identity and normalize_key(match_note.match.league) == league:
            return match_note
    return None


def is_final(pick: ResearchablePick, config: Config | None = None) -> bool:
    """With REQUIRE_RESEARCH=true, only researched picks can be final."""
    cfg = config or CONFIG
    return pick.stage == "final" or not cfg.require_research


def apply_research_note(
    pick: ResearchablePick,
    note: ResearchNote,
    normalizer: TeamNormalizer | None = None,
    config: Config | None = None,
) -> ResearchablePick:
    """Recompute, recalibrate and promote a pick when a note matches."""
    cfg = config or CONFIG
    normalizer = normalizer or TeamNormalizer(warn=False)
    match_note = _find_match_note(pick, note, normalizer)
    if match_note is None:
        return replace(
            pick,
            warnings=pick.warnings + (
                "No research note matched this match; pick stays Provisional.",
            ),
        )
    adjustment = adjust_xg(match_note, pick.match.home, pick.match.away, normalizer, cfg)
    new_grid = rescale_grid(
        pick.grid, adjustment.home_multiplier, adjustment.away_multiplier, cfg
    )
    probabilities = market_probabilities(
        new_grid, pick.features, odds=pick.odds, base_rates=pick.base_rates, config=cfg
    )
    calibrated = calibrate_probabilities(probabilities, pick.calibration_tables)
    row = next(
        (
            item for item in calibrated
            if item.market == pick.market and item.selection == pick.selection
            and abs(item.line - pick.line) <= LINE_TOLERANCE
        ),
        None,
    )
    if row is None or row.calibrated_prob is None:
        return replace(
            pick,
            warnings=pick.warnings + (
                "Research could not recompute this selection; kept Provisional.",
            ),
        )
    probability = float(row.calibrated_prob)
    return replace(
        pick,
        grid=new_grid,
        raw_prob=row.probability,
        calibrated_prob=probability,
        fair_odds=fair_odds(probability),
        safety_score=safety_score(
            probability,
            sample_size=row.sample_size,
            disputed=row.disputed,
            config=cfg,
            research_penalty=adjustment.research_penalty,
            volatility_penalty=pick.volatility_penalty,
        ),
        stage="final",
        research_penalty=adjustment.research_penalty,
        sample_size=row.sample_size,
        disputed=row.disputed,
        penalties={**pick.penalties, "research": adjustment.research_penalty},
        reasons=pick.reasons + adjustment.reasons,
        risks=pick.risks + adjustment.warnings,
        warnings=pick.warnings + adjustment.warnings,
        adjustment=adjustment,
    )


def apply_research_notes(
    picks: Sequence[ResearchablePick],
    note: ResearchNote,
    normalizer: TeamNormalizer | None = None,
    config: Config | None = None,
) -> list[ResearchablePick]:
    """Apply one pasted note to a slate of picks and re-rank by safety score."""
    updated = [apply_research_note(pick, note, normalizer, config) for pick in picks]
    return sorted(updated, key=lambda pick: pick.safety_score, reverse=True)


# ---------------------------------------------------------------------------
# Persistence (service key stays in the backend)
# ---------------------------------------------------------------------------


def save_research_note(
    note: ResearchNote,
    match_ids: Mapping[str, int],
    normalizer: TeamNormalizer | None = None,
    config: Config | None = None,
) -> int:
    """Store each validated match note; returns the number of rows written."""
    normalizer = normalizer or TeamNormalizer(warn=False)
    rows: list[dict[str, Any]] = []
    for match_note in note.matches:
        identity = match_identity(match_note.match.home, match_note.match.away, normalizer)
        match_id = match_ids.get(identity)
        if match_id is None:
            log.warning(
                "No match_id for research note %s; note not stored for that match", identity
            )
            continue
        rows.append({
            "match_id": int(match_id),
            "note_date": note.date,
            "payload": match_note.as_dict(),
            "researcher_confidence": match_note.researcher_confidence,
        })
    if rows:
        db(config).insert(
            "research_notes", rows, upsert=True, on_conflict="match_id,note_date"
        )
    return len(rows)


def load_research_note(
    match_id: int, note_date: str, config: Config | None = None
) -> ResearchNote | None:
    rows = db(config).select(
        "research_notes", filters={"match_id": int(match_id), "note_date": note_date}, limit=1
    )
    if not rows:
        return None
    payload = rows[0].get("payload")
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except json.JSONDecodeError:
            log.warning("Stored research note for match %s is malformed", match_id)
            return None
    result = parse_research_note(payload)
    return result.note


class ResearchProvider:
    """Swappable interface; only the manual implementation is built."""

    name = "base"

    def research(self, shortlist: Sequence[MatchRef]) -> list[ResearchNote]:
        raise NotImplementedError


class ManualProvider(ResearchProvider):
    """Reads notes already validated and pasted into the app."""

    name = "manual"

    def __init__(self, notes: Sequence[ResearchNote] = ()) -> None:
        self.notes = tuple(notes)

    def research(self, shortlist: Sequence[MatchRef]) -> list[ResearchNote]:
        del shortlist  # notes are supplied by the owner, not fetched
        return list(self.notes)


class LLMSearchProvider(ResearchProvider):
    """Documented stub. Automatic web search is NOT built; no API key is needed."""

    name = "llm_search"

    def research(self, shortlist: Sequence[MatchRef]) -> list[ResearchNote]:
        raise NotImplementedError(
            "Automatic LLM research is intentionally not implemented. "
            "Use the manual brief -> paste JSON workflow instead."
        )
