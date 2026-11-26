"""Paper trading: stake sizing, manual/auto settlement, and performance."""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Iterable, Mapping

from engine.config import CONFIG, Config
from engine.evaluate import closing_line_value
from engine.value import ValueBet


def stake_amount(stake_pct: float, config: Config | None = None) -> float:
    cfg = config or CONFIG
    return round(float(cfg.bankroll) * float(stake_pct), 2)


def place_paper_bet(
    value_bet: ValueBet | Mapping[str, Any], config: Config | None = None
) -> dict[str, Any]:
    data = value_bet.as_dict() if isinstance(value_bet, ValueBet) else dict(value_bet)
    pct = float(data.get("suggested_stake_pct") or data.get("stake_pct") or 0.0)
    stake = stake_amount(pct, config)
    return {
        "value_bet_id": data.get("id"),
        "match_id": data["match_id"], "market": data["market"],
        "selection": data["selection"], "line": data.get("line", 0.0),
        "odds": float(data["odds"]), "stake": stake,
        "stake_pct": pct, "result": "pending", "profit": None, "closing_odds": None,
    }


def settle_paper_bet(bet: Mapping[str, Any], actual: Mapping[str, Any]) -> dict[str, Any]:
    """Settle from the match result, or mark void when no result exists."""
    result = dict(bet)
    home, away = actual.get("home_goals"), actual.get("away_goals")
    if home is None or away is None or actual.get("status") in {"postponed", "cancelled"}:
        result["result"] = "void"
        result["profit"] = 0.0
        return result

    market, selection = str(result.get("market")), str(result.get("selection"))
    home, away = int(home), int(away)
    try:
        line = float(result.get("line") or 0.0)
    except (TypeError, ValueError):
        line = 0.0
    if market == "1x2":
        actual_selection = "home" if home > away else ("away" if away > home else "draw")
        won = selection == actual_selection
    elif market == "btts":
        both = home > 0 and away > 0
        won = selection == ("yes" if both else "no")
    elif market in ("ou_goals", "ou_corners"):
        side = "home" if selection.startswith("home_") else ("away" if selection.startswith("away_") else None)
        if market == "ou_goals":
            value = {"home": home, "away": away}.get(side, home + away)
        else:
            corners_home, corners_away = actual.get("home_corners"), actual.get("away_corners")
            if corners_home is None or corners_away is None:
                result["result"] = "void"
                result["profit"] = 0.0
                return result
            value = {"home": int(corners_home), "away": int(corners_away)}.get(side, int(corners_home) + int(corners_away))
        won = value > line if "over" in selection else value < line
    else:
        result["result"] = "void"
        result["profit"] = 0.0
        return result

    stake, odds = float(result["stake"]), float(result["odds"])
    result["result"] = "won" if won else "lost"
    result["profit"] = round(stake * (odds - 1) if won else -stake, 2)
    return result


def performance(
    bets: Iterable[Mapping[str, Any]], config: Config | None = None
) -> dict[str, Any]:
    """Bankroll curve, ROI, hit rate, CLV and per-market/league breakdowns."""
    cfg = config or CONFIG
    settled = [b for b in bets if b.get("result") in {"won", "lost", "void"}]
    stakes = sum(float(b.get("stake") or 0) for b in settled)
    profit = sum(float(b.get("profit") or 0) for b in settled)
    wins = sum(b.get("result") == "won" for b in settled)
    clv_values = [
        value
        for b in settled
        if (value := closing_line_value(float(b["odds"]), b.get("closing_odds"))) is not None
    ]
    curve, running = [], float(cfg.bankroll)
    for bet in settled:
        running += float(bet.get("profit") or 0)
        curve.append(round(running, 2))

    by_market: dict[str, dict[str, float]] = defaultdict(lambda: {"stakes": 0.0, "profit": 0.0, "bets": 0, "wins": 0})
    by_league: dict[str, dict[str, float]] = defaultdict(lambda: {"stakes": 0.0, "profit": 0.0, "bets": 0, "wins": 0})
    for bet in settled:
        for key, bucket in ((str(bet.get("market")), by_market), (str(bet.get("league") or "unknown"), by_league)):
            bucket[key]["stakes"] += float(bet.get("stake") or 0)
            bucket[key]["profit"] += float(bet.get("profit") or 0)
            bucket[key]["bets"] += 1
            bucket[key]["wins"] += int(bet.get("result") == "won")

    def summarize(groups: dict[str, dict[str, float]]) -> dict[str, Any]:
        return {
            name: {
                "bets": int(v["bets"]), "wins": int(v["wins"]),
                "roi": round(v["profit"] / v["stakes"], 4) if v["stakes"] else None,
                "profit": round(v["profit"], 2),
            }
            for name, v in sorted(groups.items())
        }

    return {
        "bankroll": float(cfg.bankroll),
        "current_bankroll": round(float(cfg.bankroll) + profit, 2),
        "total_staked": round(stakes, 2),
        "profit": round(profit, 2),
        "roi": round(profit / stakes, 4) if stakes else None,
        "hit_rate": round(wins / len(settled), 4) if settled else None,
        "n_bets": len(settled),
        "clv": round(sum(clv_values) / len(clv_values), 4) if clv_values else None,
        "bankroll_curve": curve,
        "by_market": summarize(by_market),
        "by_league": summarize(by_league),
    }
