from fastapi import APIRouter

from api.repository import load_snapshot
from api.schemas import HealthOut

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthOut)
def health() -> HealthOut:
    snapshot = load_snapshot()
    return HealthOut(
        status="ok", source=str(snapshot.get("source", "empty")),
        generated_at=snapshot.get("generated_at"),
    )
