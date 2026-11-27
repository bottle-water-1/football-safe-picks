import { toNumber } from "@/lib/format";
import type { OddsVerdict, SafePick } from "@/lib/types";

const MARKET_LABELS: Record<string, string> = {
  singles: "Match result",
  double_chance: "Double chance",
  dnb: "Draw no bet",
  totals: "Total goals",
  team_goals: "Team goals",
  corners: "Corners",
  btts: "Both teams to score",
};

export function safeMarketLabel(value: string): string {
  return MARKET_LABELS[value.toLowerCase()] ?? value.replace(/[_-]+/g, " ");
}

export function safeMatchName(pick: SafePick): string {
  const match = pick.match;
  const home = match?.home ?? match?.home_team ?? "";
  const away = match?.away ?? match?.away_team ?? "";
  if (home || away) return `${home || "?"} vs ${away || "?"}`;
  return `Match ${String(pick.match_id)}`;
}

export function safeSelectionLabel(pick: SafePick): string {
  const home = pick.match?.home ?? pick.match?.home_team ?? "Home";
  const away = pick.match?.away ?? pick.match?.away_team ?? "Away";
  const line = pick.line;
  const selection = String(pick.selection ?? "");
  const lineText = line === null || line === undefined || line === "" ? "" : String(line);

  if (selection === "1") return `${home} to win`;
  if (selection === "X") return "Draw";
  if (selection === "2") return `${away} to win`;
  if (selection === "1X") return `${home} to win or draw (1X)`;
  if (selection === "X2") return `${away} to win or draw (X2)`;
  if (selection === "12") return "Either team to win (no draw)";
  if (selection === "1_DNB") return `Draw no bet: ${home}`;
  if (selection === "2_DNB") return `Draw no bet: ${away}`;
  if (selection.startsWith("over_") || selection.startsWith("under_")) {
    return `${selection.startsWith("over_") ? "Over" : "Under"} ${lineText} goals`;
  }
  if (selection.startsWith("home_") || selection.startsWith("away_")) {
    const side = selection.startsWith("home_") ? home : away;
    const kind = selection.includes("_over_") ? "Over" : "Under";
    return `${side} ${kind} ${lineText} goals`;
  }
  if (selection === "btts_yes") return "Both teams to score";
  if (selection === "btts_no") return "Both teams not to score";
  return selection || "Selection";
}

export function isFinalPick(pick: SafePick): boolean {
  return String(pick.stage ?? "").toLowerCase() === "final";
}

export function localOddsVerdict(
  pick: SafePick,
  rawOdds: string,
  buffer: number | undefined,
): OddsVerdict | null {
  const odds = toNumber(rawOdds);
  const fair = toNumber(pick.fair_odds);
  if (odds === null || fair === null) return null;
  const multiplier = buffer !== undefined ? toNumber(buffer) : null;
  const required = fair * (multiplier ?? 1);
  if (!(odds > 1)) {
    return {
      user_odds: odds,
      fair_odds: fair,
      required_odds: required,
      worth_it: false,
      implied_probability: null,
      difference: null,
      message: "Enter a decimal price above 1.00.",
    };
  }
  const worthIt = odds >= required;
  return {
    user_odds: odds,
    fair_odds: fair,
    required_odds: required,
    worth_it: worthIt,
    implied_probability: 1 / odds,
    difference: (toNumber(pick.calibrated_prob) ?? 0) - 1 / odds,
    message: worthIt
      ? `Price worth taking: ${odds.toFixed(2)} is at least the required ${required.toFixed(2)}.`
      : "Price too low: this pick is not worth taking at these odds.",
  };
}
