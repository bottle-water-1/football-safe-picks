from fastapi import APIRouter, Query

from api.repository import load_backtest_picks
from api.schemas import HistoryPickOut

router = APIRouter(tags=["history"])


@router.get("/history", response_model=list[HistoryPickOut])
def history(
    date: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    market: str | None = None,
    league: str | None = None,
    outcome: str | None = Query(default=None, pattern=r"^(won|lost)$"),
    split: str | None = Query(default=None, pattern=r"^(validation|holdout)$"),
    limit: int = Query(default=500, ge=1, le=2000),
) -> list[HistoryPickOut]:
    """Hypothetical walk-forward picks. An empty list means none were generated."""
    rows = load_backtest_picks().get("picks", [])
    result: list[HistoryPickOut] = []
    for row in rows:
        if date and not str(row.get("kickoff") or "").startswith(date):
            continue
        if market and row.get("market") != market:
            continue
        if league and row.get("league") != league:
            continue
        if outcome and ("won" if row.get("won") else "lost") != outcome:
            continue
        if split and row.get("split") != split:
            continue
        result.append(HistoryPickOut(**row))
    result.sort(key=lambda row: str(row.kickoff or ""), reverse=True)
    return result[:limit]
