import { describe, expect, it, vi } from "vitest";
import { takeResetToken } from "./resetLink";

describe("takeResetToken", () => {
  it("returns the token and removes it from the address bar", () => {
    const replaceState = vi.fn();

    const token = takeResetToken({ search: "?reset_token=abc123", pathname: "/" }, { replaceState });

    expect(token).toBe("abc123");
    expect(replaceState).toHaveBeenCalledWith(null, "", "/");
  });

  it("does nothing for an ordinary page load", () => {
    const replaceState = vi.fn();

    expect(takeResetToken({ search: "", pathname: "/" }, { replaceState })).toBeNull();
    expect(takeResetToken({ search: "?other=1", pathname: "/" }, { replaceState })).toBeNull();
    expect(takeResetToken({ search: "?reset_token=", pathname: "/" }, { replaceState })).toBeNull();
    expect(replaceState).not.toHaveBeenCalled();
  });
});
