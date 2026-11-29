import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { SafetyProtocol } from "./SafetyProtocol";

vi.mock("../api/safetyClient", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../api/safetyClient")>()),
  getCrisisProtocol: vi.fn(),
  getDisclosures: vi.fn(),
}));
import * as safety from "../api/safetyClient";

const MARKDOWN = [
  "# Crisis support and safety protocol",
  "",
  "*Version 1.0*",
  "",
  "## What happens",
  "",
  "| Level | What you see |",
  "|---|---|",
  "| Passive | A message with the resources |",
  "| Active | **Leads with** the emergency line |",
  "",
  "- Call or text 988",
  "- Text HOME to 741741",
].join("\n");

beforeEach(() => {
  vi.mocked(safety.getDisclosures).mockResolvedValue({
    ai_notice: "You are chatting with an AI, not a person.",
    suitability_notice: "AI companions may not be suitable for some minors.",
    markdown: "# About\n\n## You are talking to an AI\n\nIt is software.",
  });
  vi.mocked(safety.getCrisisProtocol).mockResolvedValue({ title: "Crisis support and safety protocol", markdown: MARKDOWN });
});

describe("SafetyProtocol", () => {
  it("renders the published protocol: headings, a table, bullets and emphasis", async () => {
    render(<SafetyProtocol onClose={vi.fn()} />);

    expect(await screen.findByRole("heading", { name: "What happens" })).toBeInTheDocument();
    expect(screen.getByRole("table")).toHaveTextContent("Passive");
    expect(screen.getByText("Leads with").tagName).toBe("STRONG");
    expect(screen.getByText("Text HOME to 741741").tagName).toBe("LI");
    expect(screen.getByText("Version 1.0").tagName).toBe("EM");
  });

  it("shows the AI and suitability disclosures above the protocol", async () => {
    render(<SafetyProtocol onClose={vi.fn()} />);

    expect(await screen.findByRole("heading", { name: "You are talking to an AI" })).toBeInTheDocument();
    expect(screen.getByText("You are chatting with an AI, not a person.")).toBeInTheDocument();
    expect(screen.getByText(/may not be suitable for some minors/)).toBeInTheDocument();
    expect(await screen.findByRole("heading", { name: "What happens" })).toBeInTheDocument();
  });

  it("still shows the built-in disclosure when the server cannot be reached", async () => {
    vi.mocked(safety.getDisclosures).mockRejectedValue(new Error("down"));
    render(<SafetyProtocol onClose={vi.fn()} />);

    expect(screen.getByText(/You are chatting with an AI, not a person/)).toBeInTheDocument();
    expect(screen.getByText(/may not be suitable for some minors/)).toBeInTheDocument();
  });

  it("always shows the emergency line, even when the protocol cannot be loaded", async () => {
    vi.mocked(safety.getCrisisProtocol).mockRejectedValue(new Error("Could not load the protocol (500)"));
    render(<SafetyProtocol onClose={vi.fn()} />);

    expect(screen.getByText(/call or text 988/i)).toBeInTheDocument();
    expect(await screen.findByText("Could not load the protocol (500)")).toBeInTheDocument();
    expect(screen.getByText(/call or text 988/i)).toBeInTheDocument();
  });

  it("closes", async () => {
    const onClose = vi.fn();
    render(<SafetyProtocol onClose={onClose} />);

    await userEvent.click(await screen.findByRole("button", { name: "Close" }));

    expect(onClose).toHaveBeenCalled();
  });
});
