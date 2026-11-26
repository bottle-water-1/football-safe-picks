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
