# Football Value Bet Finder → Safe Picks Analyst

The app is being pivoted to **Safe Picks Analyst** per `SPEC_V2.md`: a daily match analyst that shows
2–3 high-probability picks with probabilities, fair odds, reasons, risks and manual research notes.
The V1 value-bet finder stays available but is no longer the goal of the product.

A phone-first app that estimates football match probabilities and ranks **value bets** by edge.
It never promises "sure" bets: when nothing passes the rules, the home screen says there are
**no value bets in this snapshot**. Paper trading only — no real money.

> Predictions are estimates, not guarantees. Paper trading only.

## What is built

| Layer | Location | Notes |
|---|---|---|
| Historical data + models | `engine/` | Poisson/Dixon-Coles goals, Negative Binomial corners, plug-in markets |
| Value logic + backtest | `engine/value.py`, `engine/backtest.py` | Walk-forward, holdout season, Brier/log loss/calibration/ROI/CLV |
| Daily job | `engine/run_daily.py` | Fetch → fit → predict → rank → settle, with local snapshot fallback |
| API | `api/` | FastAPI endpoints in `SPEC.md` §10 |
| Frontend | `web/` | Next.js App Router + TypeScript + Tailwind, mobile-first |
| Database schema | `sql/schema.sql` | Supabase/Postgres with read-only anon policies |
| Automation | `.github/workflows/` | Daily update + Supabase keepalive |

## Reading the value-bets screen

The date picker filters the matches already loaded in the current snapshot (normally the next seven
days). It does **not** fetch older matches, refit models, or change market verdicts. With zero
approved markets, every date shows zero bets — that is the honest result, not a broken filter.

The **History** screen is different: it shows a capped sample (default 2,000) of individual
walk-forward picks from past seasons, with the price, model estimate, outcome and score. Every row is
labelled **simulated**; these are replayed decisions, not placed paper bets. Generate them with
`python -m engine.backtest`.

## Markets are judged independently

A market only produces value bets if its walk-forward backtest status is `approved`.
`experimental` markets are shown with a warning; `rejected` markets are not bet.
Rejected markets are a valid result, not a failed build. Current verdicts are written to
`data/processed/market_status.json` (or the `market_status` table once Supabase is set up).

## Free-tier data

- History: [football-data.co.uk](https://www.football-data.co.uk/) CSVs (no key).
- Live fixtures/results: API-Football free tier (100 requests/day).
- Odds: The Odds API free tier (small monthly quota). The default `ODDS_API_SPORTS` covers the top
  five European leagues plus the UEFA Champions League, Europa League and Europa Conference League;
  only configured sports/markets are requested, and request counts are logged in
  `data/processed/*_quota.json`.
  If a free key rejects BTTS/corners markets, the job retries once with `h2h,totals`. Real Odds API
  events are also used as fixtures when API-Football's free plan blocks the current season.

No paid services are used.

## Setup

### 1. Python backend

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env       # Windows: copy .env.example .env
```

Fill in `.env` (never commit it):

- `SUPABASE_URL`, `SUPABASE_SERVICE_KEY`, `SUPABASE_ANON_KEY`, `DATABASE_URL`
- `API_FOOTBALL_KEY`, `ODDS_API_KEY`
- `API_ACCESS_KEY`: shared secret required by every write endpoint and by `/settings`.
  Set the same value for the Python backend and the Next server. Leave it blank to keep writes blocked.
- `CORS_ORIGINS`: comma-separated real frontend origins. `*` is ignored in production.
- Optional tuning: `MIN_EDGE`, `MIN_EV`, `KELLY_FRACTION`, `MAX_STAKE_PCT`, `BANKROLL`,
  `ODDS_API_SPORTS`, `API_FOOTBALL_LEAGUES`, `LIVE_DAYS_AHEAD`, `LIVE_DAYS_BACK`,
  `HISTORY_PICK_LIMIT`, and the `MIN_SAFE_PROB`/`PICKS_PER_DAY`/`REQUIRE_RESEARCH` V2 settings in
  `.env.example`.

### 2. Supabase schema (one manual owner step)

1. Create a free Supabase project.
2. Open the SQL editor and paste the whole contents of `sql/schema.sql`. Run it.
3. Add the project URL, anon key and service key to `.env` and to GitHub Actions secrets.

Until this is done, the code uses `data/processed/` CSV/JSON files and clearly logs the fallback.
Direct Postgres connections are not required; the Python code uses Supabase's free HTTPS REST API.

### 3. History, models, daily snapshot

```bash
python -m engine.data.fetch_history
python -m engine.data.import_history --no-download   # prints row counts and missing values
python -m engine.backtest                            # monthly walk-forward; writes verdicts + simulated history picks
python -m engine.run_daily --dry-run                 # no live API calls; labelled historical demo
python -m engine.run_daily                           # live fixtures/odds when keys are present
python -m uvicorn api.main:app --reload --port 8000
```

If no live fixtures are available, `run_daily` writes a snapshot with
`"source": "historical-demo"` using the last real CSV matchday. It does **not** invent future fixtures.

### 4. Frontend

```bash
cd web
npm.cmd install
set NEXT_PUBLIC_API_BASE_URL=http://localhost:8000   # Windows CMD; PowerShell: $env:NEXT_PUBLIC_API_BASE_URL="http://localhost:8000"
npm.cmd run dev
```

On Windows, use `npm.cmd` / `npx.cmd`; the plain `npm` PowerShell shim can be blocked by policy.

### Owner-only actions

The browser never receives `API_ACCESS_KEY`. Settings saves and paper-bet writes go through
`/api/server/...` in Next, which adds `X-API-Key` on the server before calling FastAPI. Requests
without the key return `401`; a missing key in either process returns `503`/a clear UI error rather
than silently allowing writes.

## Tests

```bash
python -m pytest engine/tests api/tests -q
cd web && npm.cmd run build
```

The Python suite covers value math, no-lookahead fitting, corner calibration, mocked live fetches,
quota tracking, offline snapshots and paper-bet settlement. The live APIs themselves are mocked;
no test spends quota.

## Automation

- `.github/workflows/daily_update.yml` runs twice daily: cached CSV refresh, import, optional
  honest backtest (set repository variable `RUN_BACKTEST=true`), then `run_daily`. All steps receive
  the Supabase and data-provider secrets from repository secrets.
- `.github/workflows/keepalive.yml` pings Supabase every three days.
- Add the same keys as GitHub Actions secrets. Secrets are never committed.

## Honest limitations

- BTTS and corners often have no bookmaker odds in the free CSVs. They are reported as
  `experimental` with calibration/log loss only — no invented ROI.
- No-lookahead is enforced with strict `kickoff < as_of` filters and at least 8 past matches per team.
- The final season is held out from tuning and reported separately. Set `HOLDOUT_SEASONS=2024` to
  hold out the `2024-25` season; matching uses the season start year. Walk-forward refits monthly by
  default (`BACKTEST_FREQUENCY=M`).
- This is paper trading. Nothing here is financial advice or a guarantee of any outcome.
