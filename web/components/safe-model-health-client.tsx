"use client";

import Link from "next/link";

import {
  Badge,
  Card,
  ErrorState,
  LoadingState,
  PageHeader,
  SectionTitle,
  Stat,
  secondaryButtonClassName,
} from "@/components/ui";
import { useApiData } from "@/hooks/use-api";
import { apiGet } from "@/lib/api";
import { formatPercent, formatSignedPercent } from "@/lib/format";
import { safeMarketLabel } from "@/lib/safe";
import type { CalibrationPointRow, SafeModelHealth } from "@/lib/types";

function CalibrationChart({ points }: { points: CalibrationPointRow[] }) {
  if (!points.length) {
    return (
      <p className="text-sm text-slate-500 dark:text-slate-400">
        No calibration points are available for this market.
      </p>
    );
  }
  const clamp = (value: number) => Math.min(1, Math.max(0, value));
  const coordinates = points.map((point) => {
    const x = clamp(Number(point.probability)) * 320;
    const y = (1 - clamp(Number(point.calibrated))) * 140;
    return { x, y, point };
  });
  const line = coordinates.map(({ x, y }) => `${x.toFixed(1)},${y.toFixed(1)}`).join(" ");
  return (
    <div>
      <svg
        viewBox="0 0 320 140"
        preserveAspectRatio="none"
        className="h-36 w-full rounded-xl bg-slate-50 dark:bg-slate-800/60"
        role="img"
        aria-label="Calibration: predicted probability against observed hit rate"
      >
        <line
          x1="0" y1="140" x2="320" y2="0"
          stroke="currentColor" strokeDasharray="4 4" strokeWidth="1"
          className="text-slate-400 dark:text-slate-500"
        />
        {coordinates.length > 1 ? (
          <polyline
            points={line}
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
            className="text-indigo-600 dark:text-indigo-400"
            vectorEffect="non-scaling-stroke"
          />
        ) : null}
        {coordinates.map(({ x, y, point }, index) => (
          <circle
            key={`${point.probability}-${index}`}
            cx={x}
            cy={y}
            r={Math.min(6, Math.max(2.5, Math.sqrt(Math.max(0, point.n)) / 3))}
            className="fill-indigo-600 dark:fill-indigo-400"
          />
        ))}
      </svg>
      <div className="mt-1 flex justify-between text-xs text-slate-500 dark:text-slate-400">
        <span>Predicted 0%</span>
        <span>Dashed line = perfect calibration</span>
        <span>100%</span>
      </div>
      <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
        Each point is one walk-forward probability band; bubble size follows its sample size.
      </p>
    </div>
  );
}

export function SafeModelHealthClient() {
  const health = useApiData<SafeModelHealth>(
    () => apiGet<SafeModelHealth>("/safe-picks/model-health"),
    [],
  );
  const daily = health.data?.daily_top ?? {};
  const priced = daily.overall?.n_priced_picks ?? 0;

  return (
    <>
      <PageHeader
        title="Model health"
        subtitle="Market approval, calibration and an honest replay. Nothing here is a promise about future results."
      />

      {health.loading ? <LoadingState label="Loading model health…" /> : null}
      {!health.loading && health.error ? (
        <ErrorState message={health.error} onRetry={health.retry} />
      ) : null}

      {!health.loading && !health.error && health.data ? (
        <>
          <SectionTitle>Safe-market approval</SectionTitle>
          <Card>
            <div className="overflow-x-auto">
              <table className="w-full min-w-[420px] text-left text-sm">
                <thead className="text-xs uppercase tracking-wide text-slate-500 dark:text-slate-400">
                  <tr>
                    <th className="py-2">Market</th>
                    <th className="py-2">Status</th>
                    <th className="py-2 text-right">Calibration n</th>
                    <th className="py-2">Reason</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
                  {health.data.markets.map((market) => (
                    <tr key={market.market}>
                      <td className="py-2 font-semibold">{safeMarketLabel(market.market)}</td>
                      <td className="py-2">
                        <Badge tone={market.approved_for_picks ? undefined : "border-slate-300 bg-slate-100 text-slate-700 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300"}>
                          {market.approved_for_picks ? "approved" : "not_approved"}
                        </Badge>
                      </td>
                      <td className="py-2 text-right tabular-nums">{market.n_samples ?? 0}</td>
                      <td className="py-2 text-xs text-slate-600 dark:text-slate-400">
                        {market.reason ?? "No verdict available."}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <p className="mt-2 text-xs text-slate-500 dark:text-slate-400">
              Approval uses held-out seasons only: at least 300 observations in the 0.80+ band and
              actual results within 3 percentage points of predicted. Unapproved markets are not
              ranked.
            </p>
            {health.data.markets.some((market) => market.plain_english) ? (
              <div className="mt-3 space-y-1 border-t border-slate-200 pt-3 dark:border-slate-800">
                {health.data.markets
                  .filter((market) => market.plain_english)
                  .map((market) => (
                    <p key={`${market.market}-plain`} className="text-xs text-slate-600 dark:text-slate-400">
                      <strong>{safeMarketLabel(market.market)}:</strong> {market.plain_english}
                    </p>
                  ))}
              </div>
            ) : null}
          </Card>

          <SectionTitle>Calibration by market</SectionTitle>
          <div className="space-y-3">
            {health.data.markets.map((market) => (
              <Card key={`${market.market}-chart`}>
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h2 className="text-base font-bold">{safeMarketLabel(market.market)}</h2>
                  <span className="text-xs text-slate-500 dark:text-slate-400">
                    {market.calibration_version || "no version"} · {market.calibration_method || "isotonic"}
                  </span>
                </div>
                <div className="mt-3">
                  <CalibrationChart points={market.points ?? []} />
                </div>
              </Card>
            ))}
          </div>

          <SectionTitle>Daily top-3 simulation</SectionTitle>
          <Card>
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
              <Stat label="Days replayed" value={daily.days_replayed ?? 0} />
              <Stat label="Days with picks" value={daily.days_with_picks ?? 0} />
              <Stat label="No-pick days" value={daily.no_pick_days ?? 0} />
              <Stat label="Overall hit rate" value={formatPercent(daily.overall?.hit_rate)} />
            </div>
            <div className="mt-3 grid grid-cols-1 gap-2 sm:grid-cols-3">
              <Stat
                label="Validation"
                value={formatPercent(daily.validation?.hit_rate)}
                hint={`${daily.validation?.picks ?? 0} simulated picks`}
              />
              <Stat
                label="Held out"
                value={formatPercent(daily.holdout?.hit_rate)}
                hint={`${daily.holdout?.picks ?? 0} simulated picks`}
              />
              <Stat
                label="Simulated ROI"
                value={formatSignedPercent(daily.overall?.roi)}
                hint={`only ${priced} priced pick(s)`}
              />
            </div>
            <p className="mt-3 text-sm text-slate-700 dark:text-slate-300">
              {daily.note ?? health.data.note ??
                "Hypothetical stats-only replay. No research, no placed bets, no guarantees."}
            </p>
            {priced < 10 ? (
              <p className="mt-2 rounded-xl bg-amber-50 px-3 py-2 text-xs text-amber-900 dark:bg-amber-950/50 dark:text-amber-200">
                The ROI figure comes from {priced} historically priced simulated pick(s). Do not treat
                it as a betting result or a return you can expect.
              </p>
            ) : null}
          </Card>

          {health.data.generated_at ? (
            <p className="mt-3 text-xs text-slate-500 dark:text-slate-400">
              Backtest generated {health.data.generated_at}
            </p>
          ) : null}
        </>
      ) : null}

      <div className="mt-6">
        <Link href="/" className={secondaryButtonClassName}>Back to today&apos;s picks</Link>
      </div>
    </>
  );
}
