import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { MemoryFact } from "../types/chat";
import { LOOK_AFTER_MS, MemoryMoments } from "./MemoryMoments";

vi.mock("../api/memoryClient");
import * as memory from "../api/memoryClient";

const fact = (id: string, value: string, session = "s1"): MemoryFact => ({
  id, category: "other", key: "sister_name", value, pinned: false, user_edited: false, source: { id: session, title: "t" }, updated_at: "",
});

const view = (turns: number, sessionId = "s1"): React.JSX.Element => (
  <MemoryMoments companionId="c1" companionName="Mara" sessionId={sessionId} turns={turns} />
);
const pass = (ms: number): Promise<void> => act(async () => void (await vi.advanceTimersByTimeAsync(ms)));

beforeEach(() => {
  vi.resetAllMocks();
  vi.useFakeTimers();
  vi.mocked(memory.getMemoryEnabled).mockResolvedValue(true);
  vi.mocked(memory.listFacts).mockResolvedValue([fact("old", "Berlin")]);
});
afterEach(() => vi.useRealTimers());

async function learn(...after: MemoryFact[]): Promise<ReturnType<typeof render>> {
  const page = render(view(0));
  await pass(0);
  vi.mocked(memory.listFacts).mockResolvedValue([fact("old", "Berlin"), ...after]);
  page.rerender(view(1));
  await pass(LOOK_AFTER_MS[0]);
  return page;
}

describe("MemoryMoments", () => {
  it("shows only what is new in this chat", async () => {
    await learn(fact("a", "Anna"), fact("b", "Elsewhere", "other-chat"));
    expect(screen.getByRole("status")).toHaveTextContent("Mara will remember: sister name, Anna");
    expect(screen.queryByText("Berlin")).not.toBeInTheDocument();
    expect(screen.queryByText("Elsewhere")).not.toBeInTheDocument();
    expect(vi.mocked(memory.listFacts).mock.calls.every(([id]) => id === "c1")).toBe(true);
  });

  it("keeps looking for a slow model, then stops", async () => {
    const page = await learn();
    expect(page.container).toBeEmptyDOMElement();
    vi.mocked(memory.listFacts).mockResolvedValue([fact("a", "Anna")]);
    await pass(LOOK_AFTER_MS[3]);
    expect(screen.getByText("Anna")).toBeInTheDocument();
    const calls = vi.mocked(memory.listFacts).mock.calls.length;
    await pass(120_000);
    expect(vi.mocked(memory.listFacts).mock.calls.length).toBe(calls);
  });

  it("shows a corrected value as news", async () => {
    await learn(fact("old", "Munich"));
    expect(screen.getByText("Munich")).toBeInTheDocument();
  });

  it("shows nothing while memory is paused, and asks for nothing before a reply", async () => {
    vi.mocked(memory.getMemoryEnabled).mockResolvedValue(false);
    const page = await learn(fact("a", "Anna"));
    expect(page.container).toBeEmptyDOMElement();
    expect(memory.listFacts).toHaveBeenCalledTimes(1);
  });

  it("shows nothing when what was known before could not be read", async () => {
    vi.mocked(memory.listFacts).mockRejectedValueOnce(new Error("offline"));
    const page = await learn(fact("a", "Anna"));
    expect(page.container).toBeEmptyDOMElement();
    expect(memory.getMemoryEnabled).not.toHaveBeenCalled(); // nothing to compare with, so nothing to look for
  });

  it("can be forgotten on the spot", async () => {
    vi.mocked(memory.deleteFact).mockResolvedValue();
    const page = await learn(fact("a", "Anna"));
    fireEvent.click(screen.getByRole("button", { name: "Forget" }));
    await pass(0);
    expect(memory.deleteFact).toHaveBeenCalledWith("a", "c1");
    expect(page.container).toBeEmptyDOMElement();
  });

  it("can be corrected on the spot, and the correction is not announced again", async () => {
    vi.mocked(memory.updateFact).mockResolvedValue(fact("a", "Hannah"));
    await learn(fact("a", "Anna"));
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    fireEvent.change(screen.getByLabelText("Memory"), { target: { value: "Hannah" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await pass(0);
    expect(memory.updateFact).toHaveBeenCalledWith("a", "Hannah", "c1");
    vi.mocked(memory.listFacts).mockResolvedValue([fact("a", "Hannah")]);
    await pass(LOOK_AFTER_MS[3]);
    expect(screen.getAllByText("Hannah")).toHaveLength(1);
  });

  it("says so when forgetting failed, and keeps showing it", async () => {
    vi.mocked(memory.deleteFact).mockRejectedValue(new Error("offline"));
    await learn(fact("a", "Anna"));
    fireEvent.click(screen.getByRole("button", { name: "Forget" }));
    await pass(0);
    expect(screen.getByText("offline")).toBeInTheDocument();
    expect(screen.getByText("Anna")).toBeInTheDocument();
  });

  it("starts fresh in another chat", async () => {
    const page = await learn(fact("a", "Anna"));
    page.rerender(view(0, "s2"));
    await pass(0);
    expect(page.container).toBeEmptyDOMElement();
  });
});
