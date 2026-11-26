from fastapi import APIRouter, HTTPException, Query

from api.repository import load_snapshot
from api.routes.common import decorate_match, filter_by_date, match_map
from api.schemas import FixtureOut

router = APIRouter(tags=["fixtures"])


@router.get("/fixtures", response_model=list[FixtureOut])
def fixtures(date: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")) -> list[FixtureOut]:
    snapshot = load_snapshot()
    return [FixtureOut(**decorate_match(m, snapshot)) for m in filter_by_date(snapshot, date)]


@router.get("/fixtures/{match_id}", response_model=FixtureOut)
def fixture_detail(match_id: str) -> FixtureOut:
    snapshot = load_snapshot()
    match = match_map(snapshot).get(match_id)
    if match is None:
        raise HTTPException(status_code=404, detail="Fixture not found")
    return FixtureOut(**decorate_match(match, snapshot))
