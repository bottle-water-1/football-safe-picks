"use client";

import { useApiData } from "@/hooks/use-api";
import { apiGet } from "@/lib/api";
import {
  formatKickoff,
  formatNumber,
  formatPercent,
  titleCase,
  toNumber,
} from "@/lib/format";
import type { Health, MarketStatus } from "@/lib/types";
import {
  Badge,
  CalibrationTable,
  Card,
  ErrorState,
  LoadingState,
  PageHeader,
  Stat,
  type CalibrationRow,
} from "@/components/ui";

function asRecord(value: unknown): Record<string, unknown> | null {
  if (value && typeof value === "object" && !Array.isArray(value)) {
    return value as Record<string, unknown>;
  }
  if (typeof value === "string" && value.trim().startsWith("{")) {
    try {
      const parsed = JSON.parse(value) as unknown;
      return parsed && typeof parsed === "object" && !Array.isArray(parsed)
        ? (parsed as Record<string, unknown>)
        : null;
    } catch {
      return null;
    }
  }
  return null;
}

function findCalibration(value: unknown, depth = 0): CalibrationRow[] {
  if (depth > 3) return [];
  const record = asRecord(value);
  if (!record) return [];
  if (Array.isArray(record.calibration)) {
    const rows = record.calibration
      .map((item) => {
        const row = asRecord(item);
        if (!row) return null;
        const bucket = typeof row.bucket === "string" ? row.bucket : "—";
        const predicted = toNumber(row.predicted);
        const actual = toNumber(row.actual);
        const count = toNumber(row.count) ?? 0;
        if (predicted === null || actual === null) return null;
        return { bucket, predicted, actual, count };
      })
      .filter((row): row is CalibrationRow => row !== null);
    if (rows.length > 0) return rows;
  }
  for (const key of ["detail", "holdout", "holdout_metrics", "metrics"]) {
    const nested = findCalibration(record[key], depth + 1);
    if (nested.length > 0) return nested;
  }
  return [];
}

function detailNote(raw: MarketStatus["detail"]): string | null {
  if (typeof raw === "string" && !raw.trim().startsWith("{")) return raw.trim() || null;
  const record = asRecord(raw);
  if (!record) return null;
  for (const key of ["note", "detail", "message"]) {
    if (typeof record[key] === "string" && (record[key] as string).trim()) {
      return (record[key] as string).trim();
    }
  }
  return null;
}

function verdict(status: string): string {
  const key = status.toLowerCase();
  if (key === "approved") return "Approved for value bets.";
  if (key === "rejected") return "Rejected — not used for value bets.";
  return "Experimental — shown with caution.";
}

export function ModelHealthClient() {
  const { data, loading, error, retry } = useApiData<MarketStatus[]>(
    () => apiGet<MarketStatus[]>("/markets/status"),
    [],
  );
  const health = useApiData<Health>(() => apiGet<Health>("/health"), []);

  return (
    <>
      <PageHeader
        title="Model health"
        subtitle="Backtest verdicts and calibration by market."
      />

      {loading ? <LoadingState label="Loading market health…" /> : null}
      {!loading && error ? <ErrorState message={error} onRetry={retry} /> : null}

      {!loading && !error && data && data.length === 0 ? (
        <Card>
          <h2 className="font-bold">No market results yet.</h2>
          <p className="mt-1 text-sm text-slate-600 dark:text-slate-400">
            Backtest verdicts appear here after the daily model run.
          </p>
        </Card>
      ) : null}

      {!loading && !error && data && data.length > 0 ? (
        <div className="space-y-3">
          {data.map((status) => {
            const calibration = findCalibration(status.detail);
            const note = detailNote(status.detail);
            return (
              <Card key={status.market}>
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h2 className="text-lg font-bold">{titleCase(status.market)}</h2>
                  <Badge>{status.status}</Badge>
                </div>
                <p className="mt-1 text-xs text-slate-600 dark:text-slate-400">
                  {verdict(status.status)}
                </p>
                <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-4">
                  <Stat label="Brier" value={formatNumber(status.brier)} />
                  <Stat label="Log loss" value={formatNumber(status.log_loss)} />
                  <Stat label="ROI" value={formatPercent(status.roi)} />
                  <Stat label="Bets" value={String(status.n_bets ?? 0)} />
                </div>
                {note ? (
                  <p className="mt-3 rounded-lg bg-slate-50 p-2 text-xs text-slate-600 dark:bg-slate-800/60 dark:text-slate-300">
                    {note}
                  </p>
                ) : null}
                <details className="mt-3">
                  <summary className="min-h-11 cursor-pointer rounded-lg border border-slate-200 px-3 py-2 text-sm font-semibold text-slate-700 dark:border-slate-700 dark:text-slate-200">
                    Calibration buckets ({calibration.length})
                  </summary>
                  <div className="pt-3">
                    <CalibrationTable rows={calibration} />
                  </div>
                </details>
              </Card>
            );
          })}
        </div>
      ) : null}

      <Card className="mt-4">
        <h2 className="text-sm font-bold">Data snapshot</h2>
        {health.data ? (
          <p className="mt-1 text-xs text-slate-600 dark:text-slate-400">
            Source: {health.data.source} · generated {formatKickoff(health.data.generated_at)}
          </p>
        ) : health.error ? (
          <p className="mt-1 text-xs text-amber-700 dark:text-amber-300">
            Health check unavailable: {health.error}
          </p>
        ) : (
          <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">Loading health check…</p>
        )}
      </Card>
    </>
  );
}
