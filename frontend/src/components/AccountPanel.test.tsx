import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { User } from "../types/chat";
import { AccountPanel } from "./AccountPanel";

vi.mock("../api/accountClient");
vi.mock("../api/authClient", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../api/authClient")>()),
  changePassword: vi.fn(),
  logoutEverywhere: vi.fn(),
}));
import * as auth from "../api/authClient";
import * as client from "../api/accountClient";

const USER: User = { id: "u1", email: "ada@example.com", tier: "free", created_at: "2026-01-01T00:00:00Z", has_password: true, email_verified: true };
const GOOGLE: User = { ...USER, has_password: false, email_verified: true };

beforeEach(() => {
  vi.stubGlobal("URL", { createObjectURL: vi.fn(() => "blob:x"), revokeObjectURL: vi.fn() });
});

describe("AccountPanel", () => {
  it("asks for the password again, and keeps both actions disabled until it is typed", async () => {
    render(<AccountPanel user={USER} onClose={vi.fn()} onSignedOut={vi.fn()} onDeleted={vi.fn()} />);

    expect(screen.getByLabelText("Your password")).toHaveAttribute("type", "password");
    expect(screen.getByRole("button", { name: "Download my data" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Delete my account" })).toBeDisabled();

    await userEvent.type(screen.getByLabelText("Your password"), "hunter2hunter2");

    expect(screen.getByRole("button", { name: "Download my data" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "Delete my account" })).toBeDisabled(); // still needs the word
  });

  it("downloads the data with the password as proof and says it worked", async () => {
    vi.mocked(client.exportMyData).mockResolvedValue(new Blob(["{}"]));
    render(<AccountPanel user={USER} onClose={vi.fn()} onSignedOut={vi.fn()} onDeleted={vi.fn()} />);

    await userEvent.type(screen.getByLabelText("Your password"), "hunter2hunter2");
    await userEvent.click(screen.getByRole("button", { name: "Download my data" }));

    await waitFor(() => expect(client.exportMyData).toHaveBeenCalledWith({ password: "hunter2hunter2" }));
    expect(await screen.findByText(/downloaded as my-data\.json/)).toBeInTheDocument();
  });

  it("only arms the delete button once DELETE has been typed exactly", async () => {
    render(<AccountPanel user={USER} onClose={vi.fn()} onSignedOut={vi.fn()} onDeleted={vi.fn()} />);
    await userEvent.type(screen.getByLabelText("Your password"), "hunter2hunter2");
    const input = screen.getByLabelText(/Type DELETE to confirm/);

    for (const wrong of ["delete", "DELET", "DELETE ", "REMOVE"]) {
      await userEvent.clear(input);
      await userEvent.type(input, wrong);
      expect(screen.getByRole("button", { name: "Delete my account" })).toBeDisabled();
    }
    await userEvent.clear(input);
    await userEvent.type(input, "DELETE");

    expect(screen.getByRole("button", { name: "Delete my account" })).toBeEnabled();
  });

  it("deletes with the password and then tells the app", async () => {
    vi.mocked(client.deleteMyAccount).mockResolvedValue(undefined);
    const onDeleted = vi.fn();
    render(<AccountPanel user={USER} onClose={vi.fn()} onSignedOut={vi.fn()} onDeleted={onDeleted} />);

    await userEvent.type(screen.getByLabelText("Your password"), "hunter2hunter2");
    await userEvent.type(screen.getByLabelText(/Type DELETE to confirm/), "DELETE");
    await userEvent.click(screen.getByRole("button", { name: "Delete my account" }));

    await waitFor(() => expect(client.deleteMyAccount).toHaveBeenCalledWith({ password: "hunter2hunter2" }));
    expect(onDeleted).toHaveBeenCalledOnce();
  });

  it("a wrong password shows the reason, deletes nothing and does not sign the user out", async () => {
    vi.mocked(client.deleteMyAccount).mockRejectedValue(new Error("That did not match. Check your password and try again."));
    const onDeleted = vi.fn();
    render(<AccountPanel user={USER} onClose={vi.fn()} onSignedOut={vi.fn()} onDeleted={onDeleted} />);

    await userEvent.type(screen.getByLabelText("Your password"), "wrong");
    await userEvent.type(screen.getByLabelText(/Type DELETE to confirm/), "DELETE");
    await userEvent.click(screen.getByRole("button", { name: "Delete my account" }));

    expect(await screen.findByText(/That did not match/)).toBeInTheDocument();
    expect(onDeleted).not.toHaveBeenCalled();
  });

  it("a Google-only account confirms by typing its own email instead of a password", async () => {
    vi.mocked(client.exportMyData).mockResolvedValue(new Blob(["{}"]));
    render(<AccountPanel user={GOOGLE} onClose={vi.fn()} onSignedOut={vi.fn()} onDeleted={vi.fn()} />);

    expect(screen.queryByLabelText("Your password")).not.toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Type your email to confirm"), "ada@example.com");
    await userEvent.click(screen.getByRole("button", { name: "Download my data" }));

    await waitFor(() => expect(client.exportMyData).toHaveBeenCalledWith({ confirm_email: "ada@example.com" }));
  });

  it("explains what deletion removes and what is kept", () => {
    render(<AccountPanel user={USER} onClose={vi.fn()} onSignedOut={vi.fn()} onDeleted={vi.fn()} />);

    expect(screen.getByText(/cannot be undone/)).toBeInTheDocument();
    expect(screen.getByText(/subscription is cancelled/)).toBeInTheDocument();
    expect(screen.getByText(/kept without your identity/)).toBeInTheDocument();
  });

  it("changes the password after checking the two new ones match, and says other devices were signed out", async () => {
    vi.mocked(auth.changePassword).mockResolvedValue(undefined);
    render(<AccountPanel user={USER} onClose={vi.fn()} onSignedOut={vi.fn()} onDeleted={vi.fn()} />);

    await userEvent.type(screen.getByLabelText("Current password"), "old password here");
    await userEvent.type(screen.getByLabelText("New password", { exact: true }), "a brand new passphrase");
    await userEvent.type(screen.getByLabelText("New password again"), "a brand new passphrase");
    await userEvent.click(screen.getByRole("button", { name: "Change password" }));

    await waitFor(() => expect(auth.changePassword).toHaveBeenCalledWith("old password here", "a brand new passphrase"));
    expect(await screen.findByText(/Every other device was signed out/)).toBeInTheDocument();
  });

  it("refuses mismatched new passwords without calling the server", async () => {
    render(<AccountPanel user={USER} onClose={vi.fn()} onSignedOut={vi.fn()} onDeleted={vi.fn()} />);

    await userEvent.type(screen.getByLabelText("Current password"), "old password here");
    await userEvent.type(screen.getByLabelText("New password", { exact: true }), "a brand new passphrase");
    await userEvent.type(screen.getByLabelText("New password again"), "a different passphrase!");
    await userEvent.click(screen.getByRole("button", { name: "Change password" }));

    expect(await screen.findByText("The two new passwords do not match.")).toBeInTheDocument();
    expect(auth.changePassword).not.toHaveBeenCalled();
  });

  it("keeps the change button off until the new password is long enough", async () => {
    render(<AccountPanel user={USER} onClose={vi.fn()} onSignedOut={vi.fn()} onDeleted={vi.fn()} />);

    await userEvent.type(screen.getByLabelText("Current password"), "old password here");
    await userEvent.type(screen.getByLabelText("New password", { exact: true }), "short");
    await userEvent.type(screen.getByLabelText("New password again"), "short");

    expect(screen.getByRole("button", { name: "Change password" })).toBeDisabled();
  });

  it("does not offer to change a password the account does not have", () => {
    render(<AccountPanel user={GOOGLE} onClose={vi.fn()} onSignedOut={vi.fn()} onDeleted={vi.fn()} />);

    expect(screen.queryByRole("heading", { name: "Change your password" })).not.toBeInTheDocument();
  });

  it("signs out everywhere and tells the app", async () => {
    vi.mocked(auth.logoutEverywhere).mockResolvedValue(undefined);
    const onSignedOut = vi.fn();
    render(<AccountPanel user={USER} onClose={vi.fn()} onSignedOut={onSignedOut} onDeleted={vi.fn()} />);

    await userEvent.click(screen.getByRole("button", { name: "Sign out of all devices" }));

    await waitFor(() => expect(onSignedOut).toHaveBeenCalledOnce());
  });
});
