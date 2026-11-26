"use client";

import { useApiData } from "@/hooks/use-api";
import { apiGet } from "@/lib/api";
import { formatMoney, formatPercent, formatSignedPercent } from "@/lib/format";
import type { Performance } from "@/lib/types";
import {
  BreakdownTable,
  Card,
  ErrorState,
  LoadingState,
  PageHeader,
  Sparkline,
  Stat,
} from "@/components/ui";

export function PerformanceClient() {
  const { data, loading, error, retry } = useApiData<Performance>(
    () => apiGet<Performance>("/performance"),
    [],
  );

  return (
    <>
      <PageHeader
        title="Performance"
        subtitle="Paper-bankroll results from settled bets only."
      />

      {loading ? <LoadingState label="Loading performance…" /> : null}
      {!loading && error ? <ErrorState message={error} onRetry={retry} /> : null}

      {!loading && !error && data ? (
        <>
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
            <Stat label="Current bankroll" value={formatMoney(data.current_bankroll)} />
            <Stat label="Starting bankroll" value={formatMoney(data.bankroll)} />
            <Stat label="Total staked" value={formatMoney(data.total_staked)} />
            <Stat label="Profit" value={formatMoney(data.profit)} />
            <Stat label="ROI" value={formatPercent(data.roi)} />
            <Stat label="Hit rate" value={formatPercent(data.hit_rate)} />
            <Stat label="Settled bets" value={String(data.n_bets ?? 0)} />
            <Stat label="Closing line value" value={formatSignedPercent(data.clv)} />
          </div>

          <Card className="mt-4">
            <h2 className="mb-3 font-bold">Bankroll curve</h2>
            <Sparkline values={Array.isArray(data.bankroll_curve) ? data.bankroll_curve : []} />
          </Card>

          <h2 className="mb-2 mt-6 text-sm font-bold uppercase tracking-wide text-slate-500 dark:text-slate-400">
            By market
          </h2>
          <Card>
            <BreakdownTable rows={data.by_market ?? {}} />
          </Card>

          <h2 className="mb-2 mt-6 text-sm font-bold uppercase tracking-wide text-slate-500 dark:text-slate-400">
            By league
          </h2>
          <Card>
            <BreakdownTable rows={data.by_league ?? {}} />
          </Card>
        </>
      ) : null}
    </>
  );
}
