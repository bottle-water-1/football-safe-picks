"""Bridge between paper trading logic and the API's storage layer."""

from __future__ import annotations

from typing import Any, Mapping

from api.repository import add_paper_bet, effective_config, load_snapshot, update_paper_bet
from api.routes.common import match_map
from engine.paper import place_paper_bet, settle_paper_bet, stake_amount


def place_and_store(data: Mapping[str, Any]) -> dict[str, Any]:
    config = effective_config()
    payload = dict(data)
    if payload.get("stake") is None:
        pct = float(payload.get("stake_pct") or 0.0)
        payload["stake_pct"] = pct
        payload["stake"] = stake_amount(pct, config)
    elif payload.get("stake_pct") is None:
        payload["stake_pct"] = float(payload["stake"]) / max(config.bankroll, 1.0)
    bet = place_paper_bet(payload, config)
    bet.update({k: v for k, v in payload.items() if k in {"league", "value_bet_id"}})
    return add_paper_bet(bet)


def settle_and_store(bet_id: str, manual: Mapping[str, Any]) -> dict[str, Any] | None:
    snapshot = load_snapshot()
    bet = next(
        (dict(b) for b in snapshot.get("paper_bets", []) if str(b.get("id")) == str(bet_id)), None
    )
    if bet is None:
        return None
    if manual.get("result") in {"won", "lost", "void"}:
        bet["result"] = manual["result"]
        bet["profit"] = float(manual.get("profit") or 0.0)
    else:
        match = match_map(snapshot).get(str(bet.get("match_id"))) or {}
        bet = settle_paper_bet(bet, match)
    if manual.get("closing_odds") is not None:
        bet["closing_odds"] = float(manual["closing_odds"])
    return update_paper_bet(bet_id, bet)
