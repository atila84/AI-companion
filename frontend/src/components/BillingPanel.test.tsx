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
  tier: "free",
  subscription: null,
  plans: PLANS,
  ...over,
});

beforeEach(() => {
  vi.mocked(client.getBilling).mockResolvedValue(status());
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
});
