import { formatPercent } from "@/lib/format";
import type { RealityCheck } from "@/lib/types";
import { Card, SectionTitle } from "@/components/ui";

export function RealityCheckPanel({
  check,
  combined,
  hasPicks = true,
}: {
  check: RealityCheck | null | undefined;
  combined?: number | null;
  hasPicks?: boolean;
}) {
  const lines = Array.isArray(check?.lines) ? check.lines.filter(Boolean) : [];
  const combinedValue = combined !== undefined ? combined : check?.combined_probability ?? null;
  return (
    <div className="mt-6">
      <SectionTitle>Reality check</SectionTitle>
      <Card className="border-amber-200 bg-amber-50 dark:border-amber-900 dark:bg-amber-950/40">
        {hasPicks && combinedValue !== null ? (
          <p className="text-sm font-semibold text-amber-900 dark:text-amber-200">
            All listed picks landing: {formatPercent(combinedValue, 0)}. Combining multiplies risk.
          </p>
        ) : null}
        <ul className="mt-2 space-y-2 text-sm text-amber-900 dark:text-amber-200">
          {(lines.length ? lines : [
            "Even a high-probability pick can lose. Treat every probability as an estimate.",
            "Short odds mean small profit, and bookmaker margins can make long-run results break-even or negative.",
          ]).map((line, index) => (
            <li key={`${index}-${line}`} className="flex gap-2">
              <span aria-hidden="true">•</span>
              <span>{line}</span>
            </li>
          ))}
        </ul>
      </Card>
    </div>
  );
}
