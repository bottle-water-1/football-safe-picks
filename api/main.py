"""FastAPI entry point: uvicorn api.main:app --reload --port 8000"""

from __future__ import annotations

import os

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from api.routes import (
    fixtures, health, history, markets, paper_bets, performance, safe_picks, settings,
    value_bets,
)
from api.security import api_key_is_valid, configured_api_key, requires_api_key

app = FastAPI(
    title="Safe Picks Analyst API",
    description="High-probability estimates, not guarantees. Paper trading only.",
    version="0.2.0",
)


def cors_origins() -> list[str]:
    """Never allow wildcard CORS in production."""
    raw = os.getenv("CORS_ORIGINS", "http://localhost:3000")
    origins = [origin.strip() for origin in raw.split(",") if origin.strip()]
    if os.getenv("ENVIRONMENT", "development").strip().lower() in {"prod", "production"}:
        origins = [origin for origin in origins if origin != "*"]
    return origins


app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins(),
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["X-API-Key", "Content-Type"],
)


@app.middleware("http")
async def protect_owner_actions(request: Request, call_next):
    if request.method == "OPTIONS" or not requires_api_key(request.method, request.url.path):
        return await call_next(request)
    if not configured_api_key():
        return JSONResponse(
            status_code=503,
            content={"detail": "API_ACCESS_KEY is not configured on the backend."},
        )
    if not api_key_is_valid(request):
        return JSONResponse(
            status_code=401,
            content={"detail": "Missing or invalid X-API-Key header."},
        )
    return await call_next(request)


for router in (
    health.router, fixtures.router, value_bets.router, history.router, markets.router,
    paper_bets.router, performance.router, safe_picks.router, settings.router,
):
    app.include_router(router)
