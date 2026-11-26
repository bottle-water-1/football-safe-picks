from fastapi import APIRouter, HTTPException

from api.paper_helpers import place_and_store, settle_and_store
from api.repository import load_snapshot
from api.routes.common import match_map
from api.schemas import PaperBetIn, PaperBetOut

router = APIRouter(tags=["paper-bets"])


@router.get("/paper-bets", response_model=list[PaperBetOut])
def paper_bets() -> list[PaperBetOut]:
    snapshot = load_snapshot()
    matches = match_map(snapshot)
    result = []
    for bet in snapshot.get("paper_bets", []):
        payload = dict(bet)
        payload["match"] = matches.get(str(bet.get("match_id")))
        result.append(PaperBetOut(**payload))
    return result


@router.post("/paper-bets", response_model=PaperBetOut, status_code=201)
def place_paper_bet(bet: PaperBetIn) -> PaperBetOut:
    stored = place_and_store(bet.model_dump(exclude_none=True))
    snapshot = load_snapshot()
    stored["match"] = match_map(snapshot).get(str(stored.get("match_id")))
    return PaperBetOut(**stored)


@router.post("/paper-bets/{bet_id}/settle", response_model=PaperBetOut)
def settle_paper_bet(bet_id: str, payload: dict | None = None) -> PaperBetOut:
    settled = settle_and_store(bet_id, payload or {})
    if settled is None:
        raise HTTPException(status_code=404, detail="Paper bet not found")
    snapshot = load_snapshot()
    settled["match"] = match_map(snapshot).get(str(settled.get("match_id")))
    return PaperBetOut(**settled)
