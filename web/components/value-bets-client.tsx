"use client";

import { useMemo, useState } from "react";

import { useApiData } from "@/hooks/use-api";
import { apiGet, apiPostProtected, errorMessage } from "@/lib/api";
import {
  formatKickoff,
  formatLine,
  formatOdds,
  formatPercent,
  formatSignedPercent,
  localDateISO,
  marketLabel,
  selectionLabel,
  toNumber,
} from "@/lib/format";
import type { Id, PaperBet, ValueBet } from "@/lib/types";
import {
  Card,
  EmptyState,
  ErrorState,
  LoadingState,
  PageHeader,
  Stat,
  inputClassName,
  primaryButtonClassName,
  secondaryButtonClassName,
} from "@/components/ui";

function leagueOf(bet: ValueBet): string {
  return bet.match?.league || "Unknown league";
}

function matchName(bet: ValueBet): string {
  if (!bet.match) return `Match ${bet.match_id}`;
  return `${bet.match.home_team} vs ${bet.match.away_team}`;
}

export function ValueBetsClient() {
  const [market, setMarket] = useState("");
  const [league, setLeague] = useState("");
  const [date, setDate] = useState("");
  const [placingId, setPlacingId] = useState<Id | null>(null);
  const [notice, setNotice] = useState<{ kind: "ok" | "error"; text: string } | null>(null);

  const { data, loading, error, retry } = useApiData<ValueBet[]>(
    () => apiGet<ValueBet[]>("/value-bets"),
    [],
  );

  const bets = useMemo(
    () => [...(data ?? [])].sort((a, b) => (toNumber(b.edge) ?? 0) - (toNumber(a.edge) ?? 0)),
    [data],
  );
  const markets = useMemo(
    () => Array.from(new Set(bets.map((bet) => bet.market))).sort(),
    [bets],
  );
  const leagues = useMemo(
    () => Array.from(new Set(bets.map(leagueOf))).sort(),
    [bets],
  );
  const visible = useMemo(
    () =>
      bets.filter((bet) => {
        if (market && bet.market !== market) return false;
        if (league && leagueOf(bet) !== league) return false;
        if (date && !String(bet.match?.kickoff ?? "").startsWith(date)) return false;
        return true;
      }),
    [bets, market, league, date],
  );

  async function placeBet(bet: ValueBet) {
    const key = bet.id ?? bet.match_id;
    setPlacingId(key);
    setNotice(null);
    try {
      await apiPostProtected<PaperBet>("/paper-bets", {
        match_id: bet.match_id,
        market: bet.market,
        selection: bet.selection,
        line: bet.line ?? 0,
        odds: bet.odds,
        value_bet_id: bet.id ?? undefined,
        stake_pct: bet.suggested_stake_pct ?? undefined,
      });
      setNotice({ kind: "ok", text: `Paper bet placed on ${selectionLabel(bet.selection, bet.line)}.` });
      retry();
    } catch (placeError) {
      setNotice({ kind: "error", text: errorMessage(placeError) });
    } finally {
      setPlacingId(null);
    }
  }

  return (
    <>
      <PageHeader
        title="Value bets"
        subtitle="Ranked by edge, highest first. Filters search the current snapshot, not all history."
      />

      {notice ? (
        <div
          className={`mb-4 rounded-xl border px-3 py-2 text-sm ${
            notice.kind === "ok"
              ? "border-emerald-300 bg-emerald-50 text-emerald-800 dark:border-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-200"
              : "border-rose-300 bg-rose-50 text-rose-800 dark:border-rose-800 dark:bg-rose-950/60 dark:text-rose-200"
          }`}
          role="status"
        >
          {notice.text}
        </div>
      ) : null}

      <Card className="mb-4">
        <div className="grid gap-3 sm:grid-cols-3">
          <label className="block text-xs font-semibold text-slate-600 dark:text-slate-300">
            Market
            <select
              value={market}
              onChange={(event) => setMarket(event.target.value)}
              className={`mt-1 ${inputClassName}`}
            >
              <option value="">All markets</option>
              {markets.map((item) => (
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
              {leagues.map((item) => (
                <option key={item} value={item}>
                  {item}
                </option>
              ))}
            </select>
          </label>
          <label className="block text-xs font-semibold text-slate-600 dark:text-slate-300">
            Date
            <input
              type="date"
              value={date}
              onChange={(event) => setDate(event.target.value)}
              className={`mt-1 ${inputClassName}`}
            />
          </label>
        </div>
        <div className="mt-3 flex flex-wrap gap-2">
          <button type="button" onClick={() => setDate(localDateISO())} className={secondaryButtonClassName}>
            Today
          </button>
          <button
            type="button"
            onClick={() => {
              setMarket("");
              setLeague("");
              setDate("");
            }}
            className={secondaryButtonClassName}
          >
            Clear filters
          </button>
        </div>
        <p className="mt-3 text-xs text-slate-500 dark:text-slate-400">
          The date picker filters the latest snapshot (upcoming fixtures). It does not fetch past
          matches or change market verdicts.
        </p>
      </Card>

      {loading ? <LoadingState label="Loading value bets…" /> : null}
      {!loading && error ? <ErrorState message={error} onRetry={retry} /> : null}
      {!loading && !error && visible.length === 0 ? (
        <EmptyState title={date ? `No bets for ${date}` : "No value bets in this snapshot"}>
          No value bet matched these filters. This is the honest result while no market is approved;
          changing the date does not fetch older matches or create new bets.
        </EmptyState>
      ) : null}

      {!loading && !error ? (
        <div className="space-y-3">
          {visible.map((bet, index) => (
            <Card key={String(bet.id ?? `${bet.match_id}-${bet.market}-${bet.selection}`)}>
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                  <p className="text-xs font-semibold uppercase tracking-wide text-indigo-700 dark:text-indigo-300">
                    #{index + 1} · {leagueOf(bet)}
                  </p>
                  <h2 className="mt-1 text-lg font-bold leading-tight">{matchName(bet)}</h2>
                  <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
                    {formatKickoff(bet.match?.kickoff)}
                  </p>
                </div>
                <span className="shrink-0 rounded-lg bg-emerald-50 px-2 py-1 text-sm font-bold tabular-nums text-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-300">
                  {formatSignedPercent(bet.edge)} edge
                </span>
              </div>

              <p className="mt-3 text-base font-bold">
                {marketLabel(bet.market)} · {selectionLabel(bet.selection, bet.line)}
              </p>

              <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-4">
                <Stat label="Odds" value={formatOdds(bet.odds)} hint="decimal" />
                <Stat label="Our estimate" value={formatPercent(bet.model_prob)} />
                <Stat label="Market estimate" value={formatPercent(bet.market_prob)} />
                <Stat label="EV" value={formatSignedPercent(bet.ev)} />
              </div>

              <div className="mt-3 flex flex-wrap items-center justify-between gap-2 text-sm">
                <span className="text-slate-600 dark:text-slate-300">
                  Bookmaker: <strong>{bet.bookmaker || "—"}</strong>
                </span>
                <span className="text-slate-600 dark:text-slate-300">
                  Suggested stake:{" "}
                  <strong className="tabular-nums">{formatPercent(bet.suggested_stake_pct, 2)}</strong>
                  {bet.line !== null && bet.line !== undefined ? (
                    <span className="ml-2 text-slate-500 dark:text-slate-400">Line {formatLine(bet.line)}</span>
                  ) : null}
                </span>
              </div>

              <button
                type="button"
                onClick={() => placeBet(bet)}
                disabled={placingId !== null}
                className={`mt-4 ${primaryButtonClassName}`}
              >
                {placingId === (bet.id ?? bet.match_id) ? "Placing…" : "Place paper bet"}
              </button>
            </Card>
          ))}
        </div>
      ) : null}
    </>
  );
}
