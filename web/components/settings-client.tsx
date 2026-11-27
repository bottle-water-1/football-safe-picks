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
  inputClassName,
  primaryButtonClassName,
} from "@/components/ui";

const FIELDS: Array<{ key: string; label: string; hint: string }> = [
  { key: "bankroll", label: "Bankroll", hint: "Paper bankroll used for stake sizing." },
  { key: "min_edge", label: "Minimum edge", hint: "Fraction, e.g. 0.03 = 3 percentage points." },
  { key: "min_ev", label: "Minimum EV", hint: "Fraction, e.g. 0.05 = 5% expected value." },
  { key: "kelly_fraction", label: "Kelly fraction", hint: "Fraction of full Kelly, e.g. 0.25." },
  { key: "max_stake_pct", label: "Max stake %", hint: "Fraction of bankroll per bet, e.g. 0.02." },
  { key: "min_odds", label: "Minimum odds", hint: "Decimal odds lower bound, e.g. 1.5." },
  { key: "max_odds", label: "Maximum odds", hint: "Decimal odds upper bound, e.g. 6.0." },
  { key: "decay_half_life_days", label: "Decay half-life (days)", hint: "Recency weighting for model training." },
  { key: "min_team_matches", label: "Minimum team matches", hint: "Matches required before a team is modelled." },
];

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

  async function save() {
    setSaving(true);
    setMessage(null);
    const payload: Record<string, string> = {};
    for (const field of FIELDS) {
      if (form[field.key] !== undefined && form[field.key] !== "") {
        payload[field.key] = form[field.key];
      }
    }
    try {
      await apiPutProtected<SettingsResponse>("/settings", payload);
      setMessage({ kind: "ok", text: "Settings saved." });
      retry();
    } catch (saveError) {
      setMessage({ kind: "error", text: errorMessage(saveError) });
    } finally {
      setSaving(false);
    }
  }

  return (
    <>
      <PageHeader title="Settings" subtitle="Thresholds are read by the value finder on its next run." />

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
          <Card>
            <div className="space-y-4">
              {FIELDS.map((field) => (
                <label key={field.key} className="block">
                  <span className="text-sm font-semibold">{field.label}</span>
                  <input
                    type="number"
                    step="any"
                    inputMode="decimal"
                    value={form[field.key] ?? ""}
                    onChange={(event) =>
                      setForm((previous) => ({ ...previous, [field.key]: event.target.value }))
                    }
                    className={`mt-1 ${inputClassName}`}
                  />
                  <span className="mt-1 block text-xs text-slate-500 dark:text-slate-400">
                    {field.hint}
                  </span>
                </label>
              ))}
            </div>
            <button
              type="button"
              onClick={save}
              disabled={saving}
              className={`mt-5 ${primaryButtonClassName}`}
            >
              {saving ? "Saving…" : "Save settings"}
            </button>
          </Card>
        </>
      ) : null}
    </>
  );
}
