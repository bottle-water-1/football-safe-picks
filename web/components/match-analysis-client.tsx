"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";

import {
  Badge,
  Card,
  EmptyState,
  ErrorState,
  LoadingState,
  PageHeader,
  SectionTitle,
  secondaryButtonClassName,
} from "@/components/ui";
import { useApiData } from "@/hooks/use-api";
import { apiGet } from "@/lib/api";
import { formatKickoff, formatOdds, formatPercent } from "@/lib/format";
import { safeMarketLabel, safeSelectionLabel } from "@/lib/safe";
import type { AnalysisFactor, MatchAnalysis, SafePick } from "@/lib/types";

const TABS = [
  { key: "form", label: "Form", match: (key: string) => key.includes("form") },
  { key: "h2h", label: "Head-to-head", match: (key: string) => key.includes("head_to_head") || key.includes("h2h") },
  { key: "goals", label: "Goals profile", match: (key: string) => key.includes("profile") || key.includes("goal") },
  { key: "table", label: "Table and importance", match: (key: string) => key.includes("standing") || key.includes("importance") },
  { key: "referee", label: "Referee", match: (key: string) => key.includes("referee") },
  { key: "notes", label: "Research notes", match: () => false },
  { key: "markets", label: "All markets", match: () => false },
] as const;

type TabKey = (typeof TABS)[number]["key"];

function readableValue(value: unknown): string {
  if (value === null || value === undefined) return "Not available.";
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  return JSON.stringify(value, null, 2);
}

function FactorCard({ name, factor }: { name: string; factor: AnalysisFactor }) {
  const missing = Array.isArray(factor.missing) ? factor.missing : [];
  return (
    <Card>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-sm font-bold">{name.replace(/[_-]+/g, " ")}</h3>
        <Badge>n={factor.sample_size ?? 0}</Badge>
      </div>
      <pre className="mt-2 overflow-x-auto whitespace-pre-wrap rounded-xl bg-slate-50 p-3 text-xs leading-relaxed text-slate-700 dark:bg-slate-800/60 dark:text-slate-200">
        {readableValue(factor.value)}
      </pre>
      {factor.source ? (
        <p className="mt-2 text-xs text-slate-500 dark:text-slate-400">Source: {factor.source}</p>
      ) : null}
      {missing.length ? (
        <p className="mt-1 text-xs text-amber-700 dark:text-amber-300">
          Missing: {missing.join(", ")}
        </p>
      ) : null}
    </Card>
  );
}

export function MatchAnalysisClient() {
  const params = useParams<{ id: string }>();
  const id = String(params?.id ?? "");
  const [tab, setTab] = useState<TabKey>("form");
  const analysis = useApiData<MatchAnalysis>(
    () => apiGet<MatchAnalysis>(`/matches/${encodeURIComponent(id)}/analysis`),
    [id],
  );
  const factors = Object.entries(analysis.data?.factors ?? {});
  const active = TABS.find((item) => item.key === tab) ?? TABS[0];
  const visibleFactors = factors.filter(([key]) => active.match(key));
  const probabilities = analysis.data?.probabilities ?? [];

  return (
    <>
      <PageHeader
        title="Match analysis"
        subtitle="Every number comes from data strictly before kickoff. Thin samples lower confidence."
      />

      {analysis.loading ? <LoadingState label="Loading match analysis…" /> : null}
      {!analysis.loading && analysis.error ? (
        <ErrorState message={analysis.error} onRetry={analysis.retry} />
      ) : null}

      {!analysis.loading && !analysis.error && analysis.data ? (
        <>
          <Card>
            <p className="text-xs font-bold uppercase tracking-wide text-indigo-700 dark:text-indigo-300">
              {analysis.data.match.league || "League"}
            </p>
            <h2 className="mt-1 text-xl font-bold">
              {analysis.data.match.home_team} vs {analysis.data.match.away_team}
            </h2>
            <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
              {formatKickoff(analysis.data.match.kickoff)}
            </p>
            {analysis.data.message ? (
              <p className="mt-3 rounded-xl bg-amber-50 px-3 py-2 text-sm text-amber-900 dark:bg-amber-950/50 dark:text-amber-200">
                {analysis.data.message}
              </p>
            ) : null}
          </Card>

          <nav aria-label="Analysis sections" className="mt-4 flex gap-2 overflow-x-auto pb-1">
            {TABS.map((item) => (
              <button
                key={item.key}
                type="button"
                onClick={() => setTab(item.key)}
                aria-current={tab === item.key ? "page" : undefined}
                className={`min-h-11 shrink-0 rounded-xl px-3 py-2 text-sm font-semibold ${
                  tab === item.key
                    ? "bg-slate-900 text-white dark:bg-slate-100 dark:text-slate-900"
                    : "border border-slate-300 bg-white text-slate-600 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-300"
                }`}
              >
                {item.label}
              </button>
            ))}
          </nav>

          <SectionTitle>{active.label}</SectionTitle>

          {tab === "notes" ? (
            analysis.data.note ? (
              <Card>
                <p className="text-sm font-bold">{analysis.data.note.date}</p>
                <pre className="mt-2 overflow-x-auto whitespace-pre-wrap rounded-xl bg-slate-50 p-3 text-xs dark:bg-slate-800/60">
                  {JSON.stringify(analysis.data.note, null, 2)}
                </pre>
              </Card>
            ) : (
              <EmptyState title="No research note applied to this match.">
                Use the Research screen to copy the brief and paste Claude&apos;s JSON reply.
              </EmptyState>
            )
          ) : null}

          {tab === "markets" ? (
            probabilities.length ? (
              <Card>
                <div className="overflow-x-auto">
                  <table className="w-full min-w-[520px] text-left text-sm">
                    <thead className="text-xs uppercase tracking-wide text-slate-500 dark:text-slate-400">
                      <tr>
                        <th className="py-2">Selection</th>
                        <th className="py-2 text-right">Safety</th>
                        <th className="py-2 text-right">Fair</th>
                        <th className="py-2 text-right">n</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
                      {probabilities.map((row, index) => {
                        const selection: SafePick = {
                          match_id: id,
                          market: row.market,
                          selection: row.selection,
                          line: row.line,
                          calibrated_prob: Number(row.calibrated_prob ?? row.probability ?? 0),
                          fair_odds: Number(row.fair_odds ?? 0),
                          stage: "provisional",
                          sample_size: row.sample_size,
                        };
                        return (
                          <tr key={`${row.market}-${row.selection}-${index}`}>
                            <td className="py-2">
                              <span className="font-semibold">{safeMarketLabel(row.market)}</span>
                              <span className="block text-xs text-slate-500 dark:text-slate-400">
                                {safeSelectionLabel(selection)}
                              </span>
                            </td>
                            <td className="py-2 text-right tabular-nums">
                              {formatPercent(row.calibrated_prob ?? row.probability)}
                            </td>
                            <td className="py-2 text-right tabular-nums">{formatOdds(row.fair_odds)}</td>
                            <td className="py-2 text-right tabular-nums">{row.sample_size ?? 0}</td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
                <p className="mt-2 text-xs text-slate-500 dark:text-slate-400">
                  Model, empirical and market-anchored inputs are combined before calibration. Only
                  approved markets can become daily picks.
                </p>
              </Card>
            ) : (
              <EmptyState title="No calibrated markets for this match.">
                There is not enough reliable prior data to rank a selection here.
              </EmptyState>
            )
          ) : null}

          {tab !== "notes" && tab !== "markets" ? (
            visibleFactors.length ? (
              <div className="space-y-3">
                {visibleFactors.map(([key, factor]) => (
                  <FactorCard key={key} name={key} factor={factor} />
                ))}
              </div>
            ) : (
              <EmptyState title="No factors available in this section.">
                Referee data is context only and never changes goal-market probabilities.
              </EmptyState>
            )
          ) : null}
        </>
      ) : null}

      <div className="mt-6 flex flex-wrap gap-2">
        <Link href="/" className={secondaryButtonClassName}>Today&apos;s picks</Link>
        <Link href="/fixtures" className={secondaryButtonClassName}>All fixtures</Link>
      </div>
    </>
  );
}
