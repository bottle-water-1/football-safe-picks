# Football Value Bet Finder → Safe Picks Analyst

The app is being pivoted to **Safe Picks Analyst** per `SPEC_V2.md`: a daily match analyst that shows
2–3 high-probability picks with probabilities, fair odds, reasons, risks and manual research notes.
The V1 value-bet finder stays available but is no longer the goal of the product.

A phone-first app that estimates football match probabilities and ranks **value bets** by edge.
It never promises an outcome: when nothing passes the rules, the home screen says
**No safe pick today**. When the selected UTC date has no fixtures in the live Supabase snapshot,
it says **No fixture data for this date (snapshot from …)** instead. Paper trading only — no real
money.

> Estimates, not guarantees. Betting can lose money. Only use money you can afford to lose.

## Daily workflow

1. **Today's Picks** shows up to three high-probability picks, each with a Safety %, fair odds,
   a Provisional/Final badge, grounded reasons, risks and a sample size.
2. Open **Research** and use **Copy brief**. Paste the brief into Claude with your own research
   sources and team news. There is no automatic web search in the app.
3. Paste Claude's JSON reply into **Paste research JSON** and apply it. Validation errors are shown
   in plain language; valid notes make the matching picks **Final** and re-rank them.
4. Return to Today's Picks, enter the bookmaker price for each pick and use the live
   "worth it / too low" result. Do not take a price below fair odds plus the configured buffer.
5. Click **I played this** only if you actually placed the bet. **Tracker** keeps the pick, your
   price and its result. The daily job also settles past picks automatically when real results are
   available; the **Mark won/lost/void** buttons remain as a manual fallback.
6. If no candidate passes the gates, the home screen says **No safe pick today** and nothing is
   weakened to fill the list. Teams without enough history are listed as **no data, skipped**.
7. Supabase is the app's source of truth; the local `snapshot.json` is only an offline fallback.
   Date filtering is done in UTC. If the selected UTC date has no fixtures, the app shows
   **No fixture data for this date (snapshot from …)** rather than blaming the betting rules.

## What is built

| Layer | Location | Notes |
|---|---|---|
| Historical data + models | `engine/` | Poisson/Dixon-Coles goals, Negative Binomial corners, plug-in markets |
| Value logic + backtest | `engine/value.py`, `engine/backtest.py` | Walk-forward, holdout season, Brier/log loss/calibration/ROI/CLV |
| Daily job | `engine/run_daily.py` | Fetch → fit → predict → rank V1 bets and Safe Picks → store → settle, with local JSON fallback |
| API | `api/` | FastAPI endpoints in `SPEC.md` §10 |
| Frontend | `web/` | Next.js App Router + TypeScript + Tailwind; Today's Picks, Research, Tracker, Model health, Advanced |
| Safe Picks | `engine/safe_service.py`, `engine/picker.py`, `engine/research.py` | Calibrated safe markets, one pick per match, manual research notes, honest daily replay |
| Database schema | `sql/schema.sql` | Supabase/Postgres with read-only anon policies |
| Automation | `.github/workflows/` | Daily update + Supabase keepalive |

## Reading the Advanced screens

The original **Value bets**, **History**, **Paper bets** and **Performance** screens live under
Advanced. Their date picker filters matches already loaded in the current snapshot (normally the
next seven days); it does **not** fetch older matches, refit models, or change market verdicts.
V1 has no approved market in the current local backtest, so Value bets intentionally returns an
empty list. That is an honest result, not a broken filter.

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
python -m engine.data.fetch_history                  # all configured leagues/seasons (cached)
python -m engine.data.fetch_history --recent         # force-refresh current + previous season daily
python -m engine.data.import_history --summary --check-fresh --no-download
python -m engine.data.import_history --no-download   # prints row counts and missing values
python -m engine.backtest                            # monthly walk-forward; writes verdicts + simulated history picks
python -m engine.safe_backtest                       # annual Safe Picks replay, calibration and approvals
python -m engine.run_daily --dry-run                 # no live API calls; labelled historical demo
python -m engine.run_daily --settle-only             # settle past picks without rebuilding today's list
python -m engine.run_daily                           # live fixtures/odds; stores Safe Picks and settles results
python -m uvicorn api.main:app --reload --port 8000
```

Each `run_daily` stores the day's provisional Safe Picks in the tracker
(`data/processed/safe_picks.json` without Supabase) and settles past pending picks from real results.
Reruns preserve manual odds, played marks and results by match/market/selection/line; picks that no
longer qualify are kept as `superseded` only when the owner has already interacted with them.
If no live fixtures are available, `run_daily` writes a snapshot with
`"source": "historical-demo"` using the last real CSV matchday. It does **not** invent future fixtures.
The API reads Supabase first and publishes the snapshot timestamp there, so a stale local file can
never masquerade as today's live data. History includes second divisions so promoted clubs have
prior matches; teams still below the minimum sample size are reported as skipped.

### 4. Frontend

```bash
cd web
npm.cmd install
set NEXT_PUBLIC_API_BASE_URL=http://localhost:8000   # Windows CMD; PowerShell: $env:NEXT_PUBLIC_API_BASE_URL="http://localhost:8000"
npm.cmd run dev
```

On Windows, use `npm.cmd` / `npx.cmd`; the plain `npm` PowerShell shim can be blocked by policy.

### Owner-only actions

The browser never receives `API_ACCESS_KEY`. Settings saves, paper-bet writes, research-note
application, odds entry, played marks and pick settlement go through `/api/server/...` in Next,
which adds `X-API-Key` on the server before calling FastAPI. Requests without the key return
`401`; a missing key in either process returns `503`/a clear UI error rather than silently allowing
writes. Set the same `API_ACCESS_KEY` for the Python backend and the Next server; leave it blank to
keep writes blocked.

## Tests

```bash
python -m pytest engine/tests api/tests -q -p no:warnings
cd web && npx.cmd tsc --noEmit && npm.cmd run build
```

The Python suite covers value math, no-lookahead fitting, safe-market calibration and approval,
research-note validation, daily pick rules, odds verdicts, the Safe Picks API, quota tracking and
offline snapshots. The live APIs themselves are mocked in tests; no test spends quota. The web
checks type-check and build every screen, including the phone-first Today's Picks, Research,
Tracker, Match analysis, Model health and Advanced screens.

## Automation

- `.github/workflows/daily_update.yml` runs twice daily: forced refresh of the current and previous
  season CSVs, a printed freshness check that fails when the newest match is over 14 days old during
  the season, import, optional honest V1 backtest (`RUN_BACKTEST=true`), Safe-market calibration and
  approvals (unless `RUN_SAFE_BACKTEST=false`), then `run_daily` to store Safe Picks and settle past
  results. It uploads `snapshot.json`, `safe_backtest.json` and `safe_picks.json` for inspection.
  All steps receive the Supabase and data-provider secrets from repository secrets.
- `.github/workflows/keepalive.yml` pings Supabase every three days.
- Add the same keys as GitHub Actions secrets. Secrets are never committed.

## Honest limitations

- BTTS and corners often have no bookmaker odds in the free CSVs. They are reported as
  `experimental` with calibration/log loss only — no invented ROI.
- No-lookahead is enforced with strict `kickoff < as_of` filters and at least 8 past matches per team.
- The latest seasons are held out from tuning and reported separately. The default is
  `HOLDOUT_SEASONS=2025,2026` (`2025-26` and `2026-27`); matching uses the season start year.
  Walk-forward refits annually by default for Safe Picks (`SAFE_BACKTEST_FREQUENCY=YS`).
- Safe markets are approved only on the held-out seasons: at least 300 observations in the 0.80+
  bucket with actual results within 3 percentage points of predicted. The report also shows a 95%
  Wilson interval on the held-out hit rate. Unapproved markets are never ranked.
- Live injuries, lineups, suspensions and tactics are not available on the free data tier. That is
  why picks stay Provisional until you paste a manual research note.
- The daily top-3 replay is hypothetical: no research, no placed bets and almost no historical
  prices. Its ROI is not a betting claim.
- This is paper trading. Nothing here is financial advice or a promise of any outcome.
