import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { BillingStatus } from "../api/billingClient";
import { BillingPanel, formatPrice } from "./BillingPanel";

vi.mock("../api/billingClient");
import * as client from "../api/billingClient";

const PLANS = [
  { id: "companion", name: "Companion", price_cents: 900, currency: "USD", period_days: 30, features: ["media", "persona_authoring"] },
  { id: "intimate", name: "Intimate", price_cents: 1900, currency: "USD", period_days: 30, features: ["media", "persona_authoring", "uncensored", "video"] },
];

const status = (over: Partial<BillingStatus> = {}): BillingStatus => ({
  available: true,
  descriptor: "AICOMPANION*MEMBERSHIP",
  tier: "free",
  subscription: null,
  plans: PLANS,
  ...over,
});

const SUBSCRIBED = status({
  tier: "intimate",
  subscription: { plan: "intimate", status: "active", renews_at: "2026-07-01T12:00:00Z", cancel_at_period_end: false },
});

beforeEach(() => {
  vi.mocked(client.getBilling).mockResolvedValue(status());
  vi.mocked(client.listInvoices).mockResolvedValue([]);
});

describe("BillingPanel", () => {
  it("shows the free plan, both paid plans with prices, and what each unlocks", async () => {
    render(<BillingPanel onClose={vi.fn()} />);

    expect(await screen.findByText("Free")).toBeInTheDocument();
    expect(screen.getByText("$9.00 / month")).toBeInTheDocument();
    expect(screen.getByText("$19.00 / month")).toBeInTheDocument();
    const intimate = screen.getByText("Intimate").closest("li") as HTMLElement;
    expect(within(intimate).getByText("Video generation")).toBeInTheDocument();
    expect(within(intimate).getByText(/18\+ tier \(needs age verification\)/)).toBeInTheDocument();
    const companion = screen.getByText("Companion", { selector: ".persona-name" }).closest("li") as HTMLElement;
    expect(within(companion).queryByText("Video generation")).not.toBeInTheDocument();
  });

  it("subscribes and then shows the new plan as current", async () => {
    vi.mocked(client.startCheckout).mockResolvedValue({ status: "active", redirect_url: null });
    render(<BillingPanel onClose={vi.fn()} />);

    vi.mocked(client.getBilling).mockResolvedValue(
      status({ tier: "companion", subscription: { plan: "companion", status: "active", renews_at: "2026-07-01T00:00:00Z", cancel_at_period_end: false } }),
    );
    await userEvent.click(await screen.findByRole("button", { name: "Subscribe to Companion" }));

    await waitFor(() => expect(client.startCheckout).toHaveBeenCalledWith("companion"));
    expect(await screen.findByText("Current")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Subscribe to/ })).not.toBeInTheDocument();
  });

  it("sends the user to the processor's page when payment happens there", async () => {
    vi.mocked(client.startCheckout).mockResolvedValue({ status: "pending", redirect_url: "https://pay.example/checkout" });
    const location = { href: "" };
    vi.stubGlobal("location", location);
    render(<BillingPanel onClose={vi.fn()} />);

    await userEvent.click(await screen.findByRole("button", { name: "Subscribe to Intimate" }));

    await waitFor(() => expect(location.href).toBe("https://pay.example/checkout"));
  });

  it("says plainly that subscriptions are unavailable and offers no subscribe buttons", async () => {
    vi.mocked(client.getBilling).mockResolvedValue(status({ available: false }));
    render(<BillingPanel onClose={vi.fn()} />);

    expect(await screen.findByText(/Subscriptions are not available yet/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Subscribe to/ })).not.toBeInTheDocument();
  });

  it("flags a payment problem on a past-due subscription", async () => {
    vi.mocked(client.getBilling).mockResolvedValue(
      status({ subscription: { plan: "intimate", status: "past_due", renews_at: null, cancel_at_period_end: false } }),
    );
    render(<BillingPanel onClose={vi.fn()} />);

    expect(await screen.findByText(/payment problem/)).toBeInTheDocument();
  });

  it("shows the server's reason when subscribing fails", async () => {
    vi.mocked(client.startCheckout).mockRejectedValue(new Error("You already have a subscription."));
    render(<BillingPanel onClose={vi.fn()} />);

    await userEvent.click(await screen.findByRole("button", { name: "Subscribe to Companion" }));

    expect(await screen.findByText("You already have a subscription.")).toBeInTheDocument();
  });

  it("formats prices and periods", () => {
    expect(formatPrice(PLANS[0])).toBe("$9.00 / month");
    expect(formatPrice({ ...PLANS[0], period_days: 365, price_cents: 8900 })).toBe("$89.00 / 365 days");
  });

  it("puts Cancel subscription on screen as soon as the page opens: one click away, nothing hidden", async () => {
    vi.mocked(client.getBilling).mockResolvedValue(SUBSCRIBED);
    render(<BillingPanel onClose={vi.fn()} />);

    expect(await screen.findByRole("button", { name: "Cancel subscription" })).toBeVisible();
    expect(screen.getByText(/keep your plan until the end of the period you paid for/)).toBeInTheDocument();
  });

  it("cancels in a single click, with no confirmation step, and then says what happens", async () => {
    vi.mocked(client.getBilling).mockResolvedValue(SUBSCRIBED);
    vi.mocked(client.cancelSubscription).mockResolvedValue({
      ...SUBSCRIBED,
      subscription: { plan: "intimate", status: "active", renews_at: "2026-07-01T12:00:00Z", cancel_at_period_end: true },
    });
    const confirm = vi.fn(() => true);
    vi.stubGlobal("confirm", confirm);
    render(<BillingPanel onClose={vi.fn()} />);

    await userEvent.click(await screen.findByRole("button", { name: "Cancel subscription" }));

    await waitFor(() => expect(client.cancelSubscription).toHaveBeenCalledOnce());
    expect(confirm).not.toHaveBeenCalled();
    expect(await screen.findByText(/Your subscription is cancelled\. You keep the Intimate plan until/)).toBeInTheDocument();
    expect(screen.getByText(/you will not be charged again/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Cancel subscription" })).not.toBeInTheDocument();
  });

  it("lets a cancelled subscription be resumed", async () => {
    const cancelled = {
      ...SUBSCRIBED,
      subscription: { plan: "intimate", status: "active" as const, renews_at: "2026-07-01T12:00:00Z", cancel_at_period_end: true },
    };
    vi.mocked(client.getBilling).mockResolvedValue(cancelled);
    vi.mocked(client.resumeSubscription).mockResolvedValue(SUBSCRIBED);
    render(<BillingPanel onClose={vi.fn()} />);

    await userEvent.click(await screen.findByRole("button", { name: "Keep my subscription" }));

    expect(await screen.findByRole("button", { name: "Cancel subscription" })).toBeInTheDocument();
  });

  it("shows the server's reason if cancelling fails, and the button stays so the user can try again", async () => {
    vi.mocked(client.getBilling).mockResolvedValue(SUBSCRIBED);
    vi.mocked(client.cancelSubscription).mockRejectedValue(new Error("Could not cancel the subscription (500)"));
    render(<BillingPanel onClose={vi.fn()} />);

    await userEvent.click(await screen.findByRole("button", { name: "Cancel subscription" }));

    expect(await screen.findByText("Could not cancel the subscription (500)")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Cancel subscription" })).toBeEnabled();
  });

  it("shows no cancel button to someone with nothing to cancel", async () => {
    render(<BillingPanel onClose={vi.fn()} />);

    await screen.findByText("Free");
    expect(screen.queryByRole("button", { name: /Cancel subscription/ })).not.toBeInTheDocument();
  });

  it("tells the user exactly how charges will appear on their statement and that a receipt is emailed", async () => {
    render(<BillingPanel onClose={vi.fn()} />);

    expect(await screen.findByText("AICOMPANION*MEMBERSHIP")).toBeInTheDocument();
    expect(screen.getByText(/We email a receipt for every charge/)).toBeInTheDocument();
  });

  it("lists past charges in a billing history", async () => {
    vi.mocked(client.getBilling).mockResolvedValue(SUBSCRIBED);
    vi.mocked(client.listInvoices).mockResolvedValue([
      { id: "i1", plan: "intimate", amount_cents: 1900, currency: "USD", descriptor: "AICOMPANION*MEMBERSHIP", status: "paid", created_at: "2026-06-01T12:00:00Z" },
    ]);
    render(<BillingPanel onClose={vi.fn()} />);

    expect(await screen.findByRole("heading", { name: "Billing history" })).toBeInTheDocument();
    expect(screen.getByText("$19.00")).toBeInTheDocument();
    expect(screen.getByText("paid")).toBeInTheDocument();
  });

  it("still works if the history cannot be loaded", async () => {
    vi.mocked(client.listInvoices).mockRejectedValue(new Error("down"));
    render(<BillingPanel onClose={vi.fn()} />);

    expect(await screen.findByText("Free")).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Billing history" })).not.toBeInTheDocument();
  });
});
