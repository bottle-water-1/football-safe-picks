# Build progress

Autonomous build log required by `SPEC.md` section 14. Each phase records what was built,
which checks ran, and the result. A failed check was fixed before the next phase started.
Work is committed and pushed to `bottle-water-1/football-safe-picks`; hosted verification is recorded
at the end of this file.

Status: V1 Phases 1-7 complete. V2 Safe Picks Analyst Phases 0-8 complete, committed, pushed and
verified by a successful hosted daily run.

---

## Phase 1 — Data foundation (commit `80727f8`)

**Built:** `sql/schema.sql` (Supabase/Postgres tables + read-only anon policies), config/logging/REST
database helpers without a native Postgres driver, football-data.co.uk downloader with local cache,
team-name normalization, history importer and sanity statistics.

**Checks:**
- `python -m pytest engine/tests/test_data.py` → **4 passed**.
- Real import: **36 CSVs, 14,019 matches, 811,701 odds rows**; counts and missing values printed by
  the importer and recorded in `data/processed/import_stats.json`.

**Result: PASS.** `sql/schema.sql` was applied during final verification through the direct
Postgres connection (which became available again), and all nine tables were verified over REST
with anon read-only access. The full local history was then imported into Supabase: **6 leagues,
178 teams, 14,019 matches and 811,701 odds rows**. PostgREST inserts are batched and retry-safe so
large imports survive dropped connections. The HTTPS REST path remains the primary runtime access
path; the local CSV/JSON fallback still works for fresh installs without credentials.

---

## Phase 2 — Goals module + value logic + backtest (commit `3ae8693`)

**Built:** Poisson/Dixon-Coles goal model with exponential time decay and strict
`kickoff < as_of` fitting; `MarketModule` interface and registry; 1X2, goals O/U and BTTS modules;
`value.py` (implied probability, proportional/shin margin removal, edge, EV, fractional Kelly,
ranking); `evaluate.py` (Brier, log loss, calibration, ROI, CLV, bookmaker baseline); walk-forward
`backtest.py` with a held-out final season and market-status verdicts.

**Checks:** no-lookahead and value-math unit tests passed; backtest run against the real CSV
history produced Brier, log loss, calibration, ROI and saved verdicts to `market_status.json`.

**Result: PASS.** Market verdicts are recorded below; no model was tuned to force an approval.

---

## Phase 3 — Corners module (commit `84db62a`)

**Built:** Negative Binomial corners model with match and team O/U selections; separate
calibration/log-loss evaluation for corners.

**Checks:** `python -m pytest engine/tests/test_corners.py` → passed; corner calibration and log
loss reported by the backtest and saved to market status.

**Result: PASS.** The source CSVs contain no historical corner odds, so the verdict is deliberately
`experimental` with calibration only — no invented ROI and no paper bets from this market.

---

## Phase 4 — API (commit `218c338`)

**Built:** FastAPI health, fixtures, match detail, value bets, markets/status, paper bets,
performance and settings endpoints; local snapshot fallback; paper-trading bridge.

**Checks:** `python -m pytest api/tests -q` → **4 passed**; real-snapshot smoke check returned
predictions for fixtures. Settings numbers are serialized with `:g` so whole values round-trip
cleanly.

**Result: PASS.** Endpoints serve real model predictions; after the schema was applied the daily
snapshot is also mirrored into Supabase (predictions, odds and market verdicts).

---

## Phase 5 — Frontend (commit `1eba9f3`)

**Built:** Next.js App Router + TypeScript + Tailwind mobile-first shell and all seven screens:
home/value bets, fixtures, match detail, paper bets, performance, model health, settings. Includes
the permanent "predictions are estimates, not guarantees / paper trading only" disclaimer and an
explicit **No bet today** state.

**Checks:** `npm.cmd run build` → **PASS** (8 routes, Next.js 16.4.6 / Turbopack);
`npx.cmd tsc --noEmit` → **PASS**; `npm.cmd audit --omit=dev` → **PASS** after upgrading Next.js to
16.4.6. Final re-run after all edits: build and type-check both **PASS**.

**Result: PASS.**

---

## Phase 6 — Live data + automation (commit `8f8b2d1`)

**Built:** API-Football fixture fetch and The Odds API odds fetch with local quota ledgers,
`engine/run_daily.py` orchestration (fetch → fit → predict → rank → settle → mirror), daily and
keepalive GitHub Actions workflows, and an Odds API event fallback for fixtures.

**Checks:** mocked live-fetch/quota tests passed; live dry run and live run succeeded with
`source: the-odds-api`, initially **20 matches / 740 predictions** for the EPL, then expanded to
the top five leagues: **98 matches / 2,294 predictions, 0 value bets**. Quota calls are logged in
`data/processed/*_quota.json`.

**Result: PASS.** `blocked: needs credentials` for verifying the hosted GitHub Actions job: the
owner must add secrets in GitHub (the Supabase schema is already applied). API-Football's free plan rejects the current season
(`Free plans do not have access to this season, try from 2022 to 2024.`); the code passes a
configurable season and falls back to real Odds API events. The free Odds API key rejects
`h2h,totals,btts,corners` with HTTP 422, so the fetcher retries `h2h,totals`. Zero value bets is an
honest outcome because no market is currently approved.

---

## Phase 7 — Paper trading + performance (commit `ecd6422`)

**Built:** paper-bet placement, automatic settlement from real results, closing-line value (CLV),
performance metrics and API/UI wiring.

**Checks:** `python -m pytest engine/tests api/tests -q` → **25 passed** (final re-run after the
holdout fix: **27 passed**).

**Result: PASS.** The Performance screen is wired to real tracked results; with no approved market
there are no live paper bets to show yet.

---

## Final verification

- `python -m pytest engine/tests api/tests -q` → **33 passed** after the History changes.
- `npm.cmd run build` → **PASS** (9 routes, including `/history`); `npx.cmd tsc --noEmit` → **PASS**.
- Full all-league walk-forward backtest with monthly periods (`BACKTEST_FREQUENCY=M`; the weekly
  default was prohibitively slow and was stopped).
- During final verification, a holdout bug was found and fixed: season labels are `2024-25`, while
  the configured holdout was `2024`, so the held-out season had never actually been excluded. The
  backtest now matches by season start year and the verdict logic now reads the stored holdout
  metrics. Two regression tests cover both fixes. The final backtest was rerun with the fix and
  every verdict now includes separate held-out-season metrics.
- Regenerated the live snapshot with `python -m engine.run_daily` from `the-odds-api`. It now covers
  **8 competitions**: EPL, La Liga, Bundesliga, Serie A, Ligue 1, Champions League, Europa League
  and Europa Conference League. Final snapshot: **152 matches, 2,627 predictions, 0 value bets**.
  `/value-bets` returns `[]`, which is the honest result while no market is approved. The on-screen
  date filter only filters this snapshot; it does not fetch older matches, refit models, or change
  market verdicts.
- Added UEFA Champions League (`soccer_uefa_champs_league`, league code `UCL`) to the configured
  sports and taught the Supabase mirror to create previously unseen leagues/teams automatically,
  with a regression test. A transient Odds API TLS timeout caused one run to fall back to a labelled
  historical demo; the prior real snapshot was restored from Supabase, then a successful live run
  produced **116 matches across six competitions, including 18 UCL fixtures, with 2,553
  predictions and 0 value bets**.
- Added UEFA Europa League (`soccer_uefa_europa_league`, `UEL`) and UEFA Europa Conference League
  (`soccer_uefa_europa_conference_league`, `UECL`) to the default sports, sport/key maps and league
  metadata. The successful final fetch added **18 UEL + 18 UECL fixtures**, reaching the 152-match
  snapshot above.
- Applied `sql/schema.sql` and imported all local history into Supabase, then mirrored the live
  snapshots. Current row counts: **9 leagues, 265 teams, 14,177 matches, 816,227 odds rows,
  9,731 predictions, 4 market verdicts**. Added batched/retry-safe REST inserts with two regression
  tests; full suite re-run → **33 passed**.
- Added a **History** screen and `GET /history`. `engine.backtest` now writes a capped, recent sample
  of individual walk-forward picks to `data/processed/backtest_picks.json`, split between validation
  seasons and the held-out season. After the Phase 0 bet-count fix, the regenerated file contains
  **2,000 picks** (1,000 validation + 1,000 held-out; 816 won, 1,184 lost; 1,104 `1x2` and 896
  `ou_goals`), dated 2024-05-12 to 2025-05-25. Every row is labelled simulated, with price,
  model/market estimates, stake, result and
  final score. These are replayed decisions, not placed paper bets; endpoint tests cover the filters
  and honest empty fallback.
- All thresholds live in `engine/config.py`; no threshold is hardcoded in the model/value code.

### Market verdicts

All-league walk-forward, monthly refits, validation seasons 2019-20 through 2023-24, with the
2024-25 season held out entirely until the final test. See `data/processed/market_status.json` for
full metrics, calibration buckets and holdout results.

| Market | Status | Brier | Log loss | Bookmaker baseline | Bets | ROI | Held-out log loss |
|---|---|---:|---:|---:|---:|---:|---:|
| 1x2 | rejected | 0.2015 | 0.5902 | 0.5784 | 3,741 | +3.47% | 0.5893 (baseline 0.5731) |
| ou_goals | rejected | 0.2467 | 0.6873 | 0.6736 | 3,086 | +3.85% | 0.6855 (baseline 0.6721) |
| ou_corners | experimental | 0.2333 | 0.6611 | 0.6611 | 0 | n/a | 0.6672 (calibration only) |
| btts | experimental | 0.2498 | 0.6930 | 0.6930 | 0 | n/a | 0.6962 (calibration only) |

No market is approved. `1x2` and `ou_goals` lose to the bookmaker baseline on log loss and fail the
calibration gate, so they remain rejected even after the bet-count fix made their hypothetical ROI
positive. `ou_corners` and `btts` have no bookmaker odds in the source CSVs, so they are
calibration-only experiments with no ROI claims and no value bets. This is a valid result, not a
failed build. The bet counts above are now deduplicated to one entry per match/selection at the
chosen price; the old inflated counts (76,557 / 24,582) were a bookmaker-grouping bug.

## What is blocked / what the owner must do next

1. **Done:** `sql/schema.sql` was applied and the schema/data were verified over REST. On a fresh
   Supabase project the owner still needs to paste the schema into the SQL editor once.
2. Add `SUPABASE_URL`, `SUPABASE_SERVICE_KEY`, `SUPABASE_ANON_KEY`, `API_FOOTBALL_KEY` and
   `ODDS_API_KEY` to GitHub Actions secrets (they are already in the local `.env`). Set
   `API_FOOTBALL_SEASON` to a season the free plan can access if needed.
3. Verify the hosted daily job once GitHub secrets exist, then deploy the API and `web/` build.
4. Optional: set `RUN_BACKTEST=true` as a repository variable to refresh verdicts monthly in CI.
5. Keep treating BTTS/corners and any `experimental`/`rejected` market as non-betting markets.

---

## V2 Phase 0 — Hardening

**Built:** `SPEC_V2.md` adopted as the authoritative pivot spec. `api/security.py` now requires
`X-API-Key` from `API_ACCESS_KEY` on every POST/PUT/PATCH/DELETE and on `/settings` (read and write);
CORS defaults to `http://localhost:3000` and ignores `*` in production. The Next app routes owner-only
actions through `app/api/server/[...path]/route.ts`, which adds the key server-side so the browser
never holds it. The daily workflow YAML now supplies Supabase and provider secrets to the import and
backtest steps as well as `run_daily`. `engine/backtest.py` labels held-out verdicts with the final
market verdict, and counts a bet only once per match/selection at the chosen bookmaker price.
All V2 config defaults from `SPEC_V2.md` §13 live in `engine/config.py`; `api_access_key` is excluded
from settings overrides and API responses. The backtest now always refreshes the local verdict file
even when Supabase is available, and `api/repository.py` treats that file as the verdict source of
truth over an older embedded copy in `snapshot.json`.

**Checks:**
- `python -m pytest api/tests/test_api.py -q` → **8 passed** (401 without key, 401 with wrong key,
  settings read/write protection, restricted CORS helper, fresh verdict file override).
- `python -m pytest engine/tests/test_backtest.py -q` → **6 passed** (held-out label sync,
  one-count-per-selection at the best price, local verdict refresh with Supabase present).
- Targeted combined run → **14 passed**. Full `python -m pytest engine/tests api/tests -q` →
  **39 passed** (first attempt timed out beside the CPU-heavy regeneration; re-run cleanly).
- `npm.cmd run build` → **PASS** (10 routes, including the server-side key proxy);
  `npx.cmd tsc --noEmit` → **PASS**.
- Full `python -m engine.backtest` regeneration: **PASS**. The real run wrote deduplicated counts
  (`1x2` 3,741 bets, `ou_goals` 3,086), and the stored `market_status` now has `rejected` held-out
  labels for both rejected markets and `experimental` for the calibration-only markets. Because that
  process began before the local-file refresh fix, `data/processed/market_status.json` was rebuilt
  from the real Supabase rows after the run; no metrics were edited by hand.
- Regenerated history sample: **2,000 picks** (816 won, 1,184 lost; 1,104 `1x2`, 896 `ou_goals`).

**Result: PASS.** Phase 0 is complete; Phase 1 can start.

---

## V2 Phase 1 — Features

**Built:** `engine/analysis/features.py` with `FeatureValue` (value + sample size + missing columns)
and `StandingsRow`. Pure functions compute recent form (overall/home/away, time-weighted),
head-to-head, goal patterns (failed-to-score, clean sheets, first-half share, over rates),
referee context, rebuilt league standings, and rule-based importance flags. All of them go through
one strict `kickoff < as_of` gate, so the fixture being analysed and all later results are invisible.
`build_features()` normalizes live team names with the existing alias table and returns one
`FeatureValue` per feature; an already-fitted `GoalModel` can supply `home_advantage` with its own
sample size. New thresholds (congestion window, goal-profile lines, European/relegation spots,
referee bias minimum, high-scoring cutoff) live in `engine/config.py`, not in the feature code.

`engine/data/clean.py` now preserves nullable `HTHG/HTAG/HST/AST` from the raw CSVs; legacy frames
and synthetic tests without those columns report `sample_size=0` for the affected support metrics
instead of failing. Referee values are explicitly marked as context only, never as goal-market
inputs, matching the spec's honesty rule.

**Checks:**
- Real local import regeneration (`36` cached CSVs): **14,019 matches**, **811,701 odds rows**.
  First-half goals and shots on target are present in **14,018** matches (1 legacy row missing).
- `python -m pytest engine/tests/test_analysis_features.py -q` → **5 passed**:
  - a fixture at exactly the cutoff and a later match with 99/1234 goals, shots, cards and referee
    data produce *identical* feature values and sample sizes to the history without them;
  - known numeric checks (form 7/3 points per game, H2H 2 home wins, first-half share 7/16);
  - legacy CSV columns missing → `sample_size=0`/`None` and explicit `missing` fields;
  - importance is `unknown` early, then correctly flags title/Europe/relegation/dead-rubber and
    fixture congestion late;
  - rebuilt `E0` `2024-25` table at `2025-05-26T00:00:00Z` has 20 teams, all on 38 matches:
    Liverpool 84 (+45), Arsenal 74 (+35), Man City 71 (+28), Chelsea 69, Newcastle 66,
    Aston Villa 66, Nottingham Forest 65; Southampton 12 at the bottom.
- `python -m pytest engine/tests/test_data.py -q` → **4 passed** (nullable raw columns parsed and
  missing values tolerated).
- Full `python -m pytest engine/tests api/tests -q` → **44 passed** (corrected from an initial
  miscount; 39 Phase 0 tests + 5 new feature tests).

**Result: PASS.** Phase 1 is implemented and verified; no phase 2 code had been started at that point.

---

## V2 Phase 2 — Safe markets, anchoring and calibration

**Built:** `engine/analysis/safe_markets.py` derives every enabled safe selection from one
`GoalGrid`: singles, double chance (`1X/12/X2`), draw-no-bet, selected totals and team goals, with
BTTS available only behind the existing config flag. Complementary selections are generated from
the same anchored singles (or as explicit complements), so `1X + 2`, `12 + X`, `X2 + 1`, each
over/under pair and each DNB pair always sum to 1. Raw probabilities blend the grid with empirical
rates from Phase 1 features (`MODEL_WEIGHT`), then anchor in log-odds space to margin-removed
bookmaker probabilities (`MARKET_BLEND_WEIGHT`) or shrink toward league base rates computed from
strictly prior matches when no odds exist. Large model/market disagreements set `disputed` using
`DISPUTE_GAP`.

`engine/analysis/calibration.py` fits monotonic isotonic (or optional Platt) calibration **per
market** from walk-forward validation rows only. Holdout and in-sample rows are explicitly ignored
and reported; `calibrate_probabilities()` refuses to return an uncalibrated probability, so nothing
can be ranked before calibration. Tables carry a deterministic version and serialize to JSON for
the Phase 3 database. New thresholds (safe market list/lines, shrink weight, calibration method,
minimum sample, clip range and OOS split names) are in `engine/config.py`.

**Checks:**
- `python -m pytest engine/tests/test_safe_markets.py -q` → **7 passed**: grid complement sums;
  anchored probabilities still sum correctly; full-weight market anchoring and the dispute flag;
  base-rate shrinkage without odds; empirical blending with known 0.75 rate; league base rates
  ignore a future 99-0 match; uncalibrated probabilities raise before ranking.
- `python -m pytest engine/tests/test_calibration.py -q` → **3 passed**: flipping holdout and
  in-sample outcomes leaves the fitted table and version unchanged, while changing an OOS outcome
  changes both; an overconfident 0.80 forecast with 60% actual hits calibrates to about 0.60;
  calibration is monotonic and refuses fewer than the configured OOS sample.
- Targeted Phase 1 + Phase 2 run → **15 passed**.
- Full `python -m pytest engine/tests api/tests -q` → **54 passed**.

**Result: PASS.** Phase 2 is implemented and verified; market approval and the safe backtest are
not done yet, so the app must still say no market is approved for safe picks.

---

## V2 Phase 3 — Safe backtest and market approval

**Built:** `engine/safe_backtest.py`, an annual (`SAFE_BACKTEST_FREQUENCY=YS`) walk-forward replay
over the full local history. At each period start it freezes a `GoalModel`, the Phase 1 feature
values (form, head-to-head, goal profile, standings, referee context, importance) and league base
rates, all using only `kickoff < as_of` matches; the final `2024-25` season is held out completely.
Every enabled safe selection is generated from the same grid (double chance, draw-no-bet, selected
totals and team goals; corners and BTTS remain disabled), anchored to margin-removed odds where
available and shrunk to prior-only league base rates otherwise. Isotonic calibration is fitted per
market on validation forecasts only and applied to both splits. A market is approved only when its
calibrated `>= 0.80` bucket has `n >= 300` and `|actual - predicted| <= 3pp` on **both** validation
and held-out data; everything else is `not_approved` and cannot be ranked. Selection uses
`safety_score = calibrated_prob - sample_size_penalty - dispute_penalty - research_penalty -
volatility_penalty`, one pick per match, top `picks_per_day`, with an explicit no-pick day when
nothing qualifies.

Added `safety_score()`/`sample_size_penalty()` to `engine/analysis/safe_markets.py`, the new
threshold fields in `engine/config.py` (bucket edges, backtest frequency, four penalties,
`MIN_PICK_SAMPLE_SIZE`, `DIVERSITY_SCORE_TOLERANCE`), and the V2 calibration/approval/pick tables
and columns in `sql/schema.sql`. Reports persist as JSON locally and, when Supabase is reachable,
to the V2 schema.

**Checks:**
- `python -m pytest engine/tests/test_safe_backtest.py -q` → **10 passed**, including a regression
  test that the `2024-25` holdout season never enters validation periods, and that a frozen cache
  ignores fixtures at or after the cutoff.
- Full `python -m pytest engine/tests api/tests -q -p no:warnings` → **64 passed**.
- Real `python -m engine.safe_backtest`: **153,232 validation forecasts** over six annual refits
  (2019–2024) and **29,834 held-out forecasts**. Full report written to
  `data/processed/safe_backtest.json` and verdicts to `data/processed/safe_market_status.json`
  (both gitignored). The Supabase write failed with `DatabaseError` because the updated
  `sql/schema.sql` has not yet been applied in this project, so the local JSON fallback was used;
  no figure was edited by hand.

**Market verdicts (calibrated `>= 0.80` bucket, predicted → actual):**

| Market | Status | Validation | Held-out | Calibration version |
|---|---|---:|---:|---|
| `dnb` | approved | n=1,808, 86.3% → 86.3% | n=328, 86.2% → 88.4% | `7f9ed8abbf4c` |
| `double_chance` | approved | n=5,303, 84.9% → 84.9% | n=1,082, 84.5% → 84.1% | `95fdedfe3bce` |
| `team_goals` | approved | n=3,152, 86.2% → 86.2% | n=558, 85.8% → 88.7% | `f709e9da851a` |
| `totals` | approved | n=2,487, 82.6% → 82.6% | n=483, 82.0% → 83.9% | `055a09b9bec7` |
| `singles` | not_approved | n=61, 93.2% → 93.4% | n=7, 92.3% → 85.7% | `f3be04703a43` |

`singles` fails the sample gate on both splits and its held-out gap is −6.6pp, so it is never
ranked. In plain English the approved markets mean, for example, "when the app says 84%, it landed
84% of the time (n = 1,082)" — never a promise.

**Hypothetical daily-top replay** (approval gate, `min_safe_prob=0.80`, `min_fair_odds=1.12`,
`min_pick_sample_size=20`, stats-only research penalty, no research and no placed bets):
**1,160 days** replayed, 1,025 with picks and 135 no-pick days; **2,446 picks / 2,129 wins =
87.04%**; 72.49% of days had all picks hit; longest losing streak 3 picks over 5 days. Held-out:
414 picks / 367 wins = **88.65%**, split `team_goals` 1,462/1,284 (87.82%), `double_chance`
605/525 (86.78%), `totals` 366/310 (84.70%), `dnb` 13/10 (76.92%). The reported +15% ROI is based
on a single priced pick, so it is **not** a betting claim.

**Result: PASS.** Market approval is now backed by held-out data, not fitted in-sample. The owner
must apply the updated `sql/schema.sql` in Supabase before hosted backtests persist there; until
then the local JSON verdicts are the source of truth. V1 markets remain rejected and no pick is
described as sure, guaranteed or a safe bet.

---

## V2 Phase 4 — Research notes

**Built:** `engine/research.py` implements research mode "A" end to end. `parse_research_note()`
strictly validates Claude's JSON (allowed roles/statuses/impacts/rotation risks/confidences, ISO
dates, source URLs) and collects every field error before returning anything, so a malformed note
is rejected whole instead of half-applied. Team names go through the existing `TeamNormalizer`
and aliases; unmatched teams and missing entries are warnings and produce no silent guess.
`adjust_xg()` applies the configured multipliers (key attacker out/high x0.90, medium x0.95,
doubtful counts half; defender/keeper out boosts the opponent x1.08/x1.10; likely rotation shrinks
both sides and adds a penalty; unconfirmed lineup and low confidence add further penalties), then
caps the total change at +/-20% of expected goals. `rescale_grid()` rebuilds the score grid from
the adjusted lambdas, `market_probabilities()` and `calibrate_probabilities()` recompute every
selection, and `safety_score()` re-ranks with the new research penalty. Picks start
**Provisional** and only become **Final** when a matching note is applied (with
`REQUIRE_RESEARCH=true`); reasons explicitly say "no absences reported in the research notes"
instead of claiming there are no injuries. `apply_research_notes()` re-ranks the whole slate.
Validated notes and sources persist to the `research_notes` table (service key stays in the
backend). `ManualProvider` reads pasted notes; `LLMSearchProvider` is only a documented stub that
raises `NotImplementedError` — no paid service or new API key.

`engine/brief.py` builds the copyable brief: shortlisted matches by provisional safety score
(capped by `BRIEF_MAX_MATCHES`), their stats, a six-point checklist (injuries/suspensions, lineup,
rotation, tactics, motivation, unusual context), instructions to use the web, cite sources, write
"not found" when unknown and answer only with JSON, plus the full schema and a short example.

**Checks:**
- `python -m pytest engine/tests/test_research.py -q -p no:warnings` → **7 passed**:
  valid note parses and adjusts both sides; malformed note is rejected whole with field paths
  (including invalid JSON); unmatched team is a warning with no guessed adjustment; six stacked
  absences are capped at 0.80/1.20; applying a note promotes a pick from Provisional to Final and
  changes its calibrated probability, fair odds and safety score; brief contains the checklist,
  schema and example; the LLM stub raises `NotImplementedError`.
- Full `python -m pytest engine/tests api/tests -q -p no:warnings` → **71 passed**.

**Result: PASS.** The manual research loop is ready for the picker/API work; no research is
invented and no pick is presented as guaranteed.

---

## V2 Phase 5 — Picker and explanations

**Built:** `engine/picker.py` turns calibrated safe-market probabilities into the daily list.
Each (fixture, market) must pass the calibrated-probability gate (`MIN_SAFE_PROB`), market
approval, fair odds (`MIN_FAIR_ODDS`) and `MIN_PICK_SAMPLE_SIZE`; uncalibrated rows are skipped
 outright. The best-scoring selection per match wins, so correlated picks from one match never
 appear together. The slate is ranked by safety score with a league-diversity preference when
 scores are within `DIVERSITY_SCORE_TOLERANCE`, capped by `PICKS_PER_DAY` (2–3 from config), and
 returns the explicit **"No safe pick today"** state when nothing qualifies. Every pick keeps its
 raw and calibrated probabilities, penalties, fair odds, stage, reasons, risks, model/calibration
 versions and creation time. `evaluate_user_odds()` compares the owner's typed price with
 `fair_odds x ODDS_MARGIN_BUFFER` and returns `worth_it`, implied probability, the difference from
 our probability, and the exact "Price too low..." message. `accumulator_probability()` and
 `reality_check()` show the combined hit rate, each pick's loss rate ("1 in N"), the correlation
 warning that singles are safer, and the bookmaker-margin warning.

`engine/explain.py` produces 3–6 rule-based reasons and 1–3 risks from real feature values
(recent form, head-to-head, goal profile, referee context, rebuilt standings, importance flags)
and always quotes the sample size next to a statistic. Referee facts stay context-only. Added
`MIN_PICKS_PER_DAY`/`MAX_PICKS_PER_DAY` to `engine/config.py` so the daily-list range is not
hardcoded.

**Checks:**
- `python -m pytest engine/tests/test_picker.py -q -p no:warnings` → **8 passed**: one pick per
  match keeps the best selection; all four eligibility gates reject independently; empty slate
  gives "No safe pick today"; fair odds are exactly `1 / probability`; worth-it/too-low/invalid
  odds messages and differences; accumulator product and reality-check lines; diversity prefers a
  second league when scores are close; reasons quote `n=6` and real form counts with 3–6 reasons
  and 1–3 risks.
- Full `python -m pytest engine/tests api/tests -q -p no:warnings` → **79 passed**.

**Result: PASS.** The picker is honest about thresholds and correlation; no pick is described as
sure or guaranteed, and no bet is placed automatically.

---

## V2 Phase 6 — Safe Picks API

**Built:** `engine/safe_service.py` rebuilds Safe Picks from the live snapshot, local CSV history
and the Phase 3 backtest report. It fits one goal model strictly before today's kickoffs, rebuilds
all Phase 1 features for each fixture, derives and calibrates every enabled safe market, and uses
the stored approval flags. Markets without a calibration table are never ranked. `api/routes/safe_picks.py`
adds all ten endpoints: `/safe-picks`, `/safe-picks/performance`, `/matches/{id}/analysis`,
`/research-brief`, `/research-notes`, `/safe-picks/{id}/odds`, `/played`, `/settle` and
`/markets/pick-status`. `api/repository.py` stores daily picks and pasted notes in local JSON with
best-effort Supabase mirroring; edits (user odds, played, settled, note-applied stage) survive
snapshot refreshes. Owner writes remain protected by `X-API-Key`; CORS now lists PATCH/DELETE too.
A smoke check found and fixed a real bug: approval rows are objects, so their `approved_for_picks`
flag must be read, not their dict truthiness — `singles` is correctly `not_approved`.

**Checks:**
- `python -m pytest api/tests/test_safe_api.py -q -p no:warnings` → **6 passed** (401 without key,
  400 with field paths for a malformed note, note promotion, odds verdicts, played/settle/performance,
  no-pick state, analysis, and the approval-flag regression).
- Full `python -m pytest engine/tests api/tests -q -p no:warnings` → **85 passed**.
- Real snapshot smoke check (`date=2026-11-27`, 5 fixtures): `/safe-picks` returned **1 high-probability
  pick** — Werder Bremen vs Borussia Monchengladbach, `totals over_1.5`, calibrated **84.31%**,
  fair odds **1.19**, supporting sample **n=374**, stage Provisional — with the Reality check panel.
  `/research-brief` produced a 3,131-character brief; `/matches/{id}/analysis` returned 11 factor
  groups and 16 calibrated markets; `/markets/pick-status` showed `dnb`, `double_chance`,
  `team_goals`, `totals` as approved and `singles` as not approved. The Supabase mirror failed with
  `DatabaseError` because the V2 schema is still not applied here, so `data/processed/safe_picks.json`
  (gitignored) is the local source of truth.

**Result: PASS.** The API serves real picks from the current live snapshot; the empty state is
available when no market clears the gates.

No bet is presented as guaranteed or sure. This is paper trading only, not financial advice.

---

## V2 Phase 7 — Frontend

**Built:** The Next.js shell is now Safe Picks Analyst. The home screen is Today's Picks: up to three
cards with match/kickoff, plain-language selection, Safety %, fair odds and a "don't take below"
price, Provisional/Final badge, grounded reasons with sample sizes, risks, live bookmaker-odds
verdict, "I played this" and a match-analysis link. Underneath are the combined probability warning
and the permanent Reality check panel; failing the gates shows **No safe pick today**. New screens:
Research (copy brief, paste Claude JSON, plain-language validation errors, applied-note list),
Pick tracker (stored picks, played/result status, manual settlement and running hit rate), Match
analysis (Form, Head-to-head, Goals profile, Table and importance, Referee, Research notes, All
markets), Model health (approval table, per-market calibration charts, daily top-3 replay) and
Advanced (V1 fixtures/value bets/history/paper bets/performance). Settings now exposes V2
thresholds, weights and penalties while keeping secrets environment-only.

Three read endpoints were added for the UI: `/safe-picks/history`, `/safe-picks/model-health` and
`GET /research-notes`; `/safe-picks` now returns `odds_margin_buffer` so price checks use the
configured value instead of a hardcoded one. The Next server proxy allows research notes and pick
odds/played/settle actions, and API validation errors that arrive as lists are rendered in plain
language. The README now documents the daily workflow: brief → paste research JSON → enter odds →
play or skip.

**Checks:**
- `python -m pytest api/tests/test_safe_api.py api/tests/test_api.py -q -p no:warnings` → **15 passed**.
- Full `python -m pytest engine/tests api/tests -p no:warnings --tb=short` → **86 passed**.
- `npx.cmd tsc --noEmit` → clean; `npm.cmd run build` → **passed**, 13 static pages generated.
- Real local smoke at phone size (headless Chrome, 390×844): home rendered the current Werder Bremen
  vs Borussia Monchengladbach pick with **84.3%**, fair odds **1.19**, Provisional badge, Reasons,
  Risks, odds input, "I played this", combined probability and Reality check. Setting the date to
  `2030-01-01` rendered **No safe pick today** with no misleading combined figure. Research,
  Model health, Tracker, Advanced and V1 Value bets all rendered their expected panels at the same
  viewport, and the permanent footer text appeared.
- Real API smoke: `/safe-picks/model-health` showed 5 markets (4 approved), 1,160 replayed days and
  14,758 calibration points for `dnb`; `/research-notes` returned 0 notes before any paste;
  `/research-brief` contained no disallowed promise wording.

**Result: PASS.** Phase 7 only adds views and read support; thresholds, research rules and pick
eligibility still live in the engine. Hosted Actions secrets, a configured `API_ACCESS_KEY`, the V2
Supabase schema, live team news and automatic LLM search remain owner-side or blocked as recorded
above.

---

## V2 Phase 8 — Daily Safe Picks automation

**Built:** `engine/run_daily.py` now shares `safe_service.rows_from_daily()` with the API, stores the
day's provisional Safe Picks, and settles past pending picks from snapshot/history results using the
same `selection_outcome()` rules as the backtest. Real winner/loser/void outcomes are written as
`won`/`lost`/`void` with the score, settlement time and `settled_by=results`; future kickoffs are
skipped and unknown results stay pending. `--settle-only` settles both V1 paper bets and Safe Picks
without rebuilding the list, and the CLI reports stored/settled counts. The manual
`/safe-picks/{id}/settle` endpoint remains available as a fallback.

`api/repository.py` now keys stored picks by natural identity (match id/teams + market + selection +
line) instead of daily rank, so reruns preserve the stable id, manual bookmaker odds, played marks
and results. A pick that no longer qualifies is kept as `superseded=True` only when the owner has
already priced, played or settled it; today's API views hide those archived rows while Tracker
history retains them. `upsert_safe_picks()` also replaces one date's Supabase rows instead of
appending duplicates. `safe_service._fit_as_of()` now uses the earliest kickoff (or `now`, if
earlier), so a historical demo slate can never fit on its own results. `ResearchablePick.as_dict()`
carries `volatility_penalty` through the same path.

`.github/workflows/daily_update.yml` runs `python -m engine.safe_backtest` unless
`RUN_SAFE_BACKTEST=false`, then runs `run_daily` for Safe Picks storage and settlement, and uploads
`snapshot.json`, `safe_backtest.json` and `safe_picks.json`. README now documents the commands and
the tracker/auto-settlement behaviour.

**Checks:**
- `python -m pytest engine/tests/test_run_daily.py -q -p no:warnings --tb=short` → **7 passed**.
  New tests cover daily storage plus result settlement, rerun state preservation and stale-row
  archiving, future-pick skipping, draw-no-bet voids and the strict fit cutoff.
- Full `python -m pytest engine/tests api/tests -p no:warnings --tb=short` → **90 passed**.
- Real `python -m engine.run_daily --dry-run`: labelled `historical-demo` snapshot with 19 matches,
  703 predictions and 0 value bets; **3 Safe Picks stored for 2025-05-25 and 3 settled from real
  results** (`team_goals`, `home_over_0.5`, all won on historical scores). The existing
  `2026-11-27` `totals over_1.5` pick remained pending, confirming reruns preserve other dates.
- Real API smoke (uvicorn on localhost): `/safe-picks/history` returned **4 tracked picks** with
  3 settled wins; the embedded and standalone `/safe-picks/performance` responses both reported
  **3 settled, 3 wins, 100% hit rate**. These are replayed picks, not placed bets.
- `git diff --check` → no whitespace errors (Git only reported routine LF→CRLF normalization notices).

**Approved markets used by the stored picks:** `dnb`, `double_chance`, `team_goals` and `totals`
from the Phase 3 held-out approval gate. `singles` remains `not_approved`; corners and BTTS remain
disabled. Every stored pick still shows its probability and `1 / probability` fair odds, and the
Reality check stays on the home screen.

**Result: PASS.** A real dry run produced Safe Picks and settled past picks from results, and the API
served the updated tracker. The following remain owner-side or blocked: hosted GitHub Actions cannot
be verified until repository secrets are added; local `.env` has no `API_ACCESS_KEY`, so runtime
writes and `/settings` require the same value in FastAPI and Next; the V2 Supabase schema has not
been applied here, so the mirror logs `DatabaseError` and local JSON is the source of truth;
API-Football's free tier rejects the current season, so the Odds API event fallback is used; live
injuries, lineups, suspensions and tactics are unavailable free, so the manual research brief flow
is required. V1 still has no approved market and `/value-bets` correctly returns `[]`. No remote is
configured, so nothing was pushed. No pick is described as sure, guaranteed or a safe bet.

### Owner next steps

1. Apply the current `sql/schema.sql` in Supabase and add all provider/Supabase keys to Actions
   secrets. Set `RUN_SAFE_BACKTEST=false` only if deliberate; calibration runs by default.
2. Set the same `API_ACCESS_KEY` for the Python API and Next server before using write endpoints.
3. Verify one hosted daily run, then deploy the API and `web/` build.
4. Use the daily brief → paste Claude JSON → enter bookmaker price → play or skip workflow; settle
   manually only when the hosted result feed cannot resolve a pick.

---

## Local setup verification and Supabase mirror fix

**Done:** Applied the current `sql/schema.sql` through the working `DATABASE_URL`; verified the three
missing V2 tables, their columns and three `anon_read` policies. Generated an `API_ACCESS_KEY`, wrote
the same value to the gitignored root `.env` and `web/.env.local`, and set `CORS_ORIGINS` for
localhost. `/settings` now returns 401 without the key and 200 with it; Supabase REST returns 200
for `safe_picks`, `calibration_tables` and `research_notes`. `npx.cmd tsc --noEmit` and
`npm.cmd run build` both passed with the new env file (13 static pages).

**Fixed:** A real Supabase write timeout was found while mirroring calibration data. The five
calibration tables total about 12 MB; one PostgREST insert of all rows repeatedly hit `WriteTimeout`.
`engine/safe_backtest.py` now inserts one calibration table per request, and `engine/db.py` uses a
120-second HTTP client timeout. Full `python -m pytest engine/tests api/tests -p no:warnings
--tb=short` → **90 passed** after the fix. GitHub secrets and a remote are now configured; hosted Actions verification remains pending; no key
values were printed or committed.

---

## Hosted workflow import fix

**Found:** hosted run
`https://github.com/bottle-water-1/football-safe-picks/actions/runs/46010102098` failed in the
optional V1 backtest with `FileNotFoundError: data/processed/history_matches.csv`. The hosted import
step succeeded into Supabase, so `import_history()` skipped writing the gitignored local CSVs that
both backtests replay from.

**Fixed:** `engine/data/import_history.py` now always writes the local history snapshot, even when
Supabase import succeeds, while keeping `storage: supabase` in the stats. `engine/backtest.py` and
`engine/safe_backtest.py` now return empty frames when the CSVs are absent so their `main()` functions
import history first instead of crashing. Added two regression tests for the Supabase-success local
write and the missing-CSV loaders.

**Checks:** full `python -m pytest engine/tests api/tests -p no:warnings --tb=short` → **92 passed**.
A hosted rerun is required to confirm the workflow end to end.

---

## Final hosted verification (commit `b9acd88`)

**Run:** `https://github.com/bottle-water-1/football-safe-picks/actions/runs/46016191738` — run #4,
`workflow_dispatch`, head SHA `b9acd8893d46b5093ba7cf24543460e55025edc8`, completed
**success** at 2026-11-27T14:52:09Z. This is the fixed commit, not the earlier failed `ea2568e` runs.

**Steps:** history refresh, history import, safe-market calibration/approvals, daily Safe Picks
fetch + storage + settlement, and artifact upload all concluded **success**. The optional V1 backtest
was **skipped** because `RUN_BACKTEST` was disabled; no `DatabaseError` or traceback appeared in the
rendered job page. Artifact `football-daily` exists and is not expired.

**Live state after the hosted run:** Supabase counts are `safe_picks` **4**, `calibration_tables`
**5**, `market_status` **9**, `research_notes` **0**. The hosted job added a `2026-11-27` `totals`
`over_1.5` provisional pick (rank 1, pending); the three historical `2025-05-25` picks remain settled
as wins. Local API check: `/settings` returns **401** without the key and **200** with it;
`/safe-picks/history` returns 4 tracked picks and `/safe-picks/performance` reports 3 settled, 3 wins.
These are replayed picks, not placed bets.

**What works:** the hosted daily loop (import → calibration → Safe Picks storage/settlement →
artifact), local CSV fallback for backtests, batched multi-megabyte calibration writes, protected
write/settings endpoints, read-only anon Supabase access, the research-brief → JSON → priced-pick
workflow, and the Next type-check/build (13 static pages). Full local suite: **92 passed**.

**Approved markets:** `dnb`, `double_chance`, `team_goals`, `totals`. `singles` is `not_approved`;
corners and BTTS remain disabled. Every pick shows its probability and `1 / probability` fair odds,
and the Reality check panel remains on the home screen. No pick is described as sure, guaranteed or
a safe bet.

**Blockers / owner next steps:** deploy the API and `web/` build, then set deployed `CORS_ORIGINS`
to the real frontend origin. Live injuries, lineups, suspensions and tactics are unavailable on the
free tier, so manual research is still required; API-Football's free tier rejects the current season,
so the Odds API event fallback is used. V1 still has no approved market and `/value-bets` correctly
returns `[]`.

---

## Data freshness, Supabase-first snapshots, UTC filtering and held-out approvals

**Built:** `engine/data/fetch_history.py` can force-refresh the current and previous football-data
seasons (`--recent`) and knows when a season is active. The daily workflow now prints the seasons in
the local history and the newest match date per league, then fails when the newest match is more than
14 days old during the season. `HISTORY_LEAGUES` includes `SP2`, `D2`, `I2` and `F2` so promoted clubs
carry prior history; a team still below `min_team_matches` is reported as **no data, skipped** rather
than silently dropped.

`api/repository.py` now reads Supabase first and treats the local `snapshot.json` as an offline
fallback only. Supabase match/team/league ids are mapped back to names and codes, and both the API
and the daily job publish `snapshot_generated_at`, `snapshot_source` and `snapshot_date` to the
`settings` table. `engine/safe_service.py` also rebuilds the backtest verdicts from the hosted
`market_status` rows when they are newer than the local report, so deployed Model health shows the
hosted 95% intervals. Safe Picks date filtering parses and converts every kickoff to UTC before
choosing the date. A date with no fixtures now says
**No fixture data for this date (snapshot from …)** instead of **No safe pick today**; the UI adds a
UTC Today button, a Latest fixture date button and a skipped-teams card.

Safe-market approval now uses only the held-out seasons (`2025-26` and `2026-27`), reports a 95%
Wilson interval on the held-out hit rate, and surfaces the plain-English approval text on Model
health. The betting thresholds are unchanged: `min_safe_prob=0.80`, `min_fair_odds=1.12`,
`approval_min_n=300`, `approval_max_gap=0.03`, `min_pick_sample_size=20`. Research mode remains `A`,
ManualProvider remains the only research input, corners/BTTS stay disabled, and fair odds remain
`1 / probability`.

**Checks:**
- Refreshed local history: **80 CSV files, 28,039 matches, ~1,515,333 odds rows**. Seasons in the
  job history: `2019-20` through `2026-27`. Newest match per league (UTC): `D1 2026-11-22`,
  `D2 2026-11-22`, `E0 2026-11-23`, `E1 2026-11-25`, `F1 2026-11-22`, `F2 2026-11-23`,
  `I1 2026-11-23`, `I2 2026-11-25`, `SP1 2026-11-23`, `SP2 2026-11-23`.
- `python -m pytest engine/tests api/tests -p no:warnings --tb=short` → **102 passed**.
  New tests cover freshness gating, UTC date filtering, missing-fixture wording, skipped teams,
  holdout-only approval, Wilson intervals, Supabase-first snapshot loading, published snapshot
  metadata and hosted market-verdict fallback.
- `npx.cmd tsc --noEmit` → clean; `npm.cmd run build` → **PASS** (13 static pages).
- Local Supabase-first smoke: `source=supabase`,
  `generated_at=2026-11-26T15:43:30.935086+00:00`, 5 fixtures on `2026-11-27` and 20 on
  `2026-11-28`. The five raw UTC kickoffs on `2026-11-27` were
  `2026-11-27T19:30:00+00:00`, `2026-11-27T19:45:00+00:00`, `2026-11-27T19:45:00+00:00`,
  `2026-11-27T20:00:00+00:00` and `2026-11-27T20:00:00+00:00`; all were selected for that UTC date.
  The missing-date message used the snapshot timestamp, and the live slate produced two provisional
  picks (Werder Bremen vs Borussia Monchengladbach, `totals over_1.5`, `0.80205`; Venezia vs Bologna,
  `double chance 12`, `0.813016`) with Racing Santander reported as `no data, skipped`.

**Hosted verification:** the owner dispatched `daily-update` on `7db0974`; run
[46114539910](https://github.com/bottle-water-1/football-safe-picks/actions/runs/46114539910)
finished **success** at `2026-11-28T07:04:13Z`. Every required step passed: refresh CSVs, print
history coverage and check freshness, import history, the skipped optional V1 backtest, the
safe-market calibration/approval backtest (`06:10:52Z`–`07:03:17Z`), `run_daily`, and artifact upload.
The earlier run on `2c37c98` was cancelled by the old 45-minute job limit; the 120-minute limit fixed
that.

After the hosted run, Supabase reported `snapshot_generated_at=2026-11-28T07:03:30.766016+00:00`,
`snapshot_source=the-odds-api`, `snapshot_date=2026-12-10`, and row counts `safe_picks=6`,
`matches=28,258`, `odds=1,522,162`, `predictions=16,798`. The API read the snapshot from Supabase
with 5 fixtures on `2026-11-27`, 31 on `2026-11-28`, and the correct missing-date message
**No fixture data for this date (snapshot from 2026-11-28T07:03:30.766016+00:00)** for `2030-01-01`.
Racing Santander was still reported as `no data, skipped`; eight teams on the `2026-11-28` slate were
similarly explained instead of silently dropped.

The hosted market verdicts were read back from Supabase (not the stale local report): `dnb`,
`double_chance` and `team_goals` are approved on the two held-out seasons, `singles` and `totals`
are not. The held-out high-probability results are `dnb` n=444, predicted 86.0%, actual 89.0%,
95% interval 85.7%–91.6%; `double_chance` n=1,639, predicted 84.3%, actual 85.7%, interval
83.9%–87.3%; `team_goals` n=1,367, predicted 84.3%, actual 85.6%, interval 83.6%–87.3%.
`totals` failed approval because `holdout gap=-0.033 exceeds 0.030` (n=636, predicted 83.2%,
actual 79.9%, interval 76.6%–82.8%); `singles` failed on `holdout n=37 below 300`. The
deployed-facing service now rebuilds these verdicts from hosted `market_status` rows, so Model health
shows the intervals without depending on a local backtest file.

The long-running local `python -m engine.safe_backtest` process was not needed for this hosted
verification; its older local `safe_backtest.json` is intentionally superseded by the hosted rows.
No betting threshold was changed. V1 still has no approved market and `/value-bets` returns `[]`.
