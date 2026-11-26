"use client";

import { useMemo, useState } from "react";

import { useApiData } from "@/hooks/use-api";
import { apiGet } from "@/lib/api";
import {
  formatKickoff,
  formatLine,
  formatOdds,
  formatPercent,
  formatSignedPercent,
  marketLabel,
  selectionLabel,
  statusTone,
  toNumber,
} from "@/lib/format";
import type { HistoryPick } from "@/lib/types";
import {
  Badge,
  Card,
  EmptyState,
  ErrorState,
  KeyValueRows,
  LoadingState,
  PageHeader,
  Stat,
  inputClassName,
  secondaryButtonClassName,
} from "@/components/ui";

function matchName(pick: HistoryPick): string {
  if (!pick.home_team && !pick.away_team) return `Match ${pick.match_id}`;
  return `${pick.home_team || "?"} vs ${pick.away_team || "?"}`;
}

function options(picks: HistoryPick[], key: "market" | "league" | "split"): string[] {
  return Array.from(
    new Set(picks.map((pick) => String(pick[key] ?? "")).filter(Boolean)),
  ).sort();
}

export function HistoryClient() {
  const [market, setMarket] = useState("");
  const [league, setLeague] = useState("");
  const [outcome, setOutcome] = useState("");
  const [split, setSplit] = useState("");

  const { data, loading, error, retry } = useApiData<HistoryPick[]>(
    () => apiGet<HistoryPick[]>("/history", { limit: 2000 }),
    [],
  );

  const picks = data ?? [];
  const visible = useMemo(
    () =>
      [...picks]
        .sort((a, b) => String(b.kickoff ?? "").localeCompare(String(a.kickoff ?? "")))
        .filter((pick) => {
          if (market && pick.market !== market) return false;
          if (league && pick.league !== league) return false;
          if (outcome && (pick.won ? "won" : "lost") !== outcome) return false;
          if (split && pick.split !== split) return false;
          return true;
        }),
    [picks, market, league, outcome, split],
  );

  const wins = visible.filter((pick) => pick.won).length;
  const hitRate = visible.length ? wins / visible.length : null;
  const avgEdge = visible.length
    ? visible.reduce((sum, pick) => sum + (toNumber(pick.edge) ?? 0), 0) / visible.length
    : null;

  return (
    <>
      <PageHeader
        title="History"
        subtitle="Walk-forward replay of model picks, prices and outcomes. Simulated only."
      />

      <Card className="mb-4 border-amber-300 bg-amber-50 dark:border-amber-800 dark:bg-amber-950/40">
        <p className="text-sm font-semibold text-amber-900 dark:text-amber-100">
          Hypothetical replay, not placed bets.
        </p>
        <p className="mt-1 text-xs text-amber-800 dark:text-amber-200">
          Every pick was made using only matches that kicked off before it. These are estimates,
          not guarantees, and no money was staked.
        </p>
      </Card>

      <Card className="mb-4">
        <div className="grid gap-3 sm:grid-cols-2">
          <label className="block text-xs font-semibold text-slate-600 dark:text-slate-300">
            Market
            <select
              value={market}
              onChange={(event) => setMarket(event.target.value)}
              className={`mt-1 ${inputClassName}`}
            >
              <option value="">All markets</option>
              {options(picks, "market").map((item) => (
                <option key={item} value={item}>
                  {marketLabel(item)}
                </option>
              ))}
            </select>
          </label>
          <label className="block text-xs font-semibold text-slate-600 dark:text-slate-300">
            League
            <select
              value={league}
              onChange={(event) => setLeague(event.target.value)}
              className={`mt-1 ${inputClassName}`}
            >
              <option value="">All leagues</option>
              {options(picks, "league").map((item) => (
                <option key={item} value={item}>
                  {item}
                </option>
              ))}
            </select>
          </label>
          <label className="block text-xs font-semibold text-slate-600 dark:text-slate-300">
            Outcome
            <select
              value={outcome}
              onChange={(event) => setOutcome(event.target.value)}
              className={`mt-1 ${inputClassName}`}
            >
              <option value="">All outcomes</option>
              <option value="won">Won</option>
              <option value="lost">Lost</option>
            </select>
          </label>
          <label className="block text-xs font-semibold text-slate-600 dark:text-slate-300">
            Split
            <select
              value={split}
              onChange={(event) => setSplit(event.target.value)}
              className={`mt-1 ${inputClassName}`}
            >
              <option value="">All splits</option>
              {options(picks, "split").map((item) => (
                <option key={item} value={item}>
                  {item === "holdout" ? "Held-out season" : "Validation"}
                </option>
              ))}
            </select>
          </label>
        </div>
        <div className="mt-3">
          <button
            type="button"
            onClick={() => {
              setMarket("");
              setLeague("");
              setOutcome("");
              setSplit("");
            }}
            className={secondaryButtonClassName}
          >
            Clear filters
          </button>
        </div>
      </Card>

      {!loading && !error && visible.length > 0 ? (
        <div className="mb-4 grid grid-cols-3 gap-2">
          <Stat label="Picks" value={visible.length} />
          <Stat label="Hit rate" value={formatPercent(hitRate)} hint={`${wins} won`} />
          <Stat label="Avg edge" value={formatSignedPercent(avgEdge)} />
        </div>
      ) : null}

      {loading ? <LoadingState label="Loading history…" /> : null}
      {!loading && error ? <ErrorState message={error} onRetry={retry} /> : null}
      {!loading && !error && visible.length === 0 ? (
        <EmptyState title="No historical picks yet">
          Run <code className="rounded bg-slate-100 px-1 dark:bg-slate-800">python -m engine.backtest</code>
          {" "}to generate the honest walk-forward replay, then reload this page. This is not a live bet list.
        </EmptyState>
      ) : null}

      {!loading && !error ? (
        <div className="space-y-3">
          {visible.map((pick) => (
            <Card key={String(pick.id ?? `${pick.match_id}-${pick.market}-${pick.selection}`)}>
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                  <p className="text-xs font-semibold uppercase tracking-wide text-indigo-700 dark:text-indigo-300">
                    {pick.league || "Unknown league"} · {pick.split || "validation"}
                  </p>
                  <h2 className="mt-1 text-lg font-bold leading-tight">{matchName(pick)}</h2>
                  <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
                    {formatKickoff(pick.kickoff)} · {pick.season || "—"}
                  </p>
                </div>
                <div className="flex shrink-0 flex-col items-end gap-1">
                  <Badge tone={statusTone(pick.won ? "won" : "lost")}>{pick.won ? "Won" : "Lost"}</Badge>
                  <Badge tone={statusTone("experimental")}>Simulated</Badge>
                </div>
              </div>

              <p className="mt-3 text-base font-bold">
                {marketLabel(pick.market)} · {selectionLabel(pick.selection, pick.line)}
              </p>
              {pick.score ? (
                <p className="mt-0.5 text-sm font-semibold text-slate-600 dark:text-slate-300">
                  Final score: {pick.score}
                </p>
              ) : null}

              <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-4">
                <Stat label="Odds" value={formatOdds(pick.odds)} hint="decimal" />
                <Stat label="Our estimate" value={formatPercent(pick.model_prob)} />
                <Stat label="Market estimate" value={formatPercent(pick.market_prob)} />
                <Stat label="Edge" value={formatSignedPercent(pick.edge)} />
              </div>

              <div className="mt-3">
                <KeyValueRows
                  rows={[
                    { label: "Bookmaker", value: pick.bookmaker || "—" },
                    { label: "Line", value: formatLine(pick.line) || "—" },
                    { label: "EV", value: formatSignedPercent(pick.ev) },
                    { label: "Stake", value: formatPercent(pick.stake_pct) },
                    { label: "Closing odds", value: formatOdds(pick.closing_odds) },
                    { label: "Selection", value: selectionLabel(pick.selection, pick.line) },
                  ]}
                />
              </div>
            </Card>
          ))}
        </div>
      ) : null}
    </>
  );
}
