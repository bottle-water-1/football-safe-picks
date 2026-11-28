"use client";

import Link from "next/link";
import { useMemo, useState } from "react";

import { RealityCheckPanel } from "@/components/reality-check";
import {
  Badge,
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
import { useApiData } from "@/hooks/use-api";
import { apiGet, apiPostProtected, apiPutProtected, errorMessage } from "@/lib/api";
import { formatKickoff, formatOdds, formatPercent, toNumber, utcDateISO } from "@/lib/format";
import {
  isFinalPick,
  localOddsVerdict,
  safeMatchName,
  safeMarketLabel,
  safeSelectionLabel,
} from "@/lib/safe";
import type { OddsVerdict, SafePick, SafePicksResponse, SkippedTeam } from "@/lib/types";

function PickCard({
  pick,
  index,
  buffer,
}: {
  pick: SafePick;
  index: number;
  buffer: number | undefined;
}) {
  const initialOdds = pick.user_odds !== null && pick.user_odds !== undefined
    ? String(pick.user_odds)
    : "";
  const [oddsInput, setOddsInput] = useState(initialOdds);
  const [storedVerdict, setStoredVerdict] = useState<OddsVerdict | null>(
    pick.odds_verdict ?? null,
  );
  const [played, setPlayed] = useState(Boolean(pick.played));
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);

  const liveVerdict = useMemo(
    () => localOddsVerdict(pick, oddsInput, buffer),
    [pick, oddsInput, buffer],
  );
  const verdict = storedVerdict && String(storedVerdict.user_odds) === oddsInput
    ? storedVerdict
    : liveVerdict;
  const fair = toNumber(pick.fair_odds);
  const required = fair !== null && buffer !== undefined ? fair * (toNumber(buffer) ?? 1) : null;
  const final = isFinalPick(pick);
  const reasons = Array.isArray(pick.reasons) ? pick.reasons.filter(Boolean) : [];
  const risks = Array.isArray(pick.risks) ? pick.risks.filter(Boolean) : [];

  async function saveOdds() {
    if (!oddsInput.trim() || busy) return;
    setBusy(true);
    setNotice(null);
    try {
      const response = await apiPutProtected<{ odds_verdict: OddsVerdict | null }>(
        `/safe-picks/${encodeURIComponent(String(pick.id))}/odds`,
        { odds: Number(oddsInput) },
      );
      setStoredVerdict(response.odds_verdict ?? null);
    } catch (error) {
      setNotice(errorMessage(error));
    } finally {
      setBusy(false);
    }
  }

  async function markPlayed() {
    if (busy || played) return;
    setBusy(true);
    setNotice(null);
    try {
      await apiPostProtected(`/safe-picks/${encodeURIComponent(String(pick.id))}/played`, {});
      setPlayed(true);
    } catch (error) {
      setNotice(errorMessage(error));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card className="border-indigo-200 dark:border-indigo-900">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="text-xs font-bold uppercase tracking-wide text-indigo-700 dark:text-indigo-300">
            Pick {index + 1} · {safeMarketLabel(pick.market)}
          </p>
          <h2 className="mt-1 text-lg font-bold leading-tight">{safeMatchName(pick)}</h2>
          <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
            {formatKickoff(pick.match?.kickoff)} · {safeSelectionLabel(pick)}
          </p>
        </div>
        <Badge tone={final
          ? "border-emerald-300 bg-emerald-50 text-emerald-800 dark:border-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-300"
          : "border-amber-300 bg-amber-50 text-amber-800 dark:border-amber-800 dark:bg-amber-950/60 dark:text-amber-300"}>
          {final ? "Final" : "Provisional"}
        </Badge>
      </div>

      <div className="mt-4 grid grid-cols-2 gap-2 sm:grid-cols-3">
        <Stat label="Safety" value={formatPercent(pick.calibrated_prob)} />
        <Stat label="Fair odds" value={formatOdds(pick.fair_odds)} />
        <Stat label="Sample" value={`n=${pick.sample_size ?? 0}`} />
      </div>
      <p className="mt-2 text-xs font-medium text-slate-700 dark:text-slate-300">
        {required !== null
          ? `Fair odds ${formatOdds(pick.fair_odds)} · don't take below ${formatOdds(required)}.`
          : `Fair odds ${formatOdds(pick.fair_odds)}.`}
      </p>

      <div className="mt-4">
        <p className="text-xs font-bold uppercase tracking-wide text-slate-500 dark:text-slate-400">
          Why this pick
        </p>
        <ul className="mt-1 space-y-1 text-sm">
          {(reasons.length ? reasons : ["No grounded reason text was available; skip this pick."])
            .map((reason, reasonIndex) => (
              <li key={`${reasonIndex}-${reason}`} className="flex gap-2">
                <span className="text-emerald-600 dark:text-emerald-400" aria-hidden="true">+</span>
                <span>{reason}</span>
              </li>
            ))}
        </ul>
      </div>

      <div className="mt-4">
        <p className="text-xs font-bold uppercase tracking-wide text-slate-500 dark:text-slate-400">
          Risks
        </p>
        <ul className="mt-1 space-y-1 text-sm text-slate-700 dark:text-slate-300">
          {(risks.length ? risks : ["Thin data or unconfirmed team news can change this estimate."])
            .map((risk, riskIndex) => (
              <li key={`${riskIndex}-${risk}`} className="flex gap-2">
                <span className="text-amber-600 dark:text-amber-400" aria-hidden="true">!</span>
                <span>{risk}</span>
              </li>
            ))}
        </ul>
      </div>

      <div className="mt-4 rounded-xl border border-slate-200 p-3 dark:border-slate-700">
        <label className="block text-sm font-semibold" htmlFor={`odds-${String(pick.id)}`}>
          Bookmaker odds
        </label>
        <div className="mt-1 flex gap-2">
          <input
            id={`odds-${String(pick.id)}`}
            type="number"
            min="1"
            step="0.01"
            inputMode="decimal"
            placeholder="e.g. 1.25"
            value={oddsInput}
            onChange={(event) => setOddsInput(event.target.value)}
            onBlur={saveOdds}
            className={inputClassName}
          />
        </div>
        {verdict ? (
          <p
            role="status"
            className={`mt-2 text-sm font-semibold ${
              verdict.worth_it
                ? "text-emerald-700 dark:text-emerald-300"
                : "text-rose-700 dark:text-rose-300"
            }`}
          >
            {verdict.message}
          </p>
        ) : (
          <p className="mt-2 text-xs text-slate-500 dark:text-slate-400">
            Enter the price on your screen to see whether it clears the required odds.
          </p>
        )}
      </div>

      {notice ? <p className="mt-3 text-sm text-rose-700 dark:text-rose-300">{notice}</p> : null}

      <div className="mt-4 flex flex-col gap-2 sm:flex-row">
        <button
          type="button"
          onClick={markPlayed}
          disabled={busy || played}
          className={`flex-1 ${primaryButtonClassName}`}
        >
          {played ? "Marked as played" : "I played this"}
        </button>
        <Link
          href={`/matches/${encodeURIComponent(String(pick.match_id))}`}
          className={`flex-1 text-center ${secondaryButtonClassName}`}
        >
          Match analysis
        </Link>
      </div>
    </Card>
  );
}

function SkippedTeams({ rows }: { rows: SkippedTeam[] }) {
  if (rows.length === 0) return null;
  return (
    <Card className="mt-4 border-amber-200 dark:border-amber-900">
      <p className="text-sm font-bold text-amber-900 dark:text-amber-200">No data, skipped</p>
      <p className="mt-1 text-xs text-slate-600 dark:text-slate-400">
        These teams do not have enough history in the frozen model, so their fixtures were
        left out rather than estimated from thin data.
      </p>
      <ul className="mt-2 space-y-1 text-sm">
        {rows.map((row, index) => (
          <li key={`${String(row.team)}-${String(row.fixture ?? "")}-${index}`}>
            <strong>{row.team}</strong> — no data, skipped
            <span className="ml-1 text-xs text-slate-500 dark:text-slate-400">
              {row.fixture}{row.league ? ` · ${row.league}` : ""}
              {typeof row.sample_size === "number"
                ? ` · n=${row.sample_size}/${row.required_sample_size ?? "?"}`
                : ""}
            </span>
          </li>
        ))}
      </ul>
    </Card>
  );
}

export function SafePicksClient() {
  const [date, setDate] = useState("");
  const { data, loading, error, retry } = useApiData<SafePicksResponse>(
    () => apiGet<SafePicksResponse>("/safe-picks", { date }),
    [date],
  );
  const picks = data?.picks ?? [];
  const hasProvisional = picks.some((pick) => !isFinalPick(pick));
  const fixture = data?.fixture_data;
  const skipped = data?.skipped_teams ?? [];
  const missingFixture = Boolean(fixture?.message);

  return (
    <>
      <PageHeader
        title="Today's Picks"
        subtitle="Up to three high-probability estimates, each with fair odds, reasons and risks."
      />

      <Card className="mb-4">
        <label className="block text-xs font-semibold text-slate-600 dark:text-slate-300" htmlFor="picks-date">
          Kickoff date
          <input
            id="picks-date"
            type="date"
            value={date}
            onChange={(event) => setDate(event.target.value)}
            className={`mt-1 ${inputClassName}`}
          />
        </label>
        <div className="mt-3 flex flex-wrap gap-2">
          <button type="button" onClick={() => setDate(utcDateISO())} className={secondaryButtonClassName}>
            Today (UTC)
          </button>
          <button
            type="button"
            onClick={() => setDate(fixture?.latest_fixture_date ?? "")}
            disabled={!fixture?.latest_fixture_date}
            className={secondaryButtonClassName}
          >
            Latest fixture date
          </button>
          <Link href="/research" className={secondaryButtonClassName}>
            Research brief
          </Link>
        </div>
      </Card>

      {loading ? <LoadingState label="Loading today's picks…" /> : null}
      {!loading && error ? <ErrorState message={error} onRetry={retry} /> : null}

      {!loading && !error && data ? (
        <>
          <p className="mb-3 text-xs text-slate-500 dark:text-slate-400">
            {data.date} · {picks.length} high-probability pick{picks.length === 1 ? "" : "s"}
            {fixture?.snapshot_from ? ` · snapshot from ${fixture.snapshot_from}` : ""}
          </p>

          {missingFixture ? (
            <Card className="mb-4 border-amber-200 bg-amber-50 dark:border-amber-900 dark:bg-amber-950/40">
              <p className="text-sm font-semibold text-amber-900 dark:text-amber-200">
                {fixture?.message}
              </p>
              <p className="mt-1 text-xs text-amber-800 dark:text-amber-300">
                Source: {fixture?.snapshot_source ?? "unknown"}
                {fixture?.latest_fixture_date
                  ? ` · newest fixture date ${fixture.latest_fixture_date}`
                  : ""}
              </p>
            </Card>
          ) : null}

          {picks.length === 0 ? (
            <EmptyState title={data.message || "No safe pick today"}>
              {missingFixture
                ? "No fixtures were available for this UTC date. Nothing is weakened just to fill the list."
                : "No candidate passed the probability, sample-size and market-approval gates in this snapshot. Nothing is weakened just to fill the list."}
            </EmptyState>
          ) : (
            <>
              {hasProvisional ? (
                <p className="mb-3 rounded-xl bg-amber-50 px-3 py-2 text-xs text-amber-900 dark:bg-amber-950/50 dark:text-amber-200">
                  Provisional picks are stats-only. Paste a research note to promote them to Final.
                </p>
              ) : null}
              <div className="space-y-4">
                {picks.map((pick, index) => (
                  <PickCard
                    key={String(pick.id ?? `${pick.match_id}-${pick.market}-${index}`)}
                    pick={pick}
                    index={index}
                    buffer={data.odds_margin_buffer}
                  />
                ))}
              </div>
              <Card className="mt-4">
                <p className="text-sm font-semibold">
                  Combined probability of this list: {formatPercent(data.combined_probability, 1)}.
                </p>
                <p className="mt-1 text-xs text-slate-600 dark:text-slate-400">
                  One miss lowers the combined result quickly; take each pick on its own merits and
                  skip any price that does not clear the required odds.
                </p>
              </Card>
              <RealityCheckPanel
                check={data.reality_check}
                combined={data.combined_probability}
                hasPicks={picks.length > 0}
              />
            </>
          )}

          {picks.length === 0 ? (
            <RealityCheckPanel
              check={data.reality_check}
              combined={data.combined_probability}
              hasPicks={false}
            />
          ) : null}

          <SkippedTeams rows={skipped} />

          <div className="mt-6 flex flex-wrap gap-2">
            <Link href="/tracker" className={secondaryButtonClassName}>Pick tracker</Link>
            <Link href="/model-health" className={secondaryButtonClassName}>Model health</Link>
            <Link href="/advanced" className={secondaryButtonClassName}>Advanced</Link>
          </div>
        </>
      ) : null}
    </>
  );
}
