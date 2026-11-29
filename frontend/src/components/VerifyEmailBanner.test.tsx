import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as auth from "../api/authClient";
import { VerifyEmailBanner } from "./VerifyEmailBanner";

vi.mock("../api/authClient");

describe("VerifyEmailBanner", () => {
  beforeEach(() => vi.resetAllMocks());

  it("names the address and the consequence, and asks for a new link on request", async () => {
    vi.mocked(auth.resendVerification).mockResolvedValue(undefined);
    render(<VerifyEmailBanner email="ada@example.com" />);
    expect(screen.getByText(/ada@example.com/)).toBeInTheDocument();
    expect(screen.getByText(/subscribing is switched off/)).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Send it again" }));

    expect(auth.resendVerification).toHaveBeenCalledOnce();
    expect(await screen.findByText("Check your inbox.")).toBeInTheDocument();
  });

  it("says so when the link could not be sent, and lets the user try again", async () => {
    vi.mocked(auth.resendVerification).mockRejectedValue(new Error("down"));
    render(<VerifyEmailBanner email="ada@example.com" />);

    await userEvent.click(screen.getByRole("button", { name: "Send it again" }));

    expect(await screen.findByText("Could not send it. Please try again.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Send it again" })).toBeInTheDocument();
  });
});
