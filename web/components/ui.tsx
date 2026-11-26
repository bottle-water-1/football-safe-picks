import type { ReactNode } from "react";

import { formatMoney, formatPercent, statusTone, titleCase } from "@/lib/format";
import type { BreakdownRow } from "@/lib/types";

export const inputClassName =
  "min-h-11 w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 placeholder:text-slate-400 focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-200 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-100 dark:focus:ring-indigo-900";

export const primaryButtonClassName =
  "min-h-12 w-full rounded-xl bg-indigo-600 px-4 py-2.5 text-sm font-bold text-white transition-colors hover:bg-indigo-700 disabled:cursor-not-allowed disabled:opacity-60 dark:bg-indigo-500 dark:hover:bg-indigo-400";

export const secondaryButtonClassName =
  "min-h-11 rounded-xl border border-slate-300 bg-white px-4 py-2 text-sm font-semibold text-slate-700 transition-colors hover:bg-slate-100 disabled:cursor-not-allowed disabled:opacity-60 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200 dark:hover:bg-slate-800";

export function Card({
  children,
  className = "",
}: {
  children: ReactNode;
  className?: string;
}) {
  return (
    <section
      className={`rounded-2xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900 ${className}`}
    >
      {children}
    </section>
  );
}

export function PageHeader({
  title,
  subtitle,
  action,
}: {
  title: string;
  subtitle?: string;
  action?: ReactNode;
}) {
  return (
    <div className="mb-4 flex flex-wrap items-end justify-between gap-3">
      <div>
        <h1 className="text-2xl font-bold tracking-tight">{title}</h1>
        {subtitle ? <p className="mt-1 text-sm text-slate-600 dark:text-slate-400">{subtitle}</p> : null}
      </div>
      {action}
    </div>
  );
}

export function Badge({
  children,
  tone,
}: {
  children: ReactNode;
  tone?: string;
}) {
  const classes = tone ?? statusTone(String(children));
  return (
    <span
      className={`inline-flex items-center rounded-full border px-2.5 py-0.5 text-xs font-semibold ${classes}`}
    >
      {children}
    </span>
  );
}

export function Stat({
  label,
  value,
  hint,
}: {
  label: string;
  value: ReactNode;
  hint?: string;
}) {
  return (
    <div className="rounded-xl bg-slate-50 p-3 dark:bg-slate-800/60">
      <p className="text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400">
        {label}
      </p>
      <p className="mt-1 text-lg font-bold tabular-nums">{value}</p>
      {hint ? <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">{hint}</p> : null}
    </div>
  );
}

export function KeyValueRows({ rows }: { rows: Array<{ label: string; value: ReactNode }> }) {
  return (
    <dl className="grid grid-cols-2 gap-x-3 gap-y-2 text-sm sm:grid-cols-3">
      {rows.map((row) => (
        <div key={row.label} className="min-w-0">
          <dt className="text-xs text-slate-500 dark:text-slate-400">{row.label}</dt>
          <dd className="mt-0.5 font-semibold tabular-nums">{row.value}</dd>
        </div>
      ))}
    </dl>
  );
}

export function LoadingState({ label = "Loading…" }: { label?: string }) {
  return (
    <div className="space-y-3" role="status" aria-live="polite">
      <p className="text-sm text-slate-600 dark:text-slate-400">{label}</p>
      {[0, 1, 2].map((item) => (
        <div
          key={item}
          className="h-24 animate-pulse rounded-2xl border border-slate-200 bg-slate-100 dark:border-slate-800 dark:bg-slate-900"
        />
      ))}
    </div>
  );
}

export function ErrorState({
  message,
  onRetry,
}: {
  message: string;
  onRetry?: () => void;
}) {
  return (
    <Card className="border-rose-200 bg-rose-50 dark:border-rose-900 dark:bg-rose-950/40">
      <h2 className="font-bold text-rose-900 dark:text-rose-200">Could not load data</h2>
      <p className="mt-1 text-sm text-rose-800 dark:text-rose-200">{message}</p>
      <p className="mt-2 text-xs text-rose-700 dark:text-rose-300">
        No estimates are shown when the API is unavailable.
      </p>
      {onRetry ? (
        <button
          type="button"
          onClick={onRetry}
          className="mt-3 min-h-11 w-full rounded-xl bg-rose-900 px-4 py-2 text-sm font-semibold text-white dark:bg-rose-200 dark:text-rose-950"
        >
          Try again
        </button>
      ) : null}
    </Card>
  );
}

export function EmptyState({
  title,
  children,
}: {
  title: string;
  children?: ReactNode;
}) {
  return (
    <Card className="border-dashed text-center">
      <h2 className="text-lg font-bold">{title}</h2>
      {children ? <p className="mt-2 text-sm text-slate-600 dark:text-slate-400">{children}</p> : null}
    </Card>
  );
}

export function SectionTitle({ children }: { children: ReactNode }) {
  return (
    <h2 className="mb-2 mt-6 text-sm font-bold uppercase tracking-wide text-slate-500 dark:text-slate-400">
      {children}
    </h2>
  );
}

export function Sparkline({ values }: { values: number[] }) {
  const points = values.filter((value) => Number.isFinite(value));
  if (points.length === 0) {
    return <p className="text-sm text-slate-500 dark:text-slate-400">No bankroll history yet.</p>;
  }
  if (points.length === 1) {
    return (
      <p className="text-sm text-slate-600 dark:text-slate-400">
        Bankroll history: {formatMoney(points[0])}
      </p>
    );
  }

  const min = Math.min(...points);
  const max = Math.max(...points);
  const range = max - min || 1;
  const coordinates = points
    .map((value, index) => {
      const x = (index / (points.length - 1)) * 320;
      const y = 130 - ((value - min) / range) * 110;
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(" ");

  return (
    <div>
      <svg
        viewBox="0 0 320 140"
        preserveAspectRatio="none"
        className="h-40 w-full rounded-xl bg-slate-50 dark:bg-slate-800/60"
        role="img"
        aria-label={`Bankroll curve from ${formatMoney(points[0])} to ${formatMoney(points[points.length - 1])}`}
      >
        <polyline
          points={coordinates}
          fill="none"
          stroke="currentColor"
          strokeWidth="3"
          strokeLinejoin="round"
          strokeLinecap="round"
          className="text-indigo-600 dark:text-indigo-400"
          vectorEffect="non-scaling-stroke"
        />
      </svg>
      <div className="mt-1 flex justify-between text-xs text-slate-500 dark:text-slate-400">
        <span>Low {formatMoney(min, 0)}</span>
        <span>High {formatMoney(max, 0)}</span>
      </div>
    </div>
  );
}

export function BreakdownTable({ rows }: { rows: Record<string, BreakdownRow> }) {
  const entries = Object.entries(rows).sort(
    ([, a], [, b]) => (Number(b.profit) || 0) - (Number(a.profit) || 0),
  );
  if (entries.length === 0) {
    return <p className="text-sm text-slate-500 dark:text-slate-400">No settled bets to break down yet.</p>;
  }
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[420px] text-left text-sm">
        <thead className="text-xs uppercase tracking-wide text-slate-500 dark:text-slate-400">
          <tr>
            <th className="py-2">Name</th>
            <th className="py-2 text-right">Bets</th>
            <th className="py-2 text-right">Wins</th>
            <th className="py-2 text-right">ROI</th>
            <th className="py-2 text-right">Profit</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
          {entries.map(([name, row]) => (
            <tr key={name}>
              <td className="py-2 font-medium">{titleCase(name)}</td>
              <td className="py-2 text-right tabular-nums">{row.bets ?? 0}</td>
              <td className="py-2 text-right tabular-nums">{row.wins ?? 0}</td>
              <td className="py-2 text-right tabular-nums">{formatPercent(row.roi)}</td>
              <td className="py-2 text-right tabular-nums">{formatMoney(row.profit)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export interface CalibrationRow {
  bucket: string;
  predicted: number;
  actual: number;
  count: number;
}

export function CalibrationTable({ rows }: { rows: CalibrationRow[] }) {
  if (rows.length === 0) {
    return (
      <p className="text-sm text-slate-500 dark:text-slate-400">
        Calibration buckets are not available in the API detail.
      </p>
    );
  }
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[360px] text-left text-sm">
        <thead className="text-xs uppercase tracking-wide text-slate-500 dark:text-slate-400">
          <tr>
            <th className="py-2">Predicted band</th>
            <th className="py-2 text-right">Avg predicted</th>
            <th className="py-2 text-right">Actual hit rate</th>
            <th className="py-2 text-right">Count</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
          {rows.map((row) => (
            <tr key={row.bucket}>
              <td className="py-2 font-medium">{row.bucket}</td>
              <td className="py-2 text-right tabular-nums">{formatPercent(row.predicted)}</td>
              <td className={`py-2 text-right tabular-nums ${row.count ? "font-semibold" : "text-slate-400"}`}>
                {row.count ? formatPercent(row.actual) : "—"}
              </td>
              <td className="py-2 text-right tabular-nums">{row.count}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
