import { render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { UsageSnapshot } from "../api/usageClient";
import { UsageMeter } from "./UsageMeter";

vi.mock("../api/usageClient");
import * as client from "../api/usageClient";

const snapshot = (over: Partial<UsageSnapshot> = {}): UsageSnapshot => ({
  tier: "free",
  window_hours: 24,
  messages: { used: 12, limit: 200 },
  images: { used: 1, limit: 10 },
  videos: { used: 0, limit: 2 },
  budget_used_percent: 25,
  resets_in_seconds: 7200,
  ...over,
});

beforeEach(() => {
  vi.mocked(client.getUsage).mockResolvedValue(snapshot());
});

describe("UsageMeter", () => {
  it("shows what has been used against each limit", async () => {
    render(<UsageMeter refreshKey="a" />);

    expect(await screen.findByText("12 / 200")).toBeInTheDocument();
    expect(screen.getByText("1 / 10")).toBeInTheDocument();
    expect(screen.getByText("0 / 2")).toBeInTheDocument();
    expect(screen.getByRole("progressbar", { name: "Fair-use budget" })).toHaveAttribute("aria-valuenow", "25");
  });

  it("hides resources that are unlimited, and the budget when the tier has none", async () => {
    vi.mocked(client.getUsage).mockResolvedValue(
      snapshot({ messages: { used: 500, limit: null }, budget_used_percent: null }),
    );
    render(<UsageMeter refreshKey="a" />);

    await screen.findByText("1 / 10");
    expect(screen.queryByText("Messages")).not.toBeInTheDocument();
    expect(screen.queryByRole("progressbar")).not.toBeInTheDocument();
  });

  it("warns when close to a limit and says when more frees up", async () => {
    vi.mocked(client.getUsage).mockResolvedValue(snapshot({ messages: { used: 170, limit: 200 }, budget_used_percent: 85 }));
    render(<UsageMeter refreshKey="a" />);

    expect(await screen.findByText(/More frees up in about 2 hours/)).toBeInTheDocument();
    expect(screen.getByText("170 / 200").closest("li")).toHaveClass("usage-row--near");
  });

  it("says nothing about timing while there is plenty left", async () => {
    render(<UsageMeter refreshKey="a" />);

    await screen.findByText("12 / 200");
    expect(screen.queryByText(/More frees up/)).not.toBeInTheDocument();
  });

  it("reads again when told something changed", async () => {
    const { rerender } = render(<UsageMeter refreshKey="a" />);
    await screen.findByText("12 / 200");
    vi.mocked(client.getUsage).mockResolvedValue(snapshot({ messages: { used: 13, limit: 200 } }));

    rerender(<UsageMeter refreshKey="b" />);

    expect(await screen.findByText("13 / 200")).toBeInTheDocument();
  });

  it("shows nothing at all, rather than an error, if usage cannot be loaded", async () => {
    vi.mocked(client.getUsage).mockRejectedValue(new Error("down"));
    const { container } = render(<UsageMeter refreshKey="a" />);

    await waitFor(() => expect(client.getUsage).toHaveBeenCalled());
    expect(container).toBeEmptyDOMElement();
  });
});
