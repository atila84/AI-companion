import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { AuthForm } from "./AuthForm";

vi.mock("../api/authClient");
import * as auth from "../api/authClient";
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

  it("offers a way back in for someone who forgot their password", async () => {
    render(<AuthForm onSignedIn={vi.fn()} onContinueAnonymously={vi.fn()} />);

    await userEvent.click(screen.getByRole("button", { name: "Forgot password?" }));

    expect(screen.getByRole("heading", { name: "Reset your password" })).toBeInTheDocument();
    expect(screen.queryByLabelText("Password")).not.toBeInTheDocument();
  });

  it("gives the same answer whether or not the address has an account", async () => {
    vi.mocked(auth.requestPasswordReset).mockResolvedValue(undefined);
    render(<AuthForm onSignedIn={vi.fn()} onContinueAnonymously={vi.fn()} />);

    await userEvent.click(screen.getByRole("button", { name: "Forgot password?" }));
    await userEvent.type(screen.getByLabelText("Email"), "anyone@example.com");
    await userEvent.click(screen.getByRole("button", { name: "Send me a link" }));

    const message = await screen.findByRole("status");
    expect(message).toHaveTextContent("If that address has an account, we have sent it a link");
    expect(auth.requestPasswordReset).toHaveBeenCalledWith("anyone@example.com");
  });

  it("can go back to signing in", async () => {
    render(<AuthForm onSignedIn={vi.fn()} onContinueAnonymously={vi.fn()} />);
    await userEvent.click(screen.getByRole("button", { name: "Forgot password?" }));

    await userEvent.click(screen.getByRole("button", { name: "Back to sign in" }));

    expect(screen.getByRole("heading", { name: "Sign in" })).toBeInTheDocument();
  });

  it("does not show Forgot password on the sign-up form", async () => {
    render(<AuthForm onSignedIn={vi.fn()} onContinueAnonymously={vi.fn()} />);
    await userEvent.click(screen.getByRole("button", { name: "Need an account? Create one" }));

    expect(screen.queryByRole("button", { name: "Forgot password?" })).not.toBeInTheDocument();
  });
});
