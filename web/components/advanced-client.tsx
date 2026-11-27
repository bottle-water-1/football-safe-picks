"use client";

import Link from "next/link";

import { Card, PageHeader, secondaryButtonClassName } from "@/components/ui";

const LINKS = [
  { href: "/fixtures", title: "Fixtures", body: "Browse the loaded snapshot and open full match analysis." },
  { href: "/value-bets", title: "Value bets (V1)", body: "The original edge-ranked screen, kept for comparison only." },
  { href: "/history", title: "History (V1)", body: "Simulated walk-forward value picks from past seasons." },
  { href: "/paper-bets", title: "Paper bets (V1)", body: "Existing paper-trading records from the first phase." },
  { href: "/performance", title: "Performance (V1)", body: "Paper-bankroll results for the original value finder." },
];

export function AdvancedClient() {
  return (
    <>
      <PageHeader
        title="Advanced"
        subtitle="Earlier value-bet tools remain available, but the daily workflow lives in Today's Picks."
      />
      <div className="space-y-3">
        {LINKS.map((item) => (
          <Link
            key={item.href}
            href={item.href}
            className="block rounded-2xl border border-slate-200 bg-white p-4 shadow-sm transition-colors hover:border-indigo-400 dark:border-slate-800 dark:bg-slate-900 dark:hover:border-indigo-500"
          >
            <h2 className="text-base font-bold">{item.title}</h2>
            <p className="mt-1 text-sm text-slate-600 dark:text-slate-400">{item.body}</p>
          </Link>
        ))}
      </div>

      <Card className="mt-4">
        <p className="text-sm text-slate-700 dark:text-slate-300">
          These screens do not produce today&apos;s high-probability picks. Use Research to add manual
          notes, then return to the home screen for fair odds and the price check.
        </p>
      </Card>

      <div className="mt-6">
        <Link href="/" className={secondaryButtonClassName}>Back to today&apos;s picks</Link>
      </div>
    </>
  );
}
