"use client";

import { useMemo, useState } from "react";

import { useApiData } from "@/hooks/use-api";
import { apiGet, apiPostProtected, errorMessage } from "@/lib/api";
import {
  formatKickoff,
  formatLine,
  formatMoney,
  formatOdds,
  formatSignedPercent,
  marketLabel,
  selectionLabel,
  toNumber,
} from "@/lib/format";
import type { Id, PaperBet } from "@/lib/types";
import {
  Badge,
  Card,
  EmptyState,
  ErrorState,
  KeyValueRows,
  LoadingState,
  PageHeader,
  secondaryButtonClassName,
} from "@/components/ui";

function matchName(bet: PaperBet): string {
  if (!bet.match) return `Match ${bet.match_id}`;
  return `${bet.match.home_team} vs ${bet.match.away_team}`;
}

function isOpen(bet: PaperBet): boolean {
  return (bet.result || "pending").toLowerCase() === "pending";
}

export function PaperBetsClient() {
  const [tab, setTab] = useState<"open" | "settled">("open");
  const [settlingId, setSettlingId] = useState<Id | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const { data, loading, error, retry } = useApiData<PaperBet[]>(
    () => apiGet<PaperBet[]>("/paper-bets"),
    [],
  );
  const bets = data ?? [];
  const open = useMemo(() => bets.filter(isOpen), [bets]);
  const settled = useMemo(() => bets.filter((bet) => !isOpen(bet)), [bets]);
  const shown = tab === "open" ? open : settled;
  const totalProfit = settled.reduce((sum, bet) => sum + (toNumber(bet.profit) ?? 0), 0);

  async function settle(bet: PaperBet, result: "won" | "lost" | "void") {
    const stake = toNumber(bet.stake) ?? 0;
    const odds = toNumber(bet.odds) ?? 0;
    const profit = result === "won" ? stake * (odds - 1) : result === "lost" ? -stake : 0;
    setSettlingId(bet.id);
    setNotice(null);
    try {
      await apiPostProtected<PaperBet>(`/paper-bets/${encodeURIComponent(String(bet.id))}/settle`, {
        result,
        profit,
      });
      retry();
    } catch (settleError) {
      setNotice(errorMessage(settleError));
    } finally {
      setSettlingId(null);
    }
  }

  return (
    <>
      <PageHeader
        title="Paper bets"
        subtitle="Track placed estimates and settled results. No money changes hands."
      />

      {notice ? (
        <p className="mb-4 rounded-xl border border-rose-300 bg-rose-50 px-3 py-2 text-sm text-rose-800 dark:border-rose-800 dark:bg-rose-950/60 dark:text-rose-200">
          {notice}
        </p>
      ) : null}

      <div className="mb-4 grid grid-cols-2 gap-2">
        <button
          type="button"
          onClick={() => setTab("open")}
          className={`min-h-12 rounded-xl border px-3 py-2 text-sm font-bold ${
            tab === "open"
              ? "border-indigo-600 bg-indigo-600 text-white"
              : "border-slate-300 bg-white text-slate-700 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200"
          }`}
        >
          Open ({open.length})
        </button>
        <button
          type="button"
          onClick={() => setTab("settled")}
          className={`min-h-12 rounded-xl border px-3 py-2 text-sm font-bold ${
            tab === "settled"
              ? "border-indigo-600 bg-indigo-600 text-white"
              : "border-slate-300 bg-white text-slate-700 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200"
          }`}
        >
          Settled ({settled.length})
        </button>
      </div>

      {tab === "settled" ? (
        <p className="mb-3 text-sm text-slate-600 dark:text-slate-300">
          Total settled profit: <strong className="tabular-nums">{formatMoney(totalProfit)}</strong>
        </p>
      ) : null}

      {loading ? <LoadingState label="Loading paper bets…" /> : null}
      {!loading && error ? <ErrorState message={error} onRetry={retry} /> : null}
      {!loading && !error && shown.length === 0 ? (
        <EmptyState title={tab === "open" ? "No open paper bets." : "No settled paper bets."}>
          {tab === "open"
            ? "Use Place paper bet on a ranked estimate to start tracking it."
            : "Settled bets will appear here after results arrive or you settle one manually."}
        </EmptyState>
      ) : null}

      {!loading && !error ? (
        <div className="space-y-3">
          {shown.map((bet) => (
            <Card key={String(bet.id)}>
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                  <h2 className="text-lg font-bold leading-tight">{matchName(bet)}</h2>
                  <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
                    {formatKickoff(bet.match?.kickoff)}
                  </p>
                </div>
                <Badge>{bet.result || "pending"}</Badge>
              </div>
              <p className="mt-3 font-semibold">
                {marketLabel(bet.market)} · {selectionLabel(bet.selection, bet.line)}
              </p>
              <div className="mt-3">
                <KeyValueRows
                  rows={[
                    { label: "Odds", value: formatOdds(bet.odds) },
                    { label: "Stake", value: formatMoney(bet.stake) },
                    { label: "Profit", value: bet.profit === null || bet.profit === undefined ? "—" : formatMoney(bet.profit) },
                    { label: "Closing odds", value: formatOdds(bet.closing_odds) },
                    { label: "Line", value: formatLine(bet.line) || "—" },
                    { label: "Placed", value: bet.placed_at ? formatKickoff(bet.placed_at) : "—" },
                  ]}
                />
              </div>
              {isOpen(bet) ? (
                <div className="mt-4 grid grid-cols-3 gap-2">
                  {(["won", "lost", "void"] as const).map((result) => (
                    <button
                      key={result}
                      type="button"
                      disabled={settlingId !== null}
                      onClick={() => settle(bet, result)}
                      className={`${secondaryButtonClassName} capitalize`}
                    >
                      {settlingId === bet.id ? "…" : result}
                    </button>
                  ))}
                </div>
              ) : null}
              {bet.profit !== null && bet.profit !== undefined && bet.stake > 0 ? (
                <p className="mt-2 text-xs text-slate-500 dark:text-slate-400">
                  Return on stake {formatSignedPercent(bet.profit / bet.stake)}
                </p>
              ) : null}
            </Card>
          ))}
        </div>
      ) : null}
    </>
  );
}
