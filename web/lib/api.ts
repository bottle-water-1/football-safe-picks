export const API_BASE_URL = (
  process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8000"
).replace(/\/+$/, "");

export class ApiError extends Error {
  readonly status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

type QueryValue = string | number | boolean | null | undefined;

function buildUrl(path: string, params?: Record<string, QueryValue>): string {
  const suffix = path.startsWith("/") ? path : `/${path}`;
  const url = suffix.startsWith("/api/server/")
    ? new URL(suffix, typeof window === "undefined" ? "http://localhost:3000" : window.location.origin)
    : new URL(`${API_BASE_URL}${suffix}`);
  if (params) {
    for (const [key, value] of Object.entries(params)) {
      if (value === null || value === undefined || value === "") continue;
      url.searchParams.set(key, String(value));
    }
  }
  return url.toString();
}

async function parseBody(response: Response): Promise<unknown> {
  const text = await response.text();
  if (!text) return undefined;
  try {
    return JSON.parse(text) as unknown;
  } catch {
    return text;
  }
}

function cleanDetail(value: unknown): string | null {
  if (typeof value !== "string") return null;
  const text = value.trim();
  return text ? text.slice(0, 300) : null;
}

function readErrorDetail(body: unknown): string | null {
  const direct = cleanDetail(body);
  if (direct) return direct;

  if (Array.isArray(body)) {
    const parts = body
      .map((item) => {
        if (item && typeof item === "object" && !Array.isArray(item)) {
          const record = item as Record<string, unknown>;
          const message =
            cleanDetail(record.msg) ??
            cleanDetail(record.message) ??
            cleanDetail(record.detail) ??
            "invalid value";
          const location = Array.isArray(record.loc)
            ? record.loc.filter((part): part is string => typeof part === "string").join(".")
            : "";
          return location ? `${location}: ${message}` : message;
        }
        return cleanDetail(item);
      })
      .filter((part): part is string => Boolean(part));
    return parts.length ? parts.join("; ").slice(0, 600) : null;
  }

  if (body && typeof body === "object") {
    const record = body as Record<string, unknown>;
    return readErrorDetail(record.detail ?? record.message ?? record.error);
  }
  return null;
}

async function request<T>(
  method: "GET" | "POST" | "PUT",
  path: string,
  options: { params?: Record<string, QueryValue>; body?: unknown } = {},
): Promise<T> {
  let response: Response;
  try {
    response = await fetch(buildUrl(path, options.params), {
      method,
      cache: "no-store",
      headers: options.body === undefined ? undefined : { "Content-Type": "application/json" },
      body: options.body === undefined ? undefined : JSON.stringify(options.body),
    });
  } catch {
    throw new ApiError(
      `Cannot reach the API at ${API_BASE_URL}. Check that the backend is running.`,
      0,
    );
  }

  const payload = await parseBody(response);
  if (!response.ok) {
    const detail = readErrorDetail(payload);
    throw new ApiError(
      `API request failed (${response.status})${detail ? `: ${detail}` : "."}`,
      response.status,
    );
  }
  return payload as T;
}

export function apiGet<T>(
  path: string,
  params?: Record<string, QueryValue>,
): Promise<T> {
  return request<T>("GET", path, { params });
}

export function apiPost<T>(path: string, body: unknown): Promise<T> {
  return request<T>("POST", path, { body });
}

export function apiPut<T>(path: string, body: unknown): Promise<T> {
  return request<T>("PUT", path, { body });
}

// Owner-only actions go through the Next server route, which adds X-API-Key.
function protectedPath(path: string): string {
  const suffix = path.startsWith("/") ? path : `/${path}`;
  return `/api/server${suffix}`;
}

export function apiGetProtected<T>(
  path: string,
  params?: Record<string, QueryValue>,
): Promise<T> {
  return request<T>("GET", protectedPath(path), { params });
}

export function apiPostProtected<T>(path: string, body: unknown): Promise<T> {
  return request<T>("POST", protectedPath(path), { body });
}

export function apiPutProtected<T>(path: string, body: unknown): Promise<T> {
  return request<T>("PUT", protectedPath(path), { body });
}

export function errorMessage(error: unknown): string {
  if (error instanceof Error && error.message) return error.message;
  return "Something went wrong while loading data.";
}
