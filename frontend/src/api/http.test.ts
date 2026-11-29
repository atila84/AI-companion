import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { API_BASE_URL, apiFetch, describeWait, ensureOk, ApiError } from "./http";

const json = (status: number, body: unknown = {}): Response =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

let calls: { url: string; method: string; csrf: string | null }[];

function mockFetch(handler: (url: string, n: number) => Response | Promise<Response>): void {
  calls = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init: RequestInit = {}) => {
      calls.push({ url, method: init.method ?? "GET", csrf: new Headers(init.headers).get("X-CSRF-Token") });
      return handler(url, calls.length);
    }),
  );
}

beforeEach(() => {
  document.cookie = "csrf_token=tok123";
});

afterEach(() => {
  vi.unstubAllGlobals();
  document.cookie = "csrf_token=; max-age=0";
});

describe("apiFetch", () => {
  it("sends the CSRF header on state-changing requests only", async () => {
    mockFetch(() => json(200));

    await apiFetch("/api/x", { method: "POST" });
    await apiFetch("/api/x");

    expect(calls.map((c) => c.csrf)).toEqual(["tok123", null]);
  });

  it("refreshes an expired session once and retries the request", async () => {
    mockFetch((url, n) => (url.endsWith("/api/auth/refresh") ? json(200) : n === 1 ? json(401) : json(200, { ok: true })));

    const response = await apiFetch("/api/sessions");

    expect(response.status).toBe(200);
    expect(calls.map((c) => c.url.replace(API_BASE_URL, ""))).toEqual(["/api/sessions", "/api/auth/refresh", "/api/sessions"]);
  });

  it("shares ONE refresh between concurrent 401s (the backend treats a reused refresh token as theft)", async () => {
    let refreshes = 0;
    const attempts = new Map<string, number>();
    mockFetch(async (url) => {
      if (url.endsWith("/api/auth/refresh")) {
        refreshes += 1;
        await new Promise((resolve) => setTimeout(resolve, 10));
        return json(200);
      }
      const seen = (attempts.get(url) ?? 0) + 1;
      attempts.set(url, seen);
      return seen === 1 ? json(401) : json(200);
    });

    const results = await Promise.all([apiFetch("/api/a"), apiFetch("/api/b"), apiFetch("/api/c")]);

    expect(refreshes).toBe(1);
    expect(results.map((r) => r.status)).toEqual([200, 200, 200]);
  });

  it("returns the original 401 when the refresh fails, without retrying", async () => {
    mockFetch((url) => json(401, { detail: url }));

    const response = await apiFetch("/api/sessions");

    expect(response.status).toBe(401);
    expect(calls.filter((c) => c.url.endsWith("/api/sessions"))).toHaveLength(1);
  });

  it.each(["/api/auth/login", "/api/auth/register", "/api/auth/refresh", "/api/auth/logout"])(
    "never tries to refresh after a 401 from %s",
    async (path) => {
      mockFetch(() => json(401));

      const response = await apiFetch(path, { method: "POST" });

      expect(response.status).toBe(401);
      expect(calls).toHaveLength(1);
    },
  );

  it("allows a new refresh after the previous one finished", async () => {
    let refreshes = 0;
    const attempts = new Map<string, number>();
    mockFetch((url) => {
      if (url.endsWith("/api/auth/refresh")) {
        refreshes += 1;
        return json(200);
      }
      const seen = (attempts.get(url) ?? 0) + 1;
      attempts.set(url, seen);
      return seen % 2 === 1 ? json(401) : json(200);
    });

    await apiFetch("/api/a");
    await apiFetch("/api/b");

    expect(refreshes).toBe(2);
  });
});

describe("ensureOk", () => {
  it("passes a successful response through", async () => {
    const ok = json(200);
    expect(await ensureOk(ok, "x")).toBe(ok);
  });

  it("throws an ApiError carrying the backend's detail", async () => {
    const error = await ensureOk(json(409, { detail: "Email already registered" }), "Could not register").catch((e) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status: 409, message: "Email already registered" });
  });

  it("turns a known backend code into a sentence a person can act on, keeping the code for the UI", async () => {
    const error = await ensureOk(json(403, { detail: "age_verification_required" }), "Chat request failed").catch((e) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect(error.code).toBe("age_verification_required");
    expect(error.message).toMatch(/verified adults \(18\+\)/);
  });

  it("falls back to a generic message for a non-JSON error body", async () => {
    const error = await ensureOk(new Response("<html>", { status: 502 }), "Could not load").catch((e) => e);
    expect(error.message).toBe("Could not load (502)");
  });
});

describe("usage limits", () => {
  it("tells the user when more frees up and where to look", async () => {
    const limited = new Response(JSON.stringify({ detail: "usage_limit_reached" }), {
      status: 429,
      headers: { "Content-Type": "application/json", "Retry-After": "10800" },
    });

    const error = await ensureOk(limited, "Chat request failed").catch((e) => e);

    expect(error.code).toBe("usage_limit_reached");
    expect(error.message).toMatch(/usage limit/);
    expect(error.message).toMatch(/about 3 hours/);
    expect(error.message).toMatch(/sidebar/);
  });

  it("still says something useful when there is no Retry-After", async () => {
    const limited = new Response(JSON.stringify({ detail: "usage_limit_reached" }), { status: 429 });

    const error = await ensureOk(limited, "x").catch((e) => e);

    expect(error.message).toBe("You have reached your usage limit for now.");
  });

  it.each([
    [30, "a minute"],
    [600, "about 10 minutes"],
    [3600, "about an hour"],
    [7200, "about 2 hours"],
  ])("describes a wait of %i seconds as %s", (seconds, words) => {
    expect(describeWait(seconds)).toBe(words);
  });
});

describe("upgrade required", () => {
  it("names the plan that is needed and where to upgrade", async () => {
    const refused = new Response(JSON.stringify({ detail: "upgrade_required" }), {
      status: 403,
      headers: { "Content-Type": "application/json", "X-Required-Tier": "intimate" },
    });

    const error = await ensureOk(refused, "Chat request failed").catch((e) => e);

    expect(error.code).toBe("upgrade_required");
    expect(error.message).toBe('That needs the Intimate plan. Open "Plan & billing" in the sidebar to upgrade.');
  });

  it("still says something useful without the header", async () => {
    const refused = new Response(JSON.stringify({ detail: "upgrade_required" }), { status: 403 });

    expect((await ensureOk(refused, "x").catch((e) => e)).message).toBe("That is part of a paid plan.");
  });
});
