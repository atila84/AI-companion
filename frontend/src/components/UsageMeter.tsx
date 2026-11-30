import { useCallback, useEffect, useState } from "react";
import { getUsage, type Allowance, type UsageSnapshot } from "../api/usageClient";
import { describeWait } from "../api/http";

interface UsageMeterProps {
  /** Change this to re-read usage (it goes up after every reply). */
  refreshKey: unknown;
}

function Row({ label, allowance }: { label: string; allowance: Allowance }): React.JSX.Element | null {
  if (allowance.limit === null) return null; // unlimited: nothing to show
  const near = allowance.used >= allowance.limit * 0.8;
  return (
    <li className={near ? "usage-row usage-row--near" : "usage-row"}>
      <span>{label}</span>
      <span>
        {allowance.used} / {allowance.limit}
      </span>
    </li>
  );
}

/** "Your usage today": how much of the fair-use allowance is left, and when more frees up. */
export function UsageMeter({ refreshKey }: UsageMeterProps): React.JSX.Element | null {
  const [usage, setUsage] = useState<UsageSnapshot | null>(null);

  const load = useCallback((): void => {
    getUsage()
      .then(setUsage)
      .catch(() => undefined); // a usage display must never get in the way of chatting
  }, []);

  useEffect(load, [load, refreshKey]);

  if (usage === null) return null;
  const rows = [
    <Row key="m" label="Messages" allowance={usage.messages} />,
    <Row key="i" label="Images" allowance={usage.images} />,
    <Row key="v" label="Videos" allowance={usage.videos} />,
  ];
  const showBudget = usage.budget_used_percent !== null;
  return (
    <div className="usage-meter" aria-label="Your usage">
      <div className="usage-title">Your usage, last {usage.window_hours} hours</div>
      {usage.tier === "free" && <div className="usage-note">Free, early access: limits may change.</div>}
      <ul className="usage-list">{rows}</ul>
      {showBudget && (
        <div className="usage-budget" role="progressbar" aria-valuenow={Math.min(100, usage.budget_used_percent ?? 0)} aria-valuemin={0} aria-valuemax={100} aria-label="Fair-use budget">
          <div
            className={(usage.budget_used_percent ?? 0) >= 80 ? "usage-bar usage-bar--near" : "usage-bar"}
            style={{ width: `${Math.min(100, usage.budget_used_percent ?? 0)}%` }}
          />
        </div>
      )}
      {usage.resets_in_seconds !== null && (usage.budget_used_percent ?? 0) >= 80 && (
        <div className="usage-reset">More frees up in {describeWait(usage.resets_in_seconds)}.</div>
      )}
    </div>
  );
}
