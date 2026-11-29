import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as legal from "../api/legalClient";
import { TermsUpdateBanner } from "./TermsUpdateBanner";

vi.mock("../api/legalClient");
const status = (up: boolean): legal.LegalStatus => ({ version: "v2", accepted_version: up ? "v2" : "v1", accepted_at: null, up_to_date: up });

describe("TermsUpdateBanner", () => {
  beforeEach(() => vi.resetAllMocks());

  it("says nothing when the user is up to date", async () => {
    vi.mocked(legal.getLegalStatus).mockResolvedValue(status(true));
    const { container } = render(<TermsUpdateBanner onRead={vi.fn()} />);
    await waitFor(() => expect(legal.getLegalStatus).toHaveBeenCalled());
    expect(container).toBeEmptyDOMElement();
  });

  it("asks again after a new version, records acceptance of that version, then goes away", async () => {
    vi.mocked(legal.getLegalStatus).mockResolvedValue(status(false));
    vi.mocked(legal.acceptLegal).mockResolvedValue(status(true));
    render(<TermsUpdateBanner onRead={vi.fn()} />);

    await userEvent.click(await screen.findByRole("button", { name: "I accept" }));

    expect(legal.acceptLegal).toHaveBeenCalledWith("v2");
    await waitFor(() => expect(screen.queryByRole("alert")).not.toBeInTheDocument());
  });

  it("does not block the app if the check fails", async () => {
    vi.mocked(legal.getLegalStatus).mockRejectedValue(new Error("down"));
    const { container } = render(<TermsUpdateBanner onRead={vi.fn()} />);
    await waitFor(() => expect(legal.getLegalStatus).toHaveBeenCalled());
    expect(container).toBeEmptyDOMElement();
  });
});
