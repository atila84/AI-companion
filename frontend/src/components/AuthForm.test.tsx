import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { AuthForm } from "./AuthForm";

vi.mock("../api/authClient");
vi.mock("../api/safetyClient", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../api/safetyClient")>()),
  getDisclosures: vi.fn(),
}));
import * as safety from "../api/safetyClient";

describe("AuthForm", () => {
  beforeEach(() => {
    vi.mocked(safety.getDisclosures).mockRejectedValue(new Error("offline")); // the built-in copy must be enough
  });

  it("tells people creating an account that this is an AI and may not suit some minors", async () => {
    render(<AuthForm onSignedIn={vi.fn()} onContinueAnonymously={vi.fn()} />);

    expect(screen.queryByText(/not suitable for some minors/)).not.toBeInTheDocument(); // sign-in: not needed

    await userEvent.click(screen.getByRole("button", { name: "Need an account? Create one" }));

    expect(screen.getByText("You are chatting with an AI, not a person.")).toBeInTheDocument();
    expect(screen.getByText(/may not be suitable for some minors/)).toBeInTheDocument();
  });
});
