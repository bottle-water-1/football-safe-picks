from fastapi import APIRouter

from api.repository import effective_config, load_snapshot
from api.routes.common import match_map
from api.schemas import PerformanceOut
from engine.paper import performance

router = APIRouter(tags=["performance"])


@router.get("/performance", response_model=PerformanceOut)
def performance_route() -> PerformanceOut:
    snapshot = load_snapshot()
    matches = match_map(snapshot)
    bets = []
    for bet in snapshot.get("paper_bets", []):
        match = matches.get(str(bet.get("match_id"))) or {}
        bets.append({**bet, "league": match.get("league") or match.get("league_code")})
    return PerformanceOut(**performance(bets, effective_config(snapshot)))
