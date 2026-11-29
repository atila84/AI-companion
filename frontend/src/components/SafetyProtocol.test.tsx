import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { SafetyProtocol } from "./SafetyProtocol";

vi.mock("../api/safetyClient");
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
