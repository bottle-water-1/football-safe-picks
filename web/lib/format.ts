export function toNumber(value: unknown): number | null {
  if (typeof value === "number" && Number.isFinite(value)) return value;
  if (typeof value === "string" && value.trim() !== "") {
    const parsed = Number(value);
    if (Number.isFinite(parsed)) return parsed;
  }
  return null;
}

function dash(value: string | null | undefined): string {
  return value && value.trim() ? value : "—";
}

export function formatPercent(value: unknown, digits = 1): string {
  const number = toNumber(value);
  return number === null ? "—" : `${(number * 100).toFixed(digits)}%`;
}

export function formatSignedPercent(value: unknown, digits = 1): string {
  const number = toNumber(value);
  if (number === null) return "—";
  const sign = number > 0 ? "+" : "";
  return `${sign}${(number * 100).toFixed(digits)}%`;
}

export function formatMoney(value: unknown, digits = 2): string {
  const number = toNumber(value);
  if (number === null) return "—";
  return number.toLocaleString(undefined, {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
}

export function formatOdds(value: unknown): string {
  const number = toNumber(value);
  return number === null ? "—" : number.toFixed(2);
}

export function formatNumber(value: unknown, digits = 3): string {
  const number = toNumber(value);
  return number === null ? "—" : number.toFixed(digits);
}

export function formatLine(value: unknown): string {
  if (value === null || value === undefined || value === "") return "";
  const number = toNumber(value);
  if (number === null) return String(value);
  return Number.isInteger(number) ? String(number) : String(number);
}

export function linesMatch(a: unknown, b: unknown): boolean {
  const aEmpty = a === null || a === undefined || a === "";
  const bEmpty = b === null || b === undefined || b === "";
  if (aEmpty || bEmpty) return true;
  const aNumber = toNumber(a);
  const bNumber = toNumber(b);
  if (aNumber !== null && bNumber !== null) return Math.abs(aNumber - bNumber) < 0.001;
  return String(a).trim() === String(b).trim();
}

export function localDateISO(date: Date = new Date()): string {
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

export function utcDateISO(date: Date = new Date()): string {
  return date.toISOString().slice(0, 10);
}

export function addDaysISO(iso: string, days: number): string {
  const [year, month, day] = iso.split("-").map(Number);
  const date = new Date(year ?? 1970, (month ?? 1) - 1, day ?? 1, 12);
  date.setDate(date.getDate() + days);
  return localDateISO(date);
}

export function formatKickoff(value: unknown): string {
  if (typeof value !== "string" || !value.trim()) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return new Intl.DateTimeFormat(undefined, {
    weekday: "short",
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  }).format(date);
}

const MARKET_LABELS: Record<string, string> = {
  "1x2": "Match result (1X2)",
  match_result: "Match result (1X2)",
  ou_goals: "Goals over/under",
  goals_ou: "Goals over/under",
  btts: "Both teams to score",
  ou_corners: "Corners over/under",
  corners_ou: "Corners over/under",
  team_ou_corners: "Team corners over/under",
};

const SELECTION_LABELS: Record<string, string> = {
  home: "Home",
  draw: "Draw",
  away: "Away",
  yes: "Yes",
  no: "No",
  over: "Over",
  under: "Under",
};

function words(value: string): string {
  return value
    .replace(/[_-]+/g, " ")
    .trim()
    .split(/\s+/)
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(" ");
}

export function marketLabel(value: unknown): string {
  if (typeof value !== "string" || !value.trim()) return "Market";
  const key = value.toLowerCase();
  return MARKET_LABELS[key] ?? words(value);
}

export function selectionLabel(value: unknown, line?: unknown): string {
  if (typeof value !== "string" || !value.trim()) return "—";
  const key = value.toLowerCase();
  const prefix = SELECTION_LABELS[key];
  if (prefix) {
    const suffix = formatLine(line);
    return suffix ? `${prefix} ${suffix}` : prefix;
  }
  return words(value);
}

export function statusTone(status: string): string {
  const key = status.toLowerCase();
  if (key === "approved" || key === "won" || key === "ok" || key === "finished") {
    return "border-emerald-300 bg-emerald-50 text-emerald-800 dark:border-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-300";
  }
  if (key === "experimental" || key === "pending" || key === "scheduled") {
    return "border-amber-300 bg-amber-50 text-amber-800 dark:border-amber-800 dark:bg-amber-950/60 dark:text-amber-300";
  }
  if (key === "rejected" || key === "lost") {
    return "border-rose-300 bg-rose-50 text-rose-800 dark:border-rose-800 dark:bg-rose-950/60 dark:text-rose-300";
  }
  return "border-slate-300 bg-slate-100 text-slate-700 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300";
}

export function titleCase(value: string): string {
  return words(value);
}
