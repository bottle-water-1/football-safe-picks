"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import type { ReactNode } from "react";

const NAV = [
  { href: "/", label: "Today" },
  { href: "/research", label: "Research" },
  { href: "/tracker", label: "Tracker" },
  { href: "/model-health", label: "Model health" },
  { href: "/fixtures", label: "Analysis" },
  { href: "/advanced", label: "Advanced" },
  { href: "/settings", label: "Settings" },
];

export function AppShell({ children }: { children: ReactNode }) {
  const pathname = usePathname();

  return (
    <div className="flex min-h-screen flex-col bg-slate-50 text-slate-900 dark:bg-slate-950 dark:text-slate-100">
      <header className="sticky top-0 z-20 border-b border-slate-200 bg-slate-50/95 backdrop-blur dark:border-slate-800 dark:bg-slate-950/95">
        <div className="mx-auto max-w-2xl px-4 pt-3">
          <div className="flex items-center justify-between gap-3">
            <Link href="/" className="text-base font-bold tracking-tight sm:text-lg">
              Safe Picks Analyst
            </Link>
            <span className="shrink-0 rounded-full border border-slate-300 px-2.5 py-1 text-[11px] font-semibold uppercase tracking-wide text-slate-600 dark:border-slate-700 dark:text-slate-300">
              Estimates
            </span>
          </div>
          <p className="mt-2 rounded-lg bg-indigo-50 px-3 py-2 text-xs font-medium text-indigo-900 dark:bg-indigo-950/60 dark:text-indigo-200">
            High-probability picks with fair odds and honest risks. Never a promise of a result.
          </p>
        </div>
        <nav
          aria-label="Main navigation"
          className="mt-2 overflow-x-auto border-t border-slate-200 dark:border-slate-800"
        >
          <div className="mx-auto flex min-w-max max-w-2xl gap-1 px-2 py-2">
            {NAV.map((item) => {
              const active =
                item.href === "/"
                  ? pathname === "/"
                  : pathname.startsWith(item.href) ||
                    (item.href === "/fixtures" && pathname.startsWith("/matches"));
              return (
                <Link
                  key={item.href}
                  href={item.href}
                  aria-current={active ? "page" : undefined}
                  className={`min-h-11 rounded-lg px-3 py-2 text-sm font-semibold transition-colors ${
                    active
                      ? "bg-slate-900 text-white dark:bg-slate-100 dark:text-slate-900"
                      : "text-slate-600 hover:bg-slate-200 dark:text-slate-300 dark:hover:bg-slate-800"
                  }`}
                >
                  {item.label}
                </Link>
              );
            })}
          </div>
        </nav>
      </header>
      <main className="mx-auto w-full max-w-2xl flex-1 px-3 py-5 pb-12">{children}</main>
      <footer className="border-t border-slate-200 px-4 py-4 text-center text-xs text-slate-600 dark:border-slate-800 dark:text-slate-400">
        Estimates, not guarantees. Betting can lose money. Only use money you can afford to lose.
      </footer>
    </div>
  );
}
