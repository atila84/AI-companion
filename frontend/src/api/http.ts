/**
 * Shared fetch for the backend: sends the login cookies, adds the CSRF header
 * on state-changing requests, and transparently refreshes an expired session.
 */

export const API_BASE_URL: string = import.meta.env.VITE_API_BASE_URL ?? "http://localhost:8000";

/** An HTTP error from the backend, carrying its status so callers can branch on it. */
export class ApiError extends Error {
  readonly status: number;
  /** The backend's stable machine-readable `detail` (e.g. `age_verification_required`), when it sent one. */
  readonly code: string | null;

  constructor(status: number, message: string, code: string | null = null) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
  }
}

/** Backend `detail` codes that deserve a sentence a person can act on. */
const FRIENDLY_CODES: Record<string, string> = {
  age_verification_required:
    "That is for verified adults (18+). Open your companion's Settings and verify your age to use it.",
  age_verification_unavailable: "Age verification is not available yet, so 18+ features are switched off.",
  usage_limit_reached: "You have reached your usage limit for now.",
  free_capacity_reached: "Free chat is full for now. Please come back a little later.",
  upgrade_required: "That is part of a paid plan.",
  already_subscribed: "You already have a subscription.",
  billing_unavailable: "Subscriptions are not available yet.",
  invalid_credentials: "That did not match. Check your password and try again.",
};

/** The display name of a plan id, for sentences like "That needs the Companion plan". */
export function planName(id: string): string {
  return id.charAt(0).toUpperCase() + id.slice(1);
}

/** "about 3 hours", "about 20 minutes": when something frees up, in words a person can act on. */
export function describeWait(seconds: number): string {
  if (seconds < 90) return "a minute";
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `about ${minutes} minutes`;
  const hours = Math.round(minutes / 60);
  return hours === 1 ? "about an hour" : `about ${hours} hours`;
}

const CSRF_COOKIE = "csrf_token";
const CSRF_HEADER = "X-CSRF-Token";
const SAFE_METHODS = new Set(["GET", "HEAD", "OPTIONS"]);

/** Paths where a 401 means "wrong credentials" or "already signed out", never "refresh and retry". */
const NO_REFRESH_PATHS = ["/api/auth/login", "/api/auth/register", "/api/auth/refresh", "/api/auth/logout"];

function readCookie(name: string): string | undefined {
  const match = document.cookie.split("; ").find((entry) => entry.startsWith(`${name}=`));
  return match ? decodeURIComponent(match.slice(name.length + 1)) : undefined;
}

function withCsrf(init: RequestInit): RequestInit {
  const method = (init.method ?? "GET").toUpperCase();
  if (SAFE_METHODS.has(method)) return init;
  const token = readCookie(CSRF_COOKIE);
  if (!token) return init;
  const headers = new Headers(init.headers);
  headers.set(CSRF_HEADER, token);
  return { ...init, headers };
}

/**
 * At most one refresh runs at a time.
 *
 * Not an optimisation: the backend treats a refresh token being presented twice
 * as theft and ends the session. Two requests that both see a 401 must share a
 * single refresh call, or a page that fires several requests at once would sign
 * the user out.
 */
let refreshInFlight: Promise<boolean> | null = null;

/** Ask the backend for a new token pair. Resolves `true` if the session was renewed. */
export function refreshSession(): Promise<boolean> {
  refreshInFlight ??= (async () => {
    try {
      const response = await fetch(
        `${API_BASE_URL}/api/auth/refresh`,
        withCsrf({ method: "POST", credentials: "include" }),
      );
      return response.ok;
    } catch {
      return false;
    } finally {
      refreshInFlight = null;
    }
  })();
  return refreshInFlight;
}

/**
 * `fetch` against the backend with cookies, CSRF and one automatic session refresh.
 *
 * @param path - Path beginning with `/api/...`.
 * @param init - Standard fetch options.
 * @returns The response. A failed refresh returns the original 401; other
 *   statuses are returned as-is for the caller to interpret.
 */
export async function apiFetch(path: string, init: RequestInit = {}): Promise<Response> {
  const send = (): Promise<Response> =>
    fetch(`${API_BASE_URL}${path}`, { ...withCsrf(init), credentials: "include" });

  const response = await send();
  if (response.status !== 401 || NO_REFRESH_PATHS.includes(path)) return response;
  return (await refreshSession()) ? send() : response;
}

/** Throw an `ApiError` carrying the backend's `detail` message unless the response succeeded. */
export async function ensureOk(response: Response, fallback: string): Promise<Response> {
  if (response.ok) return response;
  let message = `${fallback} (${response.status})`;
  let code: string | null = null;
  try {
    const body = (await response.json()) as { detail?: unknown };
    if (typeof body.detail === "string") {
      message = FRIENDLY_CODES[body.detail] ?? body.detail;
      code = body.detail;
      const retryAfter = Number(response.headers.get("Retry-After"));
      const needed = response.headers.get("X-Required-Tier");
      if (code === "upgrade_required" && needed) {
        message = `That needs the ${planName(needed)} plan. Open "Plan & billing" to upgrade.`;
      }
      if (code === "usage_limit_reached" && retryAfter > 0) {
        message += ` More frees up in ${describeWait(retryAfter)}; your usage is shown under You.`;
      }
    }
  } catch {
    // Non-JSON error body: keep the generic message.
  }
  throw new ApiError(response.status, message, code);
}
