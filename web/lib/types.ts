export type Id = string | number;

export interface Prediction {
  market: string;
  selection: string;
  line?: number | string | null;
  model_prob: number;
  model_version?: string | null;
  [key: string]: unknown;
}

export interface EdgeRow {
  market: string;
  selection: string;
  line?: number | string | null;
  bookmaker?: string | null;
  odds: number;
  model_prob: number;
  market_prob: number;
  edge: number;
  ev: number;
  model_status?: string;
  [key: string]: unknown;
}

export interface OddsRow {
  bookmaker: string;
  market: string;
  selection: string;
  line?: number | string | null;
  odds: number;
  is_closing?: boolean;
  [key: string]: unknown;
}

export interface Fixture {
  id: Id;
  league: string;
  season?: string;
  kickoff: string;
  home_team: string;
  away_team: string;
  status?: string;
  home_goals?: number | null;
  away_goals?: number | null;
  home_corners?: number | null;
  away_corners?: number | null;
  predictions?: Prediction[];
  odds?: OddsRow[];
  edges?: EdgeRow[];
  [key: string]: unknown;
}

export interface ValueBet {
  id?: Id | null;
  match_id: Id;
  market: string;
  selection: string;
  line?: number | string | null;
  bookmaker?: string;
  odds: number;
  model_prob: number;
  market_prob: number;
  edge: number;
  ev: number;
  suggested_stake_pct?: number | null;
  match?: Fixture | null;
  [key: string]: unknown;
}

export interface HistoryPick {
  id?: Id | null;
  match_id: Id;
  league?: string;
  season?: string;
  kickoff?: string | null;
  home_team?: string;
  away_team?: string;
  home_goals?: number | null;
  away_goals?: number | null;
  score?: string;
  market: string;
  selection: string;
  line?: number | string | null;
  bookmaker?: string;
  odds: number;
  model_prob: number;
  market_prob: number;
  edge?: number;
  ev?: number;
  stake_pct?: number;
  won: boolean;
  closing_odds?: number | null;
  split?: string;
  simulated?: boolean;
  [key: string]: unknown;
}

export interface MarketStatus {
  market: string;
  status: string;
  brier?: number | null;
  log_loss?: number | null;
  roi?: number | null;
  n_bets?: number | null;
  detail?: string | Record<string, unknown> | null;
  [key: string]: unknown;
}

export interface PaperBet {
  id: Id;
  match_id: Id;
  market: string;
  selection: string;
  line?: number | string | null;
  odds: number;
  stake: number;
  result?: string;
  profit?: number | null;
  closing_odds?: number | null;
  placed_at?: string | null;
  match?: Fixture | null;
  [key: string]: unknown;
}

export interface BreakdownRow {
  bets?: number | null;
  wins?: number | null;
  roi?: number | null;
  profit?: number | null;
  [key: string]: unknown;
}

export interface Performance {
  bankroll: number;
  current_bankroll: number;
  total_staked: number;
  profit: number;
  roi?: number | null;
  hit_rate?: number | null;
  n_bets: number;
  clv?: number | null;
  bankroll_curve: number[];
  by_market: Record<string, BreakdownRow>;
  by_league: Record<string, BreakdownRow>;
  [key: string]: unknown;
}

export interface Health {
  status: string;
  source: string;
  generated_at?: string | null;
  [key: string]: unknown;
}

export interface SettingsResponse {
  settings: Record<string, string>;
  source?: string;
  [key: string]: unknown;
}

export interface PlacePaperBetInput {
  match_id: Id;
  market: string;
  selection: string;
  line?: number | string | null;
  odds: number;
  value_bet_id?: Id | null;
  stake_pct?: number | null;
}

export interface SafeMatch {
  match_id?: Id;
  id?: Id;
  league?: string;
  kickoff?: string;
  home?: string;
  away?: string;
  home_team?: string;
  away_team?: string;
  [key: string]: unknown;
}

export interface OddsVerdict {
  user_odds: number;
  fair_odds: number;
  required_odds: number;
  worth_it: boolean;
  implied_probability?: number | null;
  difference?: number | null;
  message: string;
  [key: string]: unknown;
}

export interface SafePick {
  id?: Id | null;
  match_id: Id;
  match?: SafeMatch | null;
  pick_date?: string;
  rank?: number;
  market: string;
  selection: string;
  line?: number | string | null;
  raw_prob?: number | null;
  calibrated_prob: number;
  fair_odds: number;
  safety_score?: number | null;
  stage: string;
  reasons?: string[];
  risks?: string[];
  sample_size?: number;
  played?: boolean;
  result?: string;
  score?: string;
  user_odds?: number | null;
  odds_verdict?: OddsVerdict | null;
  [key: string]: unknown;
}

export interface RealityCheck {
  combined_probability?: number;
  lines?: string[];
  singles_are_safer?: boolean;
  [key: string]: unknown;
}

export interface FixtureDataStatus {
  requested_date?: string;
  latest_fixture_date?: string | null;
  fixture_count?: number;
  snapshot_from?: string;
  snapshot_source?: string;
  has_fixtures?: boolean;
  stale?: boolean;
  message?: string;
  [key: string]: unknown;
}

export interface SkippedTeam {
  team: string;
  home?: string;
  away?: string;
  fixture?: string;
  league?: string;
  kickoff?: string;
  reason: string;
  sample_size?: number;
  required_sample_size?: number;
  [key: string]: unknown;
}

export interface SafePicksResponse {
  date: string;
  picks: SafePick[];
  combined_probability: number;
  reality_check: RealityCheck;
  message: string;
  fixture_data?: FixtureDataStatus;
  skipped_teams?: SkippedTeam[];
  snapshot_from?: string;
  odds_margin_buffer?: number;
  [key: string]: unknown;
}

export interface SafePickPerformance {
  tracked_picks?: number;
  settled_picks?: number;
  wins?: number;
  hit_rate?: number | null;
  longest_win_streak?: number;
  by_market?: Record<string, { picks?: number; wins?: number }>;
  note?: string;
  [key: string]: unknown;
}

export interface SafePickHistory {
  picks: SafePick[];
  performance: SafePickPerformance;
  [key: string]: unknown;
}

export interface ResearchNoteSummary {
  date: string;
  matches: Array<{
    home?: string;
    away?: string;
    league?: string;
    confidence?: string;
    source_count?: number;
  }>;
  [key: string]: unknown;
}

export interface ResearchNotesResponse {
  notes: ResearchNoteSummary[];
  count?: number;
  [key: string]: unknown;
}

export interface ResearchPostResponse {
  date: string;
  applied: number;
  warnings?: string[];
  picks?: SafePick[];
  [key: string]: unknown;
}

export interface CalibrationPointRow {
  probability: number;
  calibrated: number;
  n: number;
}

export interface SafeMarketHealth {
  market: string;
  approved_for_picks: boolean;
  status: string;
  reason?: string;
  plain_english?: string;
  calibration_version?: string;
  n_samples?: number;
  calibration_method?: string;
  points?: CalibrationPointRow[];
  high_probability?: Record<string, unknown>;
  [key: string]: unknown;
}

export interface DailyTop {
  note?: string;
  days_replayed?: number;
  days_with_picks?: number;
  no_pick_days?: number;
  share_of_days_all_picks_hit?: number;
  overall?: {
    picks?: number;
    wins?: number;
    hit_rate?: number | null;
    roi?: number | null;
    n_priced_picks?: number;
  };
  validation?: {
    picks?: number;
    wins?: number;
    hit_rate?: number | null;
    roi?: number | null;
    n_priced_picks?: number;
  };
  holdout?: {
    picks?: number;
    wins?: number;
    hit_rate?: number | null;
    roi?: number | null;
    n_priced_picks?: number;
  };
  by_market?: Record<string, {
    picks?: number;
    wins?: number;
    hit_rate?: number | null;
  }>;
  [key: string]: unknown;
}

export interface SafeModelHealth {
  markets: SafeMarketHealth[];
  daily_top: DailyTop;
  generated_at?: string | null;
  note?: string;
  [key: string]: unknown;
}

export interface AnalysisFactor {
  value?: unknown;
  sample_size?: number;
  missing?: string[];
  source?: string;
  [key: string]: unknown;
}

export interface MarketProbabilityRow {
  market: string;
  selection: string;
  line?: number | string | null;
  model_prob?: number | null;
  empirical_prob?: number | null;
  market_prob?: number | null;
  raw_prob?: number | null;
  probability?: number | null;
  calibrated_prob?: number | null;
  fair_odds?: number | null;
  disputed?: boolean;
  sample_size?: number;
  method?: string;
  [key: string]: unknown;
}

export interface MatchAnalysis {
  match: Fixture;
  factors?: Record<string, AnalysisFactor>;
  probabilities?: MarketProbabilityRow[];
  importance?: Record<string, unknown>;
  note?: ResearchNoteSummary | null;
  message?: string;
  [key: string]: unknown;
}
