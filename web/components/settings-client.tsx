"use client";

import { useEffect, useState } from "react";

import { useApiData } from "@/hooks/use-api";
import { apiGetProtected, apiPutProtected, errorMessage } from "@/lib/api";
import type { SettingsResponse } from "@/lib/types";
import {
  Card,
  ErrorState,
  LoadingState,
  PageHeader,
  SectionTitle,
  inputClassName,
  primaryButtonClassName,
} from "@/components/ui";

interface Field {
  key: string;
  label: string;
  hint: string;
  kind?: "number" | "boolean";
}

const SAFE_FIELDS: Field[] = [
  { key: "min_safe_prob", label: "Minimum safety probability", hint: "Fraction, e.g. 0.80 = 80%." },
  { key: "min_fair_odds", label: "Minimum fair odds", hint: "Decimal fair odds lower bound." },
  { key: "odds_margin_buffer", label: "Odds margin buffer", hint: "Multiplier applied to fair odds for the price check." },
  { key: "picks_per_day", label: "Picks per day", hint: "Requested maximum number of daily picks." },
  { key: "min_picks_per_day", label: "Minimum picks per day", hint: "Below this, the screen shows the no-pick state." },
  { key: "max_picks_per_day", label: "Maximum picks per day", hint: "Hard cap; thresholds are never lowered to reach it." },
  { key: "require_research", label: "Require research for Final", hint: "When true, stats-only picks remain Provisional.", kind: "boolean" },
  { key: "model_weight", label: "Goal-model weight", hint: "Weight on the goal-grid estimate." },
  { key: "market_blend_weight", label: "Market anchoring weight", hint: "Weight on margin-removed bookmaker probabilities." },
  { key: "dispute_gap", label: "Dispute gap", hint: "Difference that flags model and market disagreement." },
  { key: "safety_sample_penalty", label: "Thin-sample penalty", hint: "Safety-score deduction for small samples." },
  { key: "safety_dispute_penalty", label: "Dispute penalty", hint: "Safety-score deduction when views disagree." },
  { key: "safety_research_penalty", label: "Research penalty", hint: "Safety-score deduction before notes are applied." },
  { key: "safety_volatility_penalty", label: "Volatility penalty", hint: "Safety-score deduction for volatile matches." },
  { key: "approval_min_n", label: "Approval minimum n", hint: "Calibration observations required for market approval." },
  { key: "approval_max_gap", label: "Approval max gap", hint: "Largest allowed actual-vs-predicted gap." },
  { key: "enable_corners", label: "Corners enabled", hint: "Off by default; not part of the safe set.", kind: "boolean" },
  { key: "enable_btts", label: "BTTS enabled", hint: "Off by default; not part of the safe set.", kind: "boolean" },
];

const V1_FIELDS: Field[] = [
  { key: "bankroll", label: "Bankroll", hint: "Paper bankroll used for V1 stake sizing." },
  { key: "min_edge", label: "Minimum edge", hint: "Fraction, e.g. 0.03 = 3 percentage points." },
  { key: "min_ev", label: "Minimum EV", hint: "Fraction, e.g. 0.05 = 5% expected value." },
  { key: "kelly_fraction", label: "Kelly fraction", hint: "Fraction of full Kelly, e.g. 0.25." },
  { key: "max_stake_pct", label: "Max stake %", hint: "Fraction of bankroll per bet, e.g. 0.02." },
  { key: "min_odds", label: "Minimum odds", hint: "Decimal odds lower bound, e.g. 1.5." },
  { key: "max_odds", label: "Maximum odds", hint: "Decimal odds upper bound, e.g. 6.0." },
  { key: "decay_half_life_days", label: "Decay half-life (days)", hint: "Recency weighting for model training." },
  { key: "min_team_matches", label: "Minimum team matches", hint: "Matches required before a team is modelled." },
];

const ALL_FIELDS = [...SAFE_FIELDS, ...V1_FIELDS];

function isTrue(value: string | undefined): boolean {
  return String(value ?? "").trim().toLowerCase() === "true";
}

export function SettingsClient() {
  const { data, loading, error, retry } = useApiData<SettingsResponse>(
    () => apiGetProtected<SettingsResponse>("/settings"),
    [],
  );
  const [form, setForm] = useState<Record<string, string>>({});
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState<{ kind: "ok" | "error"; text: string } | null>(null);

  useEffect(() => {
    if (data?.settings) setForm({ ...data.settings });
  }, [data]);

  function renderField(field: Field) {
    const value = form[field.key] ?? "";
    return (
      <label key={field.key} className="block">
        <span className="text-sm font-semibold">{field.label}</span>
        {field.kind === "boolean" ? (
          <select
            value={isTrue(value) ? "true" : "false"}
            onChange={(event) =>
              setForm((previous) => ({ ...previous, [field.key]: event.target.value }))
            }
            className={`mt-1 ${inputClassName}`}
          >
            <option value="true">true</option>
            <option value="false">false</option>
          </select>
        ) : (
          <input
            type="number"
            step="any"
            inputMode="decimal"
            value={value}
            onChange={(event) =>
              setForm((previous) => ({ ...previous, [field.key]: event.target.value }))
            }
            className={`mt-1 ${inputClassName}`}
          />
        )}
        <span className="mt-1 block text-xs text-slate-500 dark:text-slate-400">{field.hint}</span>
      </label>
    );
  }

  async function save() {
    setSaving(true);
    setMessage(null);
    const payload: Record<string, string> = {};
    for (const field of ALL_FIELDS) {
      if (form[field.key] !== undefined && form[field.key] !== "") {
        payload[field.key] = form[field.key];
      }
    }
    try {
      await apiPutProtected<SettingsResponse>("/settings", payload);
      setMessage({ kind: "ok", text: "Settings saved. New API requests use these values." });
      retry();
    } catch (saveError) {
      setMessage({ kind: "error", text: errorMessage(saveError) });
    } finally {
      setSaving(false);
    }
  }

  return (
    <>
      <PageHeader
        title="Settings"
        subtitle="Thresholds, weights and penalties for the analyst. API_ACCESS_KEY stays in the environment and cannot be edited here."
      />

      {loading ? <LoadingState label="Loading settings…" /> : null}
      {!loading && error ? <ErrorState message={error} onRetry={retry} /> : null}

      {!loading && !error && data ? (
        <>
          <p className="mb-3 text-xs text-slate-500 dark:text-slate-400">Source: {data.source || "unknown"}</p>
          {message ? (
            <div
              className={`mb-4 rounded-xl border px-3 py-2 text-sm ${
                message.kind === "ok"
                  ? "border-emerald-300 bg-emerald-50 text-emerald-800 dark:border-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-200"
                  : "border-rose-300 bg-rose-50 text-rose-800 dark:border-rose-800 dark:bg-rose-950/60 dark:text-rose-200"
              }`}
              role="status"
            >
              {message.text}
            </div>
          ) : null}

          <SectionTitle>High-probability picks</SectionTitle>
          <Card>
            <div className="space-y-4">{SAFE_FIELDS.map(renderField)}</div>
          </Card>

          <SectionTitle>Original value finder</SectionTitle>
          <Card>
            <div className="space-y-4">{V1_FIELDS.map(renderField)}</div>
          </Card>

          <button
            type="button"
            onClick={save}
            disabled={saving}
            className={`mt-5 ${primaryButtonClassName}`}
          >
            {saving ? "Saving…" : "Save settings"}
          </button>
        </>
      ) : null}
    </>
  );
}
