from fastapi import APIRouter

from api.repository import load_snapshot
from api.schemas import MarketStatusOut

router = APIRouter(tags=["markets"])


@router.get("/markets/status", response_model=list[MarketStatusOut])
def market_status() -> list[MarketStatusOut]:
    snapshot = load_snapshot()
    rows = []
    for market, value in (snapshot.get("market_status") or {}).items():
        payload = dict(value) if isinstance(value, dict) else {"status": str(value)}
        payload.setdefault("market", market)
        payload.setdefault("status", "experimental")
        rows.append(MarketStatusOut(**payload))
    return sorted(rows, key=lambda row: row.market)
