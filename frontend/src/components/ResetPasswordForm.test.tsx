import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ApiError } from "../api/http";
import { ResetPasswordForm } from "./ResetPasswordForm";

vi.mock("../api/authClient", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../api/authClient")>()),
  resetPassword: vi.fn(),
}));
import * as auth from "../api/authClient";

async function fill(first: string, second: string): Promise<void> {
  await userEvent.type(screen.getByLabelText("New password", { exact: true }), first);
  await userEvent.type(screen.getByLabelText("New password again"), second);
  await userEvent.click(screen.getByRole("button", { name: "Change password" }));
}

describe("ResetPasswordForm", () => {
  it("sends the token and the new password, then tells the app it worked", async () => {
    vi.mocked(auth.resetPassword).mockResolvedValue(undefined);
    const onDone = vi.fn();
    render(<ResetPasswordForm token="tok-123" onDone={onDone} onCancel={vi.fn()} />);

    await fill("a brand new passphrase", "a brand new passphrase");

    await waitFor(() => expect(auth.resetPassword).toHaveBeenCalledWith("tok-123", "a brand new passphrase"));
    expect(onDone).toHaveBeenCalledOnce();
  });

  it("checks the two passwords match before bothering the server", async () => {
    render(<ResetPasswordForm token="tok-123" onDone={vi.fn()} onCancel={vi.fn()} />);

    await fill("a brand new passphrase", "a different passphrase");

    expect(await screen.findByText("The two passwords do not match.")).toBeInTheDocument();
    expect(auth.resetPassword).not.toHaveBeenCalled();
  });

  it("explains an expired or used link in plain words and stays usable", async () => {
    vi.mocked(auth.resetPassword).mockRejectedValue(new ApiError(400, "That link has expired or was already used. Ask for a new one."));
    const onDone = vi.fn();
    render(<ResetPasswordForm token="old" onDone={onDone} onCancel={vi.fn()} />);

    await fill("a brand new passphrase", "a brand new passphrase");

    expect(await screen.findByText(/expired or was already used/)).toBeInTheDocument();
    expect(onDone).not.toHaveBeenCalled();
  });

  it("warns that every device will be signed out", () => {
    render(<ResetPasswordForm token="t" onDone={vi.fn()} onCancel={vi.fn()} />);

    expect(screen.getByText(/signed out everywhere/)).toBeInTheDocument();
  });
});
