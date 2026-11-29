import { apiFetch, ensureOk } from "./http";

export interface Allowance {
  used: number;
  limit: number | null;
}

/** The signed-in user's own usage against their tier's fair-use limits. Counts only: no dollar amounts. */
export interface UsageSnapshot {
  tier: string;
  window_hours: number;
  messages: Allowance;
  images: Allowance;
  videos: Allowance;
  budget_used_percent: number | null;
  resets_in_seconds: number | null;
}

/** How much of today's allowance has been used. */
export async function getUsage(): Promise<UsageSnapshot> {
  const response = await ensureOk(await apiFetch("/api/usage"), "Could not load your usage");
  return (await response.json()) as UsageSnapshot;
}
