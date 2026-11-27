"use client";

import Link from "next/link";
import { useState } from "react";

import { useApiData } from "@/hooks/use-api";
import { apiGet } from "@/lib/api";
import { addDaysISO, formatKickoff, localDateISO } from "@/lib/format";
import type { Fixture } from "@/lib/types";
import {
  Badge,
  Card,
  EmptyState,
  ErrorState,
  LoadingState,
  PageHeader,
  inputClassName,
  secondaryButtonClassName,
} from "@/components/ui";

export function FixturesClient() {
  const [date, setDate] = useState("");
  const { data, loading, error, retry } = useApiData<Fixture[]>(
    () => apiGet<Fixture[]>("/fixtures", { date }),
    [date],
  );
  const fixtures = data ?? [];

  return (
    <>
      <PageHeader title="Fixtures" subtitle="Pick a date, then open a match for form, goals, markets and applied research." />

      <Card className="mb-4">
        <label className="block text-xs font-semibold text-slate-600 dark:text-slate-300">
          Kickoff date
          <input
            type="date"
            value={date}
            onChange={(event) => setDate(event.target.value)}
            className={`mt-1 ${inputClassName}`}
          />
        </label>
        <div className="mt-3 flex flex-wrap gap-2">
          <button
            type="button"
            onClick={() => setDate(localDateISO())}
            className={secondaryButtonClassName}
          >
            Today
          </button>
          <button
            type="button"
            onClick={() => setDate(addDaysISO(localDateISO(), 1))}
            className={secondaryButtonClassName}
          >
            Tomorrow
          </button>
          <button type="button" onClick={() => setDate("")} className={secondaryButtonClassName}>
            All dates
          </button>
        </div>
      </Card>

      {loading ? <LoadingState label="Loading fixtures…" /> : null}
      {!loading && error ? <ErrorState message={error} onRetry={retry} /> : null}
      {!loading && !error && fixtures.length === 0 ? (
        <EmptyState title="No fixtures for this date.">
          Try another date or choose All dates. Fixtures appear after the daily data update.
        </EmptyState>
      ) : null}

      {!loading && !error && fixtures.length > 0 ? (
        <>
          <p className="mb-2 text-xs text-slate-500 dark:text-slate-400">
            {fixtures.length} fixture{fixtures.length === 1 ? "" : "s"} shown
          </p>
          <div className="space-y-3">
            {fixtures.map((fixture) => (
              <Link
                key={String(fixture.id)}
                href={`/matches/${encodeURIComponent(String(fixture.id))}`}
                className="block rounded-2xl border border-slate-200 bg-white p-4 shadow-sm transition-colors hover:border-indigo-400 focus:outline-none focus:ring-2 focus:ring-indigo-300 dark:border-slate-800 dark:bg-slate-900 dark:hover:border-indigo-500 dark:focus:ring-indigo-800"
              >
                <div className="flex items-start justify-between gap-3">
                  <div className="min-w-0">
                    <p className="text-xs font-semibold uppercase tracking-wide text-indigo-700 dark:text-indigo-300">
                      {fixture.league || "League"}
                    </p>
                    <h2 className="mt-1 text-lg font-bold leading-tight">
                      {fixture.home_team} vs {fixture.away_team}
                    </h2>
                    <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
                      {formatKickoff(fixture.kickoff)}
                    </p>
                  </div>
                  <Badge>{fixture.status || "scheduled"}</Badge>
                </div>
                <div className="mt-3 flex items-center justify-between gap-2 text-xs text-slate-600 dark:text-slate-300">
                  <span>{fixture.predictions?.length ?? 0} price estimates</span>
                  <span className="font-semibold text-indigo-700 dark:text-indigo-300">Open match →</span>
                </div>
                {fixture.home_goals !== null && fixture.home_goals !== undefined ? (
                  <p className="mt-2 text-sm font-semibold tabular-nums">
                    Score {fixture.home_goals}–{fixture.away_goals ?? "?"}
                  </p>
                ) : null}
              </Link>
            ))}
          </div>
        </>
      ) : null}
    </>
  );
}
