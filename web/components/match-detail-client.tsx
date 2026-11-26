"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useMemo } from "react";

import { useApiData } from "@/hooks/use-api";
import { apiGet } from "@/lib/api";
import {
  formatKickoff,
  formatLine,
  formatNumber,
  formatOdds,
  formatPercent,
  formatSignedPercent,
  linesMatch,
  marketLabel,
  selectionLabel,
  statusTone,
  toNumber,
  titleCase,
} from "@/lib/format";
import type { Fixture, MarketStatus } from "@/lib/types";
import {
  Badge,
  Card,
  EmptyState,
  ErrorState,
  KeyValueRows,
  LoadingState,
  PageHeader,
} from "@/components/ui";

interface MarketRow {
  key: string;
  market: string;
  selection: string;
  line?: number | string | null;
  modelProb: number | null;
  marketProb: number | null;
  odds: number | null;
  bookmaker: string;
  edge: number | null;
  ev: number | null;
  status: string;
}

function readPath(record: Record<string, unknown>, path: string): unknown {
  return path.split(".").reduce<unknown>((value, key) => {
    if (!value || typeof value !== "object") return undefined;
    return (value as Record<string, unknown>)[key];
  }, record);
}

function firstNumber(record: Record<string, unknown>, paths: string[]): number | null {
  for (const path of paths) {
    const value = toNumber(readPath(record, path));
    if (value !== null) return value;
  }
  return null;
}

export function MatchDetailClient() {
  const params = useParams<{ id: string }>();
  const id = String(params.id ?? "");

  const fixtureState = useApiData<Fixture>(
    () => apiGet<Fixture>(`/fixtures/${encodeURIComponent(id)}`),
    [id],
  );
  const statusState = useApiData<MarketStatus[]>(() => apiGet<MarketStatus[]>("/markets/status"), []);

  const fixture = fixtureState.data;
  const statuses = statusState.data ?? [];

  const rows = useMemo<MarketRow[]>(() => {
    if (!fixture) return [];
    const statusByMarket = new Map(
      statuses.map((status) => [status.market.toLowerCase(), status.status]),
    );

    const fromEdges = (fixture.edges ?? []).map((edge, index) => ({
      key: `edge-${index}-${edge.market}-${edge.selection}`,
      market: edge.market,
      selection: edge.selection,
      line: edge.line,
      modelProb: toNumber(edge.model_prob),
      marketProb: toNumber(edge.market_prob),
      odds: toNumber(edge.odds),
      bookmaker: edge.bookmaker || "—",
      edge: toNumber(edge.edge),
      ev: toNumber(edge.ev),
      status: edge.model_status || statusByMarket.get(edge.market.toLowerCase()) || "unknown",
    }));

    if (fromEdges.length > 0) return fromEdges;

    return (fixture.predictions ?? []).map((prediction, index) => {
      const best = (fixture.odds ?? [])
        .filter(
          (quote) =>
            quote.market === prediction.market &&
            quote.selection === prediction.selection &&
            linesMatch(quote.line, prediction.line) &&
            !quote.is_closing,
        )
        .sort((a, b) => (toNumber(b.odds) ?? 0) - (toNumber(a.odds) ?? 0))[0];
      const odds = toNumber(best?.odds);
      const modelProb = toNumber(prediction.model_prob);
      const marketProb = odds && odds > 0 ? 1 / odds : null;
      return {
        key: `prediction-${index}-${prediction.market}-${prediction.selection}`,
        market: prediction.market,
        selection: prediction.selection,
        line: prediction.line,
        modelProb,
        marketProb,
        odds,
        bookmaker: best?.bookmaker || "—",
        edge: modelProb !== null && marketProb !== null ? modelProb - marketProb : null,
        ev: modelProb !== null && odds !== null ? modelProb * odds - 1 : null,
        status: statusByMarket.get(prediction.market.toLowerCase()) || "unknown",
      };
    });
  }, [fixture, statuses]);

  const expected = fixture
    ? {
        homeXg: firstNumber(fixture, [
          "home_xg",
          "xg_home",
          "expected_goals_home",
          "home_expected_goals",
          "expected_goals.home",
        ]),
        awayXg: firstNumber(fixture, [
          "away_xg",
          "xg_away",
          "expected_goals_away",
          "away_expected_goals",
          "expected_goals.away",
        ]),
        homeCorners: firstNumber(fixture, [
          "expected_corners_home",
          "home_expected_corners",
          "expected_corners.home",
        ]),
        awayCorners: firstNumber(fixture, [
          "expected_corners_away",
          "away_expected_corners",
          "expected_corners.away",
        ]),
      }
    : null;

  const hasExpected = Boolean(
    expected &&
      (expected.homeXg !== null ||
        expected.awayXg !== null ||
        expected.homeCorners !== null ||
        expected.awayCorners !== null),
  );

  return (
    <>
      <PageHeader
        title={fixture ? `${fixture.home_team} vs ${fixture.away_team}` : "Match detail"}
        subtitle={fixture ? `${fixture.league || "League"} · ${formatKickoff(fixture.kickoff)}` : undefined}
        action={
          <Link href="/fixtures" className="text-sm font-semibold text-indigo-700 dark:text-indigo-300">
            ← Fixtures
          </Link>
        }
      />

      {fixtureState.loading ? <LoadingState label="Loading match…" /> : null}
      {!fixtureState.loading && fixtureState.error ? (
        <ErrorState message={fixtureState.error} onRetry={fixtureState.retry} />
      ) : null}
      {!fixtureState.loading && !fixtureState.error && !fixture ? (
        <EmptyState title="Match not found.">This match is not in the current data snapshot.</EmptyState>
      ) : null}

      {fixture ? (
        <>
          <Card className="mb-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <Badge>{fixture.status || "scheduled"}</Badge>
              {fixture.season ? <span className="text-xs text-slate-500 dark:text-slate-400">Season {fixture.season}</span> : null}
            </div>
            {fixture.home_goals !== null && fixture.home_goals !== undefined ? (
              <p className="mt-3 text-xl font-bold tabular-nums">
                {fixture.home_goals} – {fixture.away_goals ?? "?"}
              </p>
            ) : null}
            {fixture.home_corners !== null && fixture.home_corners !== undefined ? (
              <p className="mt-1 text-sm text-slate-600 dark:text-slate-300">
                Corners {fixture.home_corners} – {fixture.away_corners ?? "?"}
              </p>
            ) : null}
            {hasExpected && expected ? (
              <div className="mt-4">
                <KeyValueRows
                  rows={[
                    {
                      label: "Expected goals",
                      value: `${formatNumber(expected.homeXg, 2)} – ${formatNumber(expected.awayXg, 2)}`,
                    },
                    {
                      label: "Expected corners",
                      value: `${formatNumber(expected.homeCorners, 1)} – ${formatNumber(expected.awayCorners, 1)}`,
                    },
                  ]}
                />
              </div>
            ) : (
              <p className="mt-3 text-xs text-slate-500 dark:text-slate-400">
                No expected goals or corners supplied for this match.
              </p>
            )}
          </Card>

          <h2 className="mb-2 mt-6 text-sm font-bold uppercase tracking-wide text-slate-500 dark:text-slate-400">
            All markets: estimate vs odds
          </h2>
          {statusState.error ? (
            <p className="mb-3 text-xs text-amber-700 dark:text-amber-300">
              Market status unavailable: {statusState.error}
            </p>
          ) : null}

          {rows.length === 0 ? (
            <EmptyState title="No market estimates for this match.">
              Odds or predictions have not been loaded for this fixture yet.
            </EmptyState>
          ) : (
            <div className="space-y-3">
              {rows.map((row) => (
                <Card key={row.key}>
                  <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0">
                      <h3 className="font-bold leading-tight">
                        {marketLabel(row.market)} · {selectionLabel(row.selection, row.line)}
                      </h3>
                      {row.line !== null && row.line !== undefined ? (
                        <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
                          Line {formatLine(row.line)}
                        </p>
                      ) : null}
                    </div>
                    <Badge tone={statusTone(row.status)}>{titleCase(row.status)}</Badge>
                  </div>
                  <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-3">
                    <Metric label="Our estimate" value={formatPercent(row.modelProb)} />
                    <Metric label="Market estimate" value={formatPercent(row.marketProb)} />
                    <Metric label="Best odds" value={formatOdds(row.odds)} />
                    <Metric
                      label="Edge"
                      value={formatSignedPercent(row.edge)}
                      highlight={(row.edge ?? 0) > 0}
                    />
                    <Metric label="EV" value={formatSignedPercent(row.ev)} highlight={(row.ev ?? 0) > 0} />
                    <Metric label="Bookmaker" value={row.bookmaker} />
                  </div>
                </Card>
              ))}
            </div>
          )}
        </>
      ) : null}
    </>
  );
}

function Metric({
  label,
  value,
  highlight = false,
}: {
  label: string;
  value: string;
  highlight?: boolean;
}) {
  return (
    <div className="rounded-xl bg-slate-50 p-3 dark:bg-slate-800/60">
      <p className="text-xs text-slate-500 dark:text-slate-400">{label}</p>
      <p
        className={`mt-0.5 font-bold tabular-nums ${
          highlight ? "text-emerald-700 dark:text-emerald-300" : ""
        }`}
      >
        {value}
      </p>
    </div>
  );
}
