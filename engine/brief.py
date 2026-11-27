"""Copyable text brief for the manual research step.

The app knows form, H2H, goal patterns, standings and market anchoring. It does
not know injuries, lineups or tactics from free data, so it asks the owner to
paste this brief into a Claude chat and paste the returned JSON back.
"""

from __future__ import annotations

from typing import Sequence

from engine.config import CONFIG, Config
from engine.research import ResearchablePick

RESEARCH_JSON_SCHEMA = """{
  "date": "YYYY-MM-DD",
  "matches": [
    {
      "match": {"home": "Team A", "away": "Team B", "league": "E0"},
      "teams": {
        "Team A": {
          "absences": [
            {"player": "Name", "role": "attacker|midfielder|defender|goalkeeper",
             "status": "out|doubtful", "impact": "high|medium|low", "note": "short reason"}
          ],
          "rotation_risk": "none|possible|likely",
          "tactics": "short free text",
          "motivation": "short free text"
        },
        "Team B": {"absences": [], "rotation_risk": "none", "tactics": "", "motivation": ""}
      },
      "match_flags": {
        "derby": false,
        "european_or_cup_context": "short free text or empty",
        "lineup_confirmed": false
      },
      "sources": [{"title": "Club press conference", "url": "https://...", "date": "YYYY-MM-DD"}],
      "researcher_confidence": "high|medium|low"
    }
  ]
}"""

RESEARCH_EXAMPLE = """{
  "date": "2026-11-27",
  "matches": [{
    "match": {"home": "Arsenal", "away": "Chelsea", "league": "E0"},
    "teams": {
      "Arsenal": {"absences": [], "rotation_risk": "none", "tactics": "", "motivation": ""},
      "Chelsea": {"absences": [], "rotation_risk": "possible", "tactics": "", "motivation": ""}
    },
    "match_flags": {"derby": true, "european_or_cup_context": "", "lineup_confirmed": false},
    "sources": [],
    "researcher_confidence": "medium"
  }]
}"""

CHECKLIST = (
    "Injuries and suspensions for both teams (who is out, who is doubtful, how important)",
    "Expected starting lineup and any confirmed changes",
    "Rotation risk, especially with a European or cup tie close by",
    "Tactics or style change that could change expected goals",
    "Motivation and match importance (derby, relegation, title, dead rubber)",
    "Anything unusual: weather, travel, or off-field news",
)

INSTRUCTIONS = (
    "Use the web to check each shortlisted match. Cite a source URL and date for every "
    "claim. Report only what the sources say; write \"not found\" when you cannot confirm "
    "something. Do not guess an injury or a lineup. Answer ONLY with JSON matching the "
    "schema below, with no prose before or after it."
)


def build_research_brief(
    picks: Sequence[ResearchablePick],
    date: str,
    config: Config | None = None,
) -> str:
    """Build the plain-text brief to paste into a Claude chat."""
    cfg = config or CONFIG
    shortlist = sorted(picks, key=lambda pick: pick.safety_score, reverse=True)[
        : max(1, int(cfg.brief_max_matches))
    ]
    lines = [
        f"SAFE PICKS RESEARCH BRIEF — {date}",
        "These are high-probability provisional picks, not sure things. "
        "Please research only the matches below.",
        "",
    ]
    if not shortlist:
        lines.append("No provisional picks qualified today; no research is needed.")
    for index, pick in enumerate(shortlist, 1):
        lines.extend([
            f"{index}. {pick.match.home} vs {pick.match.away} ({pick.match.league})"
            + (f", kickoff {pick.match.kickoff}" if pick.match.kickoff else ""),
            f"   Provisional selection: {pick.selection} ({pick.market}, line {pick.line:g})",
            f"   Calibrated probability {pick.calibrated_prob:.1%}; "
            f"fair odds {pick.fair_odds:.2f}; safety score {pick.safety_score:.3f}",
            f"   Model xG: {pick.grid.lambda_home:.2f} home / {pick.grid.lambda_away:.2f} away; "
            f"supporting sample n={pick.sample_size}",
        ])
        for reason in pick.reasons:
            lines.append(f"   Stat: {reason}")
        for risk in pick.risks:
            lines.append(f"   Risk already known: {risk}")
        lines.append("   What to look up:")
        lines.extend(f"     {n}. {item}" for n, item in enumerate(CHECKLIST, 1))
        lines.append("")
    lines.extend([
        "INSTRUCTIONS FOR THE RESEARCHER",
        INSTRUCTIONS,
        "",
        "JSON SCHEMA",
        RESEARCH_JSON_SCHEMA,
        "",
        "SHORT EXAMPLE",
        RESEARCH_EXAMPLE,
    ])
    return "\n".join(lines)
