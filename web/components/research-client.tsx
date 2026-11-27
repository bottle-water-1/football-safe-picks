"use client";

import Link from "next/link";
import { useState } from "react";

import {
  Badge,
  Card,
  EmptyState,
  ErrorState,
  LoadingState,
  PageHeader,
  SectionTitle,
  inputClassName,
  primaryButtonClassName,
  secondaryButtonClassName,
} from "@/components/ui";
import { useApiData } from "@/hooks/use-api";
import { apiGet, apiPostProtected, errorMessage } from "@/lib/api";
import { formatKickoff } from "@/lib/format";
import type { ResearchNotesResponse, ResearchPostResponse } from "@/lib/types";

export function ResearchClient() {
  const [date, setDate] = useState("");
  const [jsonText, setJsonText] = useState("");
  const [copyStatus, setCopyStatus] = useState("");
  const [applying, setApplying] = useState(false);
  const [applyError, setApplyError] = useState<string | null>(null);
  const [applied, setApplied] = useState<ResearchPostResponse | null>(null);

  const brief = useApiData<string>(() => apiGet<string>("/research-brief", { date }), [date]);
  const notes = useApiData<ResearchNotesResponse>(() => apiGet<ResearchNotesResponse>("/research-notes"), []);

  async function copyBrief() {
    if (!brief.data) return;
    try {
      await navigator.clipboard.writeText(brief.data);
      setCopyStatus("Brief copied. Paste it into Claude, then paste the JSON reply below.");
    } catch {
      setCopyStatus("Copy failed. Select the brief text and copy it manually.");
    }
  }

  async function applyJson() {
    if (!jsonText.trim() || applying) return;
    setApplying(true);
    setApplyError(null);
    setApplied(null);
    try {
      const parsed = JSON.parse(jsonText) as unknown;
      const record = parsed && typeof parsed === "object" && !Array.isArray(parsed)
        ? (parsed as Record<string, unknown>)
        : null;
      const payload = record && "note" in record ? { note: record.note } : { note: parsed };
      const response = await apiPostProtected<ResearchPostResponse>("/research-notes", payload);
      setApplied(response);
      setJsonText("");
      notes.retry();
    } catch (error) {
      setApplyError(errorMessage(error));
    } finally {
      setApplying(false);
    }
  }

  const appliedNotes = notes.data?.notes ?? [];

  return (
    <>
      <PageHeader
        title="Research"
        subtitle="Manual research only: build the brief, ask Claude, then paste the JSON reply. Nothing searches the web automatically."
      />

      <SectionTitle>1. Build and copy the brief</SectionTitle>
      <Card>
        <label className="block text-xs font-semibold text-slate-600 dark:text-slate-300" htmlFor="brief-date">
          Kickoff date
          <input
            id="brief-date"
            type="date"
            value={date}
            onChange={(event) => setDate(event.target.value)}
            className={`mt-1 ${inputClassName}`}
          />
        </label>
        <button
          type="button"
          onClick={copyBrief}
          disabled={!brief.data}
          className={`mt-3 ${secondaryButtonClassName}`}
        >
          Copy brief
        </button>
        {copyStatus ? (
          <p className="mt-2 text-xs text-slate-600 dark:text-slate-400" role="status">{copyStatus}</p>
        ) : null}

        {brief.loading ? <div className="mt-3"><LoadingState label="Building brief…" /></div> : null}
        {!brief.loading && brief.error ? (
          <div className="mt-3"><ErrorState message={brief.error} onRetry={brief.retry} /></div>
        ) : null}
        {!brief.loading && !brief.error && brief.data ? (
          <pre className="mt-3 max-h-96 overflow-auto whitespace-pre-wrap rounded-xl bg-slate-50 p-3 text-xs leading-relaxed text-slate-700 dark:bg-slate-800/60 dark:text-slate-200">
            {brief.data}
          </pre>
        ) : null}
      </Card>

      <SectionTitle>2. Paste research JSON</SectionTitle>
      <Card>
        <label className="block text-sm font-semibold" htmlFor="research-json">
          Paste research JSON
        </label>
        <textarea
          id="research-json"
          value={jsonText}
          onChange={(event) => setJsonText(event.target.value)}
          rows={10}
          placeholder='{"date":"2026-11-27","matches":[...]}'
          className={`mt-1 font-mono text-xs ${inputClassName}`}
        />
        <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
          Plain-language validation errors appear below. Invalid notes are never applied.
        </p>
        <button
          type="button"
          onClick={applyJson}
          disabled={applying || !jsonText.trim()}
          className={`mt-3 ${primaryButtonClassName}`}
        >
          {applying ? "Checking note…" : "Apply research note"}
        </button>
        {applyError ? (
          <div className="mt-3 rounded-xl border border-rose-300 bg-rose-50 p-3 text-sm text-rose-800 dark:border-rose-800 dark:bg-rose-950/50 dark:text-rose-200" role="alert">
            {applyError}
          </div>
        ) : null}
        {applied ? (
          <div className="mt-3 rounded-xl border border-emerald-300 bg-emerald-50 p-3 text-sm text-emerald-800 dark:border-emerald-800 dark:bg-emerald-950/50 dark:text-emerald-200" role="status">
            Applied {applied.applied} pick{applied.applied === 1 ? "" : "s"} for {applied.date}.
            {applied.warnings?.length ? ` Warnings: ${applied.warnings.join("; ")}` : ""}
          </div>
        ) : null}
      </Card>

      <SectionTitle>Notes already applied</SectionTitle>
      {notes.loading ? <LoadingState label="Loading applied notes…" /> : null}
      {!notes.loading && notes.error ? <ErrorState message={notes.error} onRetry={notes.retry} /> : null}
      {!notes.loading && !notes.error && appliedNotes.length === 0 ? (
        <EmptyState title="No research notes applied yet.">
          Picks stay Provisional until a valid note is pasted here.
        </EmptyState>
      ) : null}
      <div className="space-y-3">
        {appliedNotes.map((note, index) => (
          <Card key={`${note.date}-${index}`}>
            <div className="flex items-center justify-between gap-2">
              <p className="text-sm font-bold">{formatKickoff(note.date)}</p>
              <Badge>{note.matches.length} match{note.matches.length === 1 ? "" : "es"}</Badge>
            </div>
            <ul className="mt-2 space-y-1 text-sm text-slate-700 dark:text-slate-300">
              {note.matches.map((match, matchIndex) => (
                <li key={`${match.home}-${match.away}-${matchIndex}`}>
                  {match.home || "?"} vs {match.away || "?"}
                  {match.confidence ? ` · ${match.confidence} confidence` : ""}
                  {match.source_count ? ` · ${match.source_count} source(s)` : ""}
                </li>
              ))}
            </ul>
          </Card>
        ))}
      </div>

      <div className="mt-6">
        <Link href="/" className={secondaryButtonClassName}>Back to today&apos;s picks</Link>
      </div>
    </>
  );
}
