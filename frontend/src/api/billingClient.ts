import { apiFetch, ensureOk } from "./http";

export interface Plan {
  id: string;
  name: string;
  price_cents: number;
  currency: string;
  period_days: number;
  features: string[];
}

export interface Subscription {
  plan: string;
  status: "pending" | "active" | "past_due" | "expired";
  renews_at: string | null;
  cancel_at_period_end: boolean;
}

export interface Invoice {
  id: string;
  plan: string;
  amount_cents: number;
  currency: string;
  descriptor: string;
  status: "paid" | "disputed" | "refunded";
  created_at: string;
}

export interface BillingStatus {
  available: boolean;
  /** How charges appear on the card statement. */
  descriptor: string;
  tier: string;
  subscription: Subscription | null;
  plans: Plan[];
}

export interface CheckoutResult {
  status: Subscription["status"];
  redirect_url: string | null;
}

/** The user's plan and subscription, and the plans on offer. */
export async function getBilling(): Promise<BillingStatus> {
  const response = await ensureOk(await apiFetch("/api/billing"), "Could not load billing");
  return (await response.json()) as BillingStatus;
}

/** Subscribe to a plan. Send the user to `redirect_url` when payment happens on the processor's page. */
export async function startCheckout(plan: string): Promise<CheckoutResult> {
  const response = await ensureOk(
    await apiFetch("/api/billing/checkout", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ plan }),
    }),
    "Could not start the subscription",
  );
  return (await response.json()) as CheckoutResult;
}

const POST = { method: "POST" } as const;

/** Cancel renewal. One request, no questions: the plan runs until the end of the paid period. */
export async function cancelSubscription(): Promise<BillingStatus> {
  const response = await ensureOk(await apiFetch("/api/billing/cancel", POST), "Could not cancel the subscription");
  return (await response.json()) as BillingStatus;
}

/** Undo a cancellation made earlier in the same paid period. */
export async function resumeSubscription(): Promise<BillingStatus> {
  const response = await ensureOk(await apiFetch("/api/billing/resume", POST), "Could not resume the subscription");
  return (await response.json()) as BillingStatus;
}

/** Every charge, newest first. */
export async function listInvoices(): Promise<Invoice[]> {
  const response = await ensureOk(await apiFetch("/api/billing/invoices"), "Could not load your billing history");
  return (await response.json()) as Invoice[];
}
