import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { MemoryFact } from "../types/chat";
import { MemoryPanel } from "./MemoryPanel";

vi.mock("../api/memoryClient");
import * as client from "../api/memoryClient";

const fact = (over: Partial<MemoryFact> = {}): MemoryFact => ({
  id: crypto.randomUUID(),
  category: "other",
  key: "pet_name",
  value: "Rex",
  pinned: false,
  user_edited: false,
  source: null,
  updated_at: "2026-01-01T00:00:00Z",
  ...over,
});

function setup(facts: MemoryFact[], enabled = true) {
  vi.mocked(client.listFacts).mockResolvedValue(facts);
  vi.mocked(client.getMemoryEnabled).mockResolvedValue(enabled);
  const onOpenSession = vi.fn();
  render(<MemoryPanel onClose={vi.fn()} onOpenSession={onOpenSession} />);
  return { onOpenSession };
}

beforeEach(() => {
  vi.stubGlobal("confirm", vi.fn(() => true));
});

describe("MemoryPanel", () => {
  it("groups facts by category with readable labels, pinned and edited badges, and the source chat", async () => {
    const { onOpenSession } = setup([
      fact({ category: "identity", key: "city", value: "Berlin", pinned: true }),
      fact({ category: "relationship", key: "pet_name", value: "Rex", source: { id: "s1", title: "Dog talk" } }),
      fact({ category: "preference", key: "favourite_colour", value: "teal", user_edited: true }),
    ]);

    expect(await screen.findByText("About you")).toBeInTheDocument();
    expect(screen.getByText("People and pets")).toBeInTheDocument();
    expect(screen.getByText("Likes and preferences")).toBeInTheDocument();
    expect(screen.getByText("Favourite colour")).toBeInTheDocument();
    expect(screen.getByText("Pinned")).toBeInTheDocument();
    expect(screen.getByText("Edited by you")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: /Dog talk/ }));
    expect(onOpenSession).toHaveBeenCalledWith("s1");
  });

  it("explains an empty memory and offers no reset", async () => {
    setup([]);

    expect(await screen.findByText(/Nothing yet/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Forget everything" })).not.toBeInTheDocument();
  });

  it("shows an error when memory cannot be loaded", async () => {
    vi.mocked(client.listFacts).mockRejectedValue(new Error("Could not load memory (500)"));
    vi.mocked(client.getMemoryEnabled).mockResolvedValue(true);
    render(<MemoryPanel onClose={vi.fn()} onOpenSession={vi.fn()} />);

    expect(await screen.findByText("Could not load memory (500)")).toBeInTheDocument();
  });

  it("edits a fact inline and shows the saved value", async () => {
    const original = fact({ key: "city", value: "Berlin" });
    setup([original]);
    vi.mocked(client.updateFact).mockResolvedValue({ ...original, value: "Munich", user_edited: true });

    await userEvent.click(await screen.findByRole("button", { name: "Edit" }));
    const input = screen.getByLabelText("New value for City");
    await userEvent.clear(input);
    await userEvent.type(input, "Munich{Enter}");

    await waitFor(() => expect(client.updateFact).toHaveBeenCalledWith(original.id, "Munich"));
    expect(await screen.findByText("Munich")).toBeInTheDocument();
    expect(screen.getByText("Edited by you")).toBeInTheDocument();
  });

  it("does not call the server when an edit changes nothing or is blank", async () => {
    setup([fact({ key: "city", value: "Berlin" })]);

    await userEvent.click(await screen.findByRole("button", { name: "Edit" }));
    await userEvent.type(screen.getByLabelText("New value for City"), "{Enter}");

    expect(client.updateFact).not.toHaveBeenCalled();
  });

  it("forgets one fact only after the user confirms", async () => {
    const target = fact({ key: "city", value: "Berlin" });
    setup([target, fact({ key: "pet_name", value: "Rex" })]);
    vi.mocked(client.deleteFact).mockResolvedValue(undefined);
    vi.stubGlobal("confirm", vi.fn(() => false));

    const row = (await screen.findByText("Berlin")).closest("li") as HTMLElement;
    await userEvent.click(within(row).getByRole("button", { name: "Forget" }));
    expect(client.deleteFact).not.toHaveBeenCalled();

    vi.stubGlobal("confirm", vi.fn(() => true));
    await userEvent.click(within(row).getByRole("button", { name: "Forget" }));

    await waitFor(() => expect(client.deleteFact).toHaveBeenCalledWith(target.id));
    await waitFor(() => expect(screen.queryByText("Berlin")).not.toBeInTheDocument());
    expect(screen.getByText("Rex")).toBeInTheDocument();
  });

  it("pins a fact", async () => {
    const target = fact({ key: "city", value: "Berlin" });
    setup([target]);
    vi.mocked(client.setPinned).mockResolvedValue({ ...target, pinned: true });

    await userEvent.click(await screen.findByRole("button", { name: "Pin" }));

    await waitFor(() => expect(client.setPinned).toHaveBeenCalledWith(target.id, true));
    expect(await screen.findByRole("button", { name: "Unpin" })).toBeInTheDocument();
  });

  it("wipes everything only after a warning, and then shows the empty state", async () => {
    setup([fact()]);
    vi.mocked(client.resetMemory).mockResolvedValue(undefined);
    const confirm = vi.fn(() => true);
    vi.stubGlobal("confirm", confirm);

    await userEvent.click(await screen.findByRole("button", { name: "Forget everything" }));

    expect(confirm).toHaveBeenCalledWith(expect.stringMatching(/cannot be undone/));
    await waitFor(() => expect(client.resetMemory).toHaveBeenCalled());
    expect(await screen.findByText(/Nothing yet/)).toBeInTheDocument();
  });

  it("does not wipe anything when the user declines", async () => {
    setup([fact()]);
    vi.stubGlobal("confirm", vi.fn(() => false));

    await userEvent.click(await screen.findByRole("button", { name: "Forget everything" }));

    expect(client.resetMemory).not.toHaveBeenCalled();
  });

  it("pauses and resumes memory, and says what paused means", async () => {
    setup([fact()], true);
    vi.mocked(client.setMemoryEnabled).mockResolvedValue(false);

    await userEvent.click(await screen.findByRole("checkbox", { name: /Remember things/ }));

    await waitFor(() => expect(client.setMemoryEnabled).toHaveBeenCalledWith(false));
    expect(await screen.findByText(/paused: nothing new is learned/)).toBeInTheDocument();
  });
});
