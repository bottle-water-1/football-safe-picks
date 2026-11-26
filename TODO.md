# Build checklist

Ordered list from SPEC.md section 14. Mark items `[x]` only after their tests/checks pass.

- [ ] **Phase 1 — Data foundation**
  - [ ] `sql/schema.sql` + RLS read policies
  - [ ] Config, logging, DB helpers, env loader
  - [ ] football-data.co.uk downloader with local cache
  - [ ] Team normalization + CSV cleaning (warnings for unmatched names)
  - [ ] History importer (leagues, teams, matches, odds) + sanity stats
  - [ ] Tests + run real import + record result
- [ ] **Phase 2 — Goals module + value logic + backtest**
  - [ ] Poisson/Dixon-Coles goal model with time decay, no lookahead
  - [ ] `MarketModule` interface + registry; 1X2, goals O/U, BTTS modules
  - [ ] `value.py` (implied prob, margin removal, edge, EV, Kelly, ranking)
  - [ ] `evaluate.py` + walk-forward `backtest.py` + market_status verdicts
  - [ ] Unit tests (value math, no-lookahead), real backtest, record result
- [ ] **Phase 3 — Corners module**
  - [ ] Negative Binomial corners model + match/team O/U selections
  - [ ] Calibration/log-loss evaluation + verdict (experimental if no corner odds)
  - [ ] Tests + backtest run + record result
- [ ] **Phase 4 — API**
  - [ ] FastAPI health, fixtures, match detail, value-bets, markets/status
  - [ ] Paper bets, performance, settings endpoints + local snapshot fallback
  - [ ] Endpoint tests + record result
- [ ] **Phase 5 — Frontend**
  - [ ] Next.js app shell, mobile-first layout, disclaimer
  - [ ] Home/value bets, fixtures, match detail, paper bets, performance, model health, settings
  - [ ] Build check + phone-sized verification + record result
- [ ] **Phase 6 — Live data + automation**
  - [ ] API-Football fixtures + The Odds API odds with quota tracking
  - [ ] `run_daily.py` orchestration
  - [ ] GitHub Actions daily + keepalive workflows
  - [ ] Tests (mocked) + dry run + record result
- [ ] **Phase 7 — Paper trading + performance**
  - [ ] Place/auto-settle paper bets, CLV
  - [ ] Performance metrics + API + UI wiring
  - [ ] Tests + record result
- [ ] **Final** — PROGRESS.md summary, README setup steps, git history
