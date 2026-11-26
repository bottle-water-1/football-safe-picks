from fastapi import APIRouter, Query

from api.repository import load_snapshot
from api.routes.common import filter_by_date, match_map
from api.schemas import ValueBetOut

router = APIRouter(tags=["value-bets"])


@router.get("/value-bets", response_model=list[ValueBetOut])
def value_bets(
    date: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    market: str | None = None,
    league: str | None = None,
) -> list[ValueBetOut]:
    """Ranked value bets. An empty list is the app's 'No bet today' state."""
    snapshot = load_snapshot()
    matches = match_map(snapshot)
    allowed_ids = {str(m["id"]) for m in filter_by_date(snapshot, date)}
    result: list[ValueBetOut] = []
    for bet in snapshot.get("value_bets", []):
        if str(bet.get("match_id")) not in allowed_ids:
            continue
        if market and bet.get("market") != market:
            continue
        match = matches.get(str(bet.get("match_id")))
        if league and (not match or str(match.get("league") or match.get("league_code")) != league):
            continue
        payload = dict(bet)
        payload["match"] = match
        result.append(ValueBetOut(**payload))
    return result
