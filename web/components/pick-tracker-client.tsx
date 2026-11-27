"use client";

import Link from "next/link";
import { useState } from "react";

import {
  Badge,
  Card,
  EmptyState,
  ErrorState,
  LoadingState,
  PageHeader,
  Stat,
  secondaryButtonClassName,
} from "@/components/ui";
import { useApiData } from "@/hooks/use-api";
import { apiGet, apiPostProtected, errorMessage } from "@/lib/api";
import { formatKickoff, formatOdds, formatPercent } from "@/lib/format";
import { safeMarketLabel, safeMatchName, safeSelectionLabel } from "@/lib/safe";
import type { SafePickHistory } from "@/lib/types";

const SETTLE_RESULTS = ["won", "lost", "void"] as const;

export function PickTrackerClient() {
  const [busyId, setBusyId] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const history = useApiData<SafePickHistory>(() => apiGet<SafePickHistory>("/safe-picks/history"), []);
  const picks = history.data?.picks ?? [];
  const performance = history.data?.performance;

  async function settle(pickId: string | number, result: (typeof SETTLE_RESULTS)[number]) {
    const key = String(pickId);
    if (busyId) return;
    setBusyId(key);
    setNotice(null);
    try {
      await apiPostProtected(`/safe-picks/${encodeURIComponent(key)}/settle`, { result });
      history.retry();
    } catch (error) {
      setNotice(errorMessage(error));
    } finally {
      setBusyId(null);
    }
  }

  return (
    <>
      <PageHeader
        title="Pick tracker"
        subtitle="Every stored pick, its played status and the running hit rate from settled picks only."
      />

      {history.loading ? <LoadingState label="Loading pick history…" /> : null}
      {!history.loading && history.error ? (
        <ErrorState message={history.error} onRetry={history.retry} />
      ) : null}

      {!history.loading && !history.error && history.data ? (
        <>
          <div className="mb-4 grid grid-cols-2 gap-2 sm:grid-cols-4">
            <Stat label="Stored picks" value={performance?.tracked_picks ?? 0} />
            <Stat label="Settled" value={performance?.settled_picks ?? 0} />
            <Stat label="Wins" value={performance?.wins ?? 0} />
            <Stat label="Running hit rate" value={formatPercent(performance?.hit_rate)} />
          </div>
          <p className="mb-4 text-xs text-slate-500 dark:text-slate-400">
            {performance?.note ?? "Only picks marked played and settled are counted."}
          </p>
          {notice ? <p className="mb-3 text-sm text-rose-700 dark:text-rose-300">{notice}</p> : null}

          {picks.length === 0 ? (
            <EmptyState title="No picks stored yet.">
              Today&apos;s picks appear here after the first snapshot is generated.
            </EmptyState>
          ) : (
            <div className="space-y-3">
              {picks.map((pick) => {
                const result = String(pick.result ?? "pending");
                const played = Boolean(pick.played);
                return (
                  <Card key={String(pick.id ?? `${pick.match_id}-${pick.market}`)}>
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div className="min-w-0">
                        <p className="text-xs font-bold uppercase tracking-wide text-indigo-700 dark:text-indigo-300">
                          {pick.pick_date ?? ""} · {safeMarketLabel(pick.market)}
                        </p>
                        <h2 className="mt-1 text-base font-bold">{safeMatchName(pick)}</h2>
                        <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
                          {safeSelectionLabel(pick)} · {formatKickoff(pick.match?.kickoff)}
                        </p>
                      </div>
                      <div className="flex flex-wrap gap-1">
                        <Badge tone={played
                          ? "border-emerald-300 bg-emerald-50 text-emerald-800 dark:border-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-300"
                          : undefined}>
                          {played ? "Played" : "Not played"}
                        </Badge>
                        <Badge>{result}</Badge>
                      </div>
                    </div>
                    <div className="mt-3 grid grid-cols-3 gap-2 text-sm">
                      <div>
                        <p className="text-xs text-slate-500 dark:text-slate-400">Safety</p>
                        <p className="font-semibold tabular-nums">{formatPercent(pick.calibrated_prob)}</p>
                      </div>
                      <div>
                        <p className="text-xs text-slate-500 dark:text-slate-400">Fair odds</p>
                        <p className="font-semibold tabular-nums">{formatOdds(pick.fair_odds)}</p>
                      </div>
                      <div>
                        <p className="text-xs text-slate-500 dark:text-slate-400">Your price</p>
                        <p className="font-semibold tabular-nums">{formatOdds(pick.user_odds)}</p>
                      </div>
                    </div>
                    {pick.score ? (
                      <p className="mt-2 text-sm font-semibold">Score {pick.score}</p>
                    ) : null}
                    <div className="mt-3 flex flex-wrap gap-2">
                      {SETTLE_RESULTS.map((value) => (
                        <button
                          key={value}
                          type="button"
                          disabled={busyId !== null}
                          onClick={() => settle(pick.id ?? pick.match_id, value)}
                          className={secondaryButtonClassName}
                        >
                          Mark {value}
                        </button>
                      ))}
                    </div>
                  </Card>
                );
              })}
            </div>
          )}
        </>
      ) : null}

      <div className="mt-6">
        <Link href="/" className={secondaryButtonClassName}>Back to today&apos;s picks</Link>
      </div>
    </>
  );
}
