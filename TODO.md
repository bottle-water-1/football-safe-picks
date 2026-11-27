# Build checklist

Ordered list from `SPEC.md` section 14. Marked `[x]` only after tests/checks passed.
Honest blockers are recorded in `PROGRESS.md`; local fixtures/mocks were used where needed.

- [x] **Phase 1 — Data foundation**
  - [x] `sql/schema.sql` + RLS read policies
  - [x] Config, logging, DB helpers, env loader (Supabase HTTPS REST; no native driver)
  - [x] football-data.co.uk downloader with local cache
  - [x] Team normalization + CSV cleaning (warnings for unmatched names)
  - [x] History importer (leagues, teams, matches, odds) + sanity stats
  - [x] Tests + real import (36 CSVs, 14,019 matches, 811,701 odds rows)
  - [x] `sql/schema.sql` applied and full history imported into Supabase (verified over REST)
  - [ ] Owner must apply the schema once on any fresh Supabase project
- [x] **Phase 2 — Goals module + value logic + backtest**
  - [x] Poisson/Dixon-Coles goal model with time decay, no-lookahead
  - [x] `MarketModule` interface + registry; 1X2, goals O/U, BTTS modules
  - [x] `value.py` (implied prob, margin removal, edge, EV, Kelly, ranking)
  - [x] `evaluate.py` + walk-forward `backtest.py` + market_status verdicts
  - [x] Unit tests (value math, no-lookahead, holdout season), real backtest, recorded result
- [x] **Phase 3 — Corners module**
  - [x] Negative Binomial corners model + match/team O/U selections
  - [x] Calibration/log-loss evaluation + verdict (experimental if no corner odds)
  - [x] Tests + backtest run + recorded result
- [x] **Phase 4 — API**
  - [x] FastAPI health, fixtures, match detail, value-bets, markets/status
  - [x] Paper bets, performance, settings endpoints + local snapshot fallback
  - [x] Endpoint tests + real-snapshot smoke check
- [x] **Phase 5 — Frontend**
  - [x] Next.js app shell, mobile-first layout, disclaimer
  - [x] Home/value bets, fixtures, match detail, paper bets, performance, model health, settings
  - [x] History screen with labelled simulated walk-forward picks, odds and outcomes
  - [x] Build check (`npm.cmd run build`, `npx.cmd tsc --noEmit`) + recorded result
- [x] **Phase 6 — Live data + automation**
  - [x] API-Football fixtures + The Odds API odds with quota tracking
  - [x] Real Odds API event fallback for fixtures when API-Football free tier blocks current season
  - [x] Live scope covers top five leagues + UCL/UEL/UECL (8 competitions)
  - [x] `run_daily.py` orchestration
  - [x] GitHub Actions daily + keepalive workflows
  - [x] Tests (mocked) + live dry run + recorded result
  - [ ] Live automation is ready but unverified in GitHub until secrets/schema are added
- [x] **Phase 7 — Paper trading + performance**
  - [x] Place/auto-settle paper bets, CLV
  - [x] Performance metrics + API + UI wiring
  - [x] Tests + recorded result
- [x] **Final** — PROGRESS.md summary, README setup steps, git history (one commit per passing phase)
  - [x] Corrected holdout season, full backtest rerun and regenerated live snapshot
  - [x] Clarified that the value-bet date filter searches only the current snapshot (8 competitions)

## Safe Picks Analyst (SPEC_V2.md)

- [x] **V2 Phase 0 — Hardening**
  - [x] `API_ACCESS_KEY` required on POST/PUT/PATCH/DELETE and `/settings`
  - [x] Server-side Next proxy adds the key; browser never sees it
  - [x] CORS restricted to configured origins; wildcard ignored in production
  - [x] GitHub Actions import/backtest steps receive Supabase secrets
  - [x] Held-out verdict can no longer claim `approved` for a rejected market
  - [x] Backtest counts each match-selection once at the best available price
  - [x] Auth, CORS, label and count regression tests + full checks recorded
- [ ] **V2 Phase 1 — Features**
- [ ] **V2 Phase 2 — Safe markets, anchoring and calibration**
- [ ] **V2 Phase 3 — Safe backtest and market approval**
- [ ] **V2 Phase 4 — Research notes**
- [ ] **V2 Phase 5 — Picker and explanations**
- [ ] **V2 Phase 6 — API**
- [ ] **V2 Phase 7 — Frontend**
- [ ] **V2 Phase 8 — Daily automation and tracking**
