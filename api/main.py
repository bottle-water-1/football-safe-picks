"""FastAPI entry point: uvicorn api.main:app --reload --port 8000"""

from __future__ import annotations

import os

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from api.routes import (
    fixtures, health, history, markets, paper_bets, performance, settings, value_bets,
)

app = FastAPI(
    title="Football Value Bet Finder API",
    description="Estimates, not guarantees. Paper trading only.",
    version="0.1.0",
)

origins = [o.strip() for o in os.getenv("CORS_ORIGINS", "*").split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT"],
    allow_headers=["*"],
)

for router in (
    health.router, fixtures.router, value_bets.router, history.router, markets.router,
    paper_bets.router, performance.router, settings.router,
):
    app.include_router(router)
