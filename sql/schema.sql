-- Football Value Bet Finder — Supabase / Postgres schema.
-- Safe to re-run: every object uses IF NOT EXISTS.
-- The service key bypasses RLS; the anon key gets read-only access (policies at the end).

create table if not exists leagues (
  id serial primary key,
  code text unique not null,        -- e.g. 'E0' (EPL), 'SP1', 'D1', 'I1', 'F1'
  name text not null,
  country text
);

create table if not exists teams (
  id serial primary key,
  name text not null,               -- canonical name
  league_id int references leagues(id),
  unique (name, league_id)
);

create table if not exists team_aliases (
  alias text primary key,           -- normalized source-specific name
  team_id int references teams(id)
);

create table if not exists matches (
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

create table if not exists odds (
  id bigserial primary key,
  match_id int references matches(id) on delete cascade,
  bookmaker text not null,
  market text not null,             -- '1x2', 'ou_goals', 'btts', 'ou_corners'
  selection text not null,          -- 'home', 'over_2.5', 'yes', ...
  line numeric,
  odds numeric not null,
  is_closing boolean default false,
  captured_at timestamptz default now(),
  -- makes repeat imports / live refreshes idempotent (line = 0 when unused)
  unique (match_id, bookmaker, market, selection, line, is_closing)
);

create table if not exists predictions (
  id bigserial primary key,
  match_id int references matches(id) on delete cascade,
  market text not null,
  selection text not null,
  line numeric,
  model_prob numeric not null,
  model_version text not null,
  created_at timestamptz default now()
);

create table if not exists value_bets (
  id bigserial primary key,
  match_id int references matches(id) on delete cascade,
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

create table if not exists paper_bets (
  id bigserial primary key,
  value_bet_id bigint references value_bets(id) on delete set null,
  match_id int references matches(id) on delete cascade,
  market text, selection text, line numeric,
  odds numeric not null,
  stake numeric not null,
  placed_at timestamptz default now(),
  result text default 'pending',    -- pending | won | lost | void
  profit numeric,
  closing_odds numeric              -- to measure closing line value (CLV)
);

create table if not exists market_status (
  market text primary key,
  status text not null,             -- 'approved' | 'experimental' | 'rejected' | 'not_approved'
  brier numeric, log_loss numeric, roi numeric, n_bets int,
  baseline_log_loss numeric,
  detail text,
  updated_at timestamptz default now(),
  -- Safe Picks (V2): market approval is stricter than V1's verdict.
  approved_for_picks boolean default false,
  model_version text,
  calibration_version text,
  buckets jsonb,
  holdout_stats jsonb,
  approval_detail jsonb
);

create table if not exists settings (
  key text primary key,
  value text
);

-- Existing V1 projects need the new Safe Picks columns on market_status.
alter table market_status add column if not exists approved_for_picks boolean default false;
alter table market_status add column if not exists model_version text;
alter table market_status add column if not exists calibration_version text;
alter table market_status add column if not exists buckets jsonb;
alter table market_status add column if not exists holdout_stats jsonb;
alter table market_status add column if not exists approval_detail jsonb;

-- Safe Picks (V2) tables. Append-only: existing V1 data is untouched.
create table if not exists research_notes (
  id bigserial primary key,
  match_id int references matches(id) on delete cascade,
  note_date date not null,
  payload jsonb not null,
  researcher_confidence text,
  created_at timestamptz default now(),
  unique (match_id, note_date)
);

create table if not exists safe_picks (
  id bigserial primary key,
  pick_date date not null,
  match_id int references matches(id),
  market text not null,
  selection text not null,
  raw_prob numeric not null,
  calibrated_prob numeric not null,
  safety_score numeric not null,
  penalties jsonb,
  fair_odds numeric not null,
  stage text not null,              -- 'provisional' | 'final'
  reasons jsonb,
  risks jsonb,
  rank int,
  model_version text,
  calibration_version text,
  user_odds numeric,
  played boolean default false,
  result text default 'pending',    -- pending | won | lost | void
  created_at timestamptz default now()
);

create table if not exists calibration_tables (
  market text not null,
  version text not null,
  table_json jsonb not null,
  created_at timestamptz default now(),
  primary key (market, version)
);

-- Indexes for the read paths used by the API.
create index if not exists idx_safe_picks_date on safe_picks (pick_date, rank);
create index if not exists idx_research_notes_match_date on research_notes (match_id, note_date);
create index if not exists idx_matches_kickoff on matches (kickoff);
create index if not exists idx_matches_status_kickoff on matches (status, kickoff);
create index if not exists idx_odds_match_market on odds (match_id, market);
create index if not exists idx_predictions_match_market on predictions (match_id, market);
create index if not exists idx_value_bets_created on value_bets (created_at desc);
create index if not exists idx_paper_bets_result on paper_bets (result);

-- Row Level Security: anon/authenticated clients may READ, never write.
-- The backend/jobs use the service key and are not restricted by these policies.
do $$
declare
  t text;
begin
  foreach t in array array[
    'leagues','teams','team_aliases','matches','odds','predictions',
    'value_bets','paper_bets','market_status','settings',
    'research_notes','safe_picks','calibration_tables'
  ] loop
    execute format('alter table %I enable row level security', t);
    execute format('drop policy if exists "anon_read" on %I', t);
    execute format(
      'create policy "anon_read" on %I for select to anon, authenticated using (true)', t
    );
    execute format('grant select on %I to anon, authenticated', t);
  end loop;
end $$;
