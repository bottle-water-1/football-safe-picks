import type { NextRequest } from "next/server";

/**
 * Server-side proxy for owner-only API actions.
 *
 * The shared secret stays in the web server environment and is added here;
 * it is never sent to the browser. Only explicitly allowed paths are proxied.
 */
const ALLOWED_PATHS = [
  /^settings$/,
  /^paper-bets$/,
  /^paper-bets\/[^/]+\/settle$/,
  /^research-notes$/,
  /^safe-picks\/[^/]+\/odds$/,
  /^safe-picks\/[^/]+\/played$/,
  /^safe-picks\/[^/]+\/settle$/,
];

function isAllowed(path: string): boolean {
  return ALLOWED_PATHS.some((pattern) => pattern.test(path));
}

function backendUrl(path: string, request: NextRequest): URL {
  const base = (
    process.env.API_BASE_URL ||
    process.env.NEXT_PUBLIC_API_BASE_URL ||
    "http://localhost:8000"
  ).replace(/\/+$/, "");
  const url = new URL(`${base}/${path}`);
  url.search = request.nextUrl.search;
  return url;
}

async function proxy(
  request: NextRequest,
  method: "GET" | "POST" | "PUT",
  segments: string[],
): Promise<Response> {
  const path = segments.join("/");
  if (!isAllowed(path)) {
    return Response.json({ detail: "This API path is not available through the web proxy." }, { status: 403 });
  }

  const apiKey = (process.env.API_ACCESS_KEY || "").trim();
  if (!apiKey) {
    return Response.json({ detail: "API_ACCESS_KEY is not configured on the web server." }, { status: 503 });
  }

  const headers = new Headers();
  const contentType = request.headers.get("content-type");
  if (contentType) headers.set("content-type", contentType);
  headers.set("X-API-Key", apiKey);

  try {
    const upstream = await fetch(backendUrl(path, request), {
      method,
      headers,
      body: method === "GET" ? undefined : await request.text(),
      cache: "no-store",
    });
    const body = await upstream.text();
    return new Response(body, {
      status: upstream.status,
      headers: {
        "content-type": upstream.headers.get("content-type") || "application/json",
      },
    });
  } catch {
    return Response.json({ detail: "Cannot reach the analyst API. Check that the backend is running." }, { status: 502 });
  }
}

type Context = { params: Promise<{ path: string[] }> };

export async function GET(request: NextRequest, { params }: Context) {
  return proxy(request, "GET", (await params).path);
}

export async function POST(request: NextRequest, { params }: Context) {
  return proxy(request, "POST", (await params).path);
}

export async function PUT(request: NextRequest, { params }: Context) {
  return proxy(request, "PUT", (await params).path);
}
