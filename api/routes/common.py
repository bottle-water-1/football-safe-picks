"""Shared snapshot lookup helpers."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any, Mapping


def match_map(snapshot: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    return {str(match.get("id")): match for match in snapshot.get("matches", [])}


def as_utc(value: Any) -> datetime | None:
    if value is None:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def filter_by_date(
    snapshot: Mapping[str, Any], target: str | None, days: int = 7
) -> list[dict[str, Any]]:
    matches = list(snapshot.get("matches", []))
    if not matches:
        return []
    if target:
        return [m for m in matches if str(m.get("kickoff", "")).startswith(target)]
    now = datetime.now(timezone.utc)
    upcoming = [
        m for m in matches
        if (kick := as_utc(m.get("kickoff"))) is not None and kick >= now - timedelta(days=1)
    ]
    if upcoming:
        return upcoming
    # Historical demo snapshot: show the latest date available.
    latest = max((as_utc(m.get("kickoff")) for m in matches if as_utc(m.get("kickoff"))), default=None)
    if latest is None:
        return matches[:20]
    day = latest.date().isoformat()
    return [m for m in matches if str(m.get("kickoff", "")).startswith(day)]


def decorate_match(match: Mapping[str, Any], snapshot: Mapping[str, Any]) -> dict[str, Any]:
    result = dict(match)
    match_id = str(match.get("id"))
    result["league"] = match.get("league") or match.get("league_code") or str(match.get("league_id", ""))
    result["predictions"] = [
        p for p in snapshot.get("predictions", []) if str(p.get("match_id")) == match_id
    ]
    result["odds"] = [
        o for o in snapshot.get("odds", []) if str(o.get("match_id")) == match_id
    ]
    result["edges"] = _edge_rows(result["predictions"], result["odds"])
    return result


def _edge_rows(predictions: list[dict], odds: list[dict]) -> list[dict[str, Any]]:
    """Model probability vs margin-removed bookmaker probability, per selection."""
    from engine.value import implied_probability, remove_margin

    groups: dict[tuple[str, float], list[dict]] = {}
    for quote in odds:
        if quote.get("is_closing"):
            continue
        groups.setdefault((str(quote.get("market")), float(quote.get("line") or 0)), []).append(quote)
    fair: dict[tuple[str, float, str], float] = {}
    for (market, line), quotes in groups.items():
        raw = {str(q["selection"]): implied_probability(float(q["odds"])) for q in quotes}
        normalized = remove_margin(raw)
        for selection, probability in normalized.items():
            fair[(market, line, selection)] = float(probability)

    rows = []
    for prediction in predictions:
        key = (
            str(prediction.get("market")), float(prediction.get("line") or 0),
            str(prediction.get("selection")),
        )
        best = max(
            (q for q in groups.get(key[:2], []) if str(q.get("selection")) == key[2]),
            key=lambda q: float(q.get("odds") or 0),
            default=None,
        )
        if best is None or key not in fair:
            continue
        model_prob = float(prediction.get("model_prob") or 0)
        market_prob = fair[key]
        rows.append(
            {
                "market": key[0], "selection": key[2], "line": key[1],
                "bookmaker": best.get("bookmaker"), "odds": float(best["odds"]),
                "model_prob": model_prob, "market_prob": market_prob,
                "edge": model_prob - market_prob,
                "ev": model_prob * float(best["odds"]) - 1.0,
                "model_status": (prediction.get("status") or "experimental"),
            }
        )
    return rows
