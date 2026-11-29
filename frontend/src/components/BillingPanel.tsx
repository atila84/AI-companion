import { useCallback, useEffect, useState } from "react";
import {
  cancelSubscription,
  getBilling,
  listInvoices,
  resumeSubscription,
  startCheckout,
  type BillingStatus,
  type Invoice,
  type Plan,
} from "../api/billingClient";

const FEATURE_LABELS: Record<string, string> = {
  media: "Image generation",
  video: "Video generation",
  persona_authoring: "Write your own characters",
  uncensored: "The 18+ tier (needs age verification)",
};

/** "$9.00 / month". */
export function formatPrice(plan: Plan): string {
  const amount = new Intl.NumberFormat("en-US", { style: "currency", currency: plan.currency }).format(plan.price_cents / 100);
  const unit = plan.period_days === 30 ? "month" : `${plan.period_days} days`;
  return `${amount} / ${unit}`;
}

interface BillingPanelProps {
  onClose: () => void;
}

/** Plan and billing: what you are on, what the plans unlock, and how to subscribe. */
export function BillingPanel({ onClose }: BillingPanelProps): React.JSX.Element {
  const [billing, setBilling] = useState<BillingStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [invoices, setInvoices] = useState<Invoice[]>([]);
  const [busy, setBusy] = useState(false);

  const load = useCallback((): void => {
    getBilling()
      .then(setBilling)
      .catch((err: unknown) => setError(err instanceof Error ? err.message : "Could not load billing."));
    listInvoices()
      .then(setInvoices)
      .catch(() => undefined); // history is a convenience: never block the screen on it
  }, []);

  useEffect(load, [load]);

  const subscribe = async (plan: Plan): Promise<void> => {
    setError(null);
    setBusy(true);
    try {
      const result = await startCheckout(plan.id);
      if (result.redirect_url) {
        window.location.href = result.redirect_url; // payment happens on the processor's page
        return;
      }
      load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Something went wrong.");
    } finally {
      setBusy(false);
    }
  };

  /** Cancel and resume are single requests that change nothing about access until the period ends. */
  const change = async (action: () => Promise<BillingStatus>): Promise<void> => {
    setError(null);
    setBusy(true);
    try {
      setBilling(await action());
    } catch (err) {
      setError(err instanceof Error ? err.message : "Something went wrong.");
    } finally {
      setBusy(false);
    }
  };

  const current = billing?.subscription ?? null;
  const endsOn = current?.renews_at ? new Date(current.renews_at).toLocaleDateString(undefined, { dateStyle: "long" }) : null;

  return (
    <section className="memory-panel" aria-label="Plan and billing">
      <header className="memory-header">
        <h2>Plan &amp; billing</h2>
        <button className="link-button" onClick={onClose}>
          Back to chat
        </button>
      </header>
      {error && <div className="chat-error">{error}</div>}
      {billing === null && !error && <p className="auth-hint">Loading…</p>}
      {billing !== null && (
        <>
          <p className="billing-current">
            Your plan: <strong>{current ? billing.plans.find((p) => p.id === current.plan)?.name ?? current.plan : "Free"}</strong>
            {current?.status === "past_due" && " (payment problem: please check your payment method)"}
          </p>
          {current !== null && (
            <div className="billing-manage">
              {current.cancel_at_period_end ? (
                <>
                  <p>
                    Your subscription is cancelled. You keep the {billing.plans.find((p) => p.id === current.plan)?.name} plan
                    {endsOn ? ` until ${endsOn}` : " until the end of the period you paid for"}, and you will not be charged again.
                  </p>
                  <button disabled={busy} onClick={() => void change(resumeSubscription)}>
                    Keep my subscription
                  </button>
                </>
              ) : (
                <>
                  <p>
                    {endsOn ? `Renews on ${endsOn}. ` : ""}You can cancel any time; you keep your plan until the end of the period you paid for.
                  </p>
                  <button className="billing-cancel" disabled={busy} onClick={() => void change(cancelSubscription)}>
                    Cancel subscription
                  </button>
                </>
              )}
            </div>
          )}
          {!billing.available && (
            <p className="auth-hint">Subscriptions are not available yet. Everything that is free stays free.</p>
          )}
          <ul className="persona-list">
            {billing.plans.map((plan) => {
              const isCurrent = current?.plan === plan.id;
              return (
                <li key={plan.id} className={isCurrent ? "persona persona--current" : "persona"}>
                  <div className="persona-card plan-card">
                    <span className="persona-name">
                      {plan.name}
                      {isCurrent && <span className="memory-badge">Current</span>}
                    </span>
                    <span className="plan-price">{formatPrice(plan)}</span>
                    <ul className="plan-features">
                      <li>Unlimited text chat</li>
                      {plan.features.map((feature) => (
                        <li key={feature}>{FEATURE_LABELS[feature] ?? feature}</li>
                      ))}
                    </ul>
                    {billing.available && current === null && (
                      <button disabled={busy} onClick={() => void subscribe(plan)}>
                        Subscribe to {plan.name}
                      </button>
                    )}
                  </div>
                </li>
              );
            })}
          </ul>
          <p className="auth-hint">
            Charges appear on your statement as <strong>{billing.descriptor}</strong>. We email a receipt for every charge.
          </p>
          {invoices.length > 0 && (
            <>
              <h3 className="companion-heading">Billing history</h3>
              <table className="protocol-table">
                <thead>
                  <tr>
                    <th>Date</th>
                    <th>Plan</th>
                    <th>Amount</th>
                    <th>Status</th>
                  </tr>
                </thead>
                <tbody>
                  {invoices.map((invoice) => (
                    <tr key={invoice.id}>
                      <td>{new Date(invoice.created_at).toLocaleDateString()}</td>
                      <td>{invoice.plan}</td>
                      <td>{new Intl.NumberFormat("en-US", { style: "currency", currency: invoice.currency }).format(invoice.amount_cents / 100)}</td>
                      <td>{invoice.status}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </>
          )}
          <p className="auth-hint">
            Free includes companionship and roleplay chat with daily limits. Prices are in {billing.plans[0]?.currency ?? "USD"}.
          </p>
        </>
      )}
    </section>
  );
}
