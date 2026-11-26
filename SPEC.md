# Football Value Bet Finder: Project Spec

Read this whole file before writing any code. Build all phases in section 14 in order, **without stopping for approval between phases**. After each phase, run its tests and checks. If they pass, record the result in `PROGRESS.md` and continue to the next phase. If they fail, fix the problem and re-run before moving on. Never start a phase while the previous one is failing. See "Autonomous build rules" in section 14.

## 1. What we are building

A mobile-friendly web app that predicts football match markets and finds **value bets**: bets where our estimated probability is meaningfully higher than the bookmaker's implied probability.

The app does NOT promise "sure" bets. It ranks bets by **edge**, not by confidence. If nothing has a real edge on a given day, it must say **"No bet today."**

### Markets (v1)
- Match result (1X2: home / draw / away)
- Goals over/under (lines 0.5 to 4.5, main focus 2.5)
- Both teams to score (BTTS)
- Corners over/under (team and match totals)

### Markets (later, as plug-in modules)
- Cards, fouls, shots. These depend heavily on the referee, so they need referee data.

### Who uses it
One person (the owner), on a phone. No multi-user features. Auth can be added later.

### Constraints
- **Budget is $0.** Use only free tiers and free data. Do not add paid services.
- Paper trading first: the app tracks **fake bets** and reports performance. Real money is out of scope.

## 2. Tech stack

| Layer | Choice |
|---|---|
| Frontend | Next.js (App Router) + TypeScript + Tailwind CSS, deployed on Vercel free tier |
| Backend / model | Python 3.11+, FastAPI, pandas, numpy, scipy, statsmodels, scikit-learn |
| Database | Supabase (hosted Postgres, free tier) |
| Scheduled jobs | GitHub Actions (cron) |
| Live data | API-Football free tier (fixtures, lineups, injuries), The Odds API free tier (odds) |
| Historical data | football-data.co.uk CSVs (results, odds, corners, fouls, cards) |

No auth for v1. No ORM required; use `psycopg` or `supabase-py` with plain SQL.

## 3. Repository layout

```
/
├── SPEC.md
├── README.md
├── .env.example
├── .github/workflows/
│   ├── daily_update.yml        # fetch data, run models, write predictions
│   └── keepalive.yml           # ping Supabase so the free project doesn't pause
├── engine/                     # Python: all modeling logic
│   ├── data/
│   │   ├── fetch_history.py    # download football-data.co.uk CSVs
│   │   ├── fetch_fixtures.py   # API-Football
│   │   ├── fetch_odds.py       # The Odds API
│   │   └── clean.py            # team name normalization, type fixes
│   ├── markets/                # one module per market (plug-in pattern)
│   │   ├── base.py             # MarketModule abstract class
│   │   ├── match_result.py
│   │   ├── goals.py
│   │   ├── btts.py
│   │   └── corners.py
│   ├── value.py                # odds conversion, margin removal, edge, Kelly
│   ├── backtest.py             # walk-forward backtesting
│   ├── evaluate.py             # Brier, log loss, calibration
│   ├── run_daily.py            # entry point for GitHub Actions
│   └── tests/
├── api/                        # FastAPI app
│   ├── main.py
│   ├── routes/
│   └── schemas.py
├── web/                        # Next.js app
│   └── ...
└── sql/
    └── schema.sql
```

## 4. Plug-in market design

Every market implements the same interface so new markets (cards, fouls) can be added without touching the rest.

```python
class MarketModule:
    name: str                                   # "goals", "corners", ...
    def fit(self, history_df) -> None: ...      # train on past matches
    def predict(self, fixture) -> dict: ...     # {selection: probability}
    def selections(self) -> list[str]: ...      # e.g. ["over_2.5", "under_2.5"]
```

`run_daily.py` loops over all registered modules, produces probabilities for each upcoming fixture, compares them with odds, and stores the results.

## 5. Modeling

### 5.1 Goals, match result, BTTS (Poisson family)
- Estimate attack and defense strength per team, plus home advantage, using a Poisson regression (statsmodels GLM) or Dixon-Coles.
- Use **time weighting**: recent matches count more (exponential decay, tune the half-life in backtests).
- From the expected goals of each side (lambda_home, lambda_away), build the scoreline grid (0-10 x 0-10).
- Derive: 1X2 probabilities, over/under for every line, BTTS, from that single grid.
- Dixon-Coles low-score correction is optional but recommended (improves 0-0, 1-0, 0-1, 1-1).
- Optional later: blend in xG-based strength when xG data is available.

### 5.2 Corners
- Corner counts are **overdispersed**. Use a **Negative Binomial** model, not plain Poisson.
- Inputs per team: corners for, corners against (rolling, time-weighted), home/away split, league average.
- Optional later features: possession/shot volume, opponent style, whether a team is a heavy favorite.
- Output: distribution of total match corners, then over/under probabilities for lines (8.5 to 12.5), plus team corner lines.

### 5.3 General rules
- No lookahead: a prediction for a match may only use data from **before** kickoff.
- Require a minimum number of past matches per team (e.g. 8) before predicting; otherwise skip the fixture.
- Each market is evaluated **independently**. A market only goes live in the app if its backtest shows it is calibrated and not losing against the market.

## 6. Value calculation (`value.py`)

1. **Implied probability** from decimal odds: `1 / odds`.
2. **Remove the margin** (overround). Normalize all outcomes of one market so probabilities sum to 1. Start with proportional normalization; Shin's method is an optional upgrade.
3. **Edge** = `model_prob - fair_market_prob`.
4. **Expected value** = `model_prob * odds - 1`.
5. **Flag as a value bet** only if ALL are true:
   - edge >= `MIN_EDGE` (default 0.03)
   - EV >= `MIN_EV` (default 0.05)
   - odds within `[MIN_ODDS, MAX_ODDS]` (default 1.5 to 6.0)
   - the market's backtest status is "approved"
6. **Stake** = fractional Kelly: `kelly = (p*odds - 1) / (odds - 1)`, stake = `kelly * KELLY_FRACTION` (default 0.25), capped at `MAX_STAKE_PCT` (default 2%) of bankroll.
7. **Rank** all value bets by edge (and show EV). Do not rank by raw probability.
8. If there are no value bets, return an empty list and the app shows **"No bet today."**

All thresholds live in a single config file and can be changed without touching code.

## 7. Database schema (Supabase / Postgres)

Put this in `sql/schema.sql`.

```sql
create table leagues (
  id serial primary key,
  code text unique not null,        -- e.g. 'E0' (EPL), 'SP1', 'D1', 'I1', 'F1'
  name text not null,
  country text
);

create table teams (
  id serial primary key,
  name text not null,               -- canonical name
  league_id int references leagues(id),
  unique (name, league_id)
);

create table team_aliases (          -- maps source-specific names to canonical teams
  alias text primary key,
  team_id int references teams(id)
);

create table matches (
  id serial primary key,
  league_id int references leagues(id),
  season text not null,             -- e.g. '2024-25'
  kickoff timestamptz not null,
  home_team_id int references teams(id),
  away_team_id int references teams(id),
  referee text,
  status text default 'scheduled',  -- scheduled | finished | postponed
  home_goals int, away_goals int,
  home_corners int, away_corners int,
  home_fouls int, away_fouls int,
  home_yellows int, away_yellows int,
  home_reds int, away_reds int,
  home_xg numeric, away_xg numeric,
  api_football_id int,
  unique (league_id, kickoff, home_team_id, away_team_id)
);

create table odds (
  id bigserial primary key,
  match_id int references matches(id),
  bookmaker text not null,
  market text not null,             -- '1x2', 'ou_goals', 'btts', 'ou_corners'
  selection text not null,          -- 'home', 'over_2.5', 'yes', ...
  line numeric,
  odds numeric not null,
  is_closing boolean default false,
  captured_at timestamptz default now()
);
create index on odds (match_id, market);

create table predictions (
  id bigserial primary key,
  match_id int references matches(id),
  market text not null,
  selection text not null,
  line numeric,
  model_prob numeric not null,
  model_version text not null,
  created_at timestamptz default now()
);

create table value_bets (
  id bigserial primary key,
  match_id int references matches(id),
  market text not null,
  selection text not null,
  line numeric,
  bookmaker text,
  odds numeric not null,
  model_prob numeric not null,
  market_prob numeric not null,     -- margin-removed
  edge numeric not null,
  ev numeric not null,
  suggested_stake_pct numeric,
  created_at timestamptz default now()
);

create table paper_bets (
  id bigserial primary key,
  value_bet_id bigint references value_bets(id),
  match_id int references matches(id),
  market text, selection text, line numeric,
  odds numeric not null,
  stake numeric not null,
  placed_at timestamptz default now(),
  result text default 'pending',    -- pending | won | lost | void
  profit numeric,
  closing_odds numeric              -- to measure closing line value (CLV)
);

create table market_status (        -- backtest verdict per market
  market text primary key,
  status text not null,             -- 'approved' | 'experimental' | 'rejected'
  brier numeric, log_loss numeric, roi numeric, n_bets int,
  updated_at timestamptz default now()
);

create table settings (
  key text primary key,
  value text
);
```

## 8. Data sources

### 8.1 Historical (free, bulk)
- football-data.co.uk, per league per season CSV, e.g. `https://www.football-data.co.uk/mmz4281/2425/E0.csv`.
- Useful columns: `Date, HomeTeam, AwayTeam, FTHG, FTAG, FTR, Referee, HS, AS, HST, AST, HF, AF, HC, AC, HY, AY, HR, AR`, plus odds columns (Bet365 `B365H/D/A`, over/under 2.5 `B365>2.5 / B365<2.5`, averages `AvgH`, etc., and closing odds columns such as `B365CH` where present).
- **Verify the columns** in the actual files; they differ by season and league. Handle missing columns gracefully.
- Start with: England (E0, E1), Spain (SP1), Germany (D1), Italy (I1), France (F1). At least 5 seasons.
- Corner and foul odds are mostly NOT in these files. Backtesting corners against real bookmaker odds will be limited; evaluate corners mainly on calibration (Brier/log loss) and flag this clearly in the UI.

### 8.2 Live (free tiers, keep usage low)
- **API-Football** (free tier, about 100 requests/day): upcoming fixtures, lineups, injuries, results. Cache everything in Supabase and never re-request data we already have.
- **The Odds API** (free tier, small monthly quota): current odds for upcoming matches. Request only the leagues and markets we need and log the remaining quota after each call. Stop calling when the quota is nearly used up.
- Check terms of service before scraping FBref or Understat. Prefer APIs and CSVs. If scraping is used, isolate it in its own module so it can break without breaking the app.

### 8.3 Team name normalization
Different sources name teams differently ("Man United" / "Manchester United"). Use the `team_aliases` table and a single `normalize_team()` function. Unmatched names must raise a clear warning, not silently create duplicates.

## 9. Backtesting (`backtest.py`)

- **Walk-forward only**: for each matchday (or week), fit on all earlier data, predict that period, move forward. Never train on the future.
- Metrics per market:
  - Brier score and log loss
  - Calibration table (predicted probability buckets vs actual hit rate)
  - Simulated ROI using the value-bet rules from section 6 and historical odds
  - Closing line value (CLV) where closing odds exist
  - Number of bets, hit rate, max drawdown
- Compare against a baseline: the bookmaker's margin-removed probabilities. If we cannot beat or match the baseline on log loss, the market is "rejected".
- Write the verdict into `market_status`. The value-bet finder only uses markets with status `approved`. Markets marked `experimental` are shown separately with a warning.
- Be skeptical of good results: avoid tuning parameters on the full dataset, keep a final untouched test season, and report ROI with the number of bets.

## 10. API (FastAPI)

| Method | Path | Purpose |
|---|---|---|
| GET | `/health` | health check |
| GET | `/fixtures?date=YYYY-MM-DD` | upcoming matches with predictions |
| GET | `/fixtures/{id}` | one match: all market probabilities, odds, edges |
| GET | `/value-bets?date=...` | ranked value bets (empty list means no bet) |
| GET | `/markets/status` | backtest verdict per market |
| GET | `/paper-bets` | list paper bets |
| POST | `/paper-bets` | place a paper bet (from a value bet or manual) |
| POST | `/paper-bets/{id}/settle` | settle manually if auto-settle fails |
| GET | `/performance` | bankroll curve, ROI, hit rate, CLV, per-market breakdown |
| GET | `/settings`, PUT `/settings` | thresholds and bankroll |

Settlement runs automatically in the daily job when match results arrive.

## 11. Frontend (Next.js, mobile-first)

Design for a phone screen first: single column, large tap targets, dark mode friendly.

### Screens
1. **Today / Value Bets** (home)
   - Ranked list of value bets. Each card shows: match, market and selection, odds, our probability, market probability, edge, EV, suggested stake, and a **Place paper bet** button.
   - If none: a clear "No bet today" state.
   - Filter by market and league.
2. **Fixtures**
   - Upcoming matches by date. Tap one to open the match detail.
3. **Match detail**
   - All markets with our probability vs bookmaker odds side by side, edge highlighted, expected goals and corners, and a market status badge (approved / experimental).
4. **Paper bets**
   - Open and settled bets, profit/loss per bet.
5. **Performance**
   - Bankroll chart, ROI, hit rate, CLV, breakdown per market and league.
6. **Model health**
   - Backtest results per market: calibration chart, Brier/log loss, verdict. Shows honestly which markets are trustworthy.
7. **Settings**
   - Bankroll, min edge, min EV, Kelly fraction, max stake, odds range.

Show a visible disclaimer: *"Predictions are estimates, not guarantees. Paper trading only."*

## 12. Scheduled jobs (GitHub Actions)

- `daily_update.yml` (cron, once or twice per day):
  1. Fetch new results and fixtures
  2. Update the `matches` table
  3. Refit models if new results exist
  4. Fetch odds (respect quota)
  5. Generate predictions and value bets
  6. Settle finished paper bets
- `keepalive.yml` (every few days): simple query to Supabase so the free project does not pause.
- Secrets live in GitHub Actions secrets, never in the repo.

## 13. Environment variables (`.env.example`)

```
SUPABASE_URL=
SUPABASE_SERVICE_KEY=        # backend and jobs only, never exposed to the browser
SUPABASE_ANON_KEY=           # frontend, read-only access
DATABASE_URL=                # Supabase Postgres connection string
API_FOOTBALL_KEY=
ODDS_API_KEY=
NEXT_PUBLIC_API_BASE_URL=
```

Never commit real keys. Use Row Level Security on Supabase tables the frontend reads directly.

## 14. Build phases

### Autonomous build rules

- After each phase, run that phase's tests and its "Done when" check. Continue automatically only if everything passes.
- Keep a `PROGRESS.md` file: for each phase, write what was built, which tests ran, and the result (pass/fail), so the owner can review later.
- If a check fails, debug and fix it. If it still fails after several honest attempts, stop and write the problem in `PROGRESS.md` instead of skipping it or faking a pass.
- **Never tune a model just to make a backtest look good.** If a market's backtest shows no edge, record the verdict as "rejected" or "experimental" and move on. That is a valid result, not a failure.
- **Do not invent data or API keys.** If a step needs credentials the owner hasn't provided (Supabase, API-Football, The Odds API), build everything that can be built and tested without them (use local fixtures or mocks), mark the step as "blocked: needs credentials" in `PROGRESS.md`, and continue with the phases that don't depend on it.
- Commit to git after each passing phase so any phase can be rolled back.
- At the very end, write a summary in `PROGRESS.md`: what works, what is blocked, which markets are approved, and what the owner must do next (add keys, run the import, deploy).

Complete and verify one phase before starting the next.

**Phase 1: Data foundation**
- Create Supabase schema.
- Import 5+ seasons of football-data.co.uk CSVs for the starting leagues, with team normalization.
- Done when: matches, results, corners, and historical odds are in the database and a script prints basic sanity stats (row counts per league and season, missing values).

**Phase 2: Goals module + value logic + backtest**
- Implement Poisson/Dixon-Coles for 1X2, over/under, BTTS.
- Implement `value.py` and `backtest.py`.
- Done when: a walk-forward backtest runs over past seasons and outputs Brier, log loss, calibration, ROI, and a verdict saved to `market_status`.

**Phase 3: Corners module**
- Negative Binomial corners model, evaluated separately.
- Done when: calibration and log loss are reported, and the verdict is saved. If there are no historical corner odds, mark it clearly.

**Phase 4: API**
- FastAPI endpoints from section 10, backed by Supabase.
- Done when: endpoints return real predictions for upcoming fixtures.

**Phase 5: Frontend**
- Next.js screens from section 11, mobile-first.
- Done when: the home screen shows ranked value bets (or "No bet today") on a phone-sized viewport.

**Phase 6: Live data + automation**
- API-Football and The Odds API integration with quota tracking.
- GitHub Actions daily job and keepalive.
- Done when: the app updates itself daily without manual steps.

**Phase 7: Paper trading + performance**
- Place, auto-settle, and track paper bets, plus CLV.
- Done when: the Performance screen shows real tracked results.

## 15. Rules for the coding agent

- Keep each market in its own module behind the `MarketModule` interface.
- Write unit tests for `value.py` (odds conversion, margin removal, edge, Kelly) and for the no-lookahead rule.
- Never hardcode thresholds; read them from config/settings.
- Log clearly. If data is missing or a team name can't be matched, warn instead of guessing.
- Do not add paid services or new dependencies without asking.
- Keep the README up to date with setup steps (create Supabase project, run schema, set env vars, run import, run backtest).
- Do not present any bet as "guaranteed" or "sure" anywhere in the UI or code comments.
