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

import { takeVerifyToken } from "./resetLink";

describe("takeVerifyToken", () => {
  it("returns the token, removes it from the address bar, and ignores a reset link", () => {
    const replaceState = vi.fn();

    expect(takeVerifyToken({ search: "?reset_token=r", pathname: "/" }, { replaceState })).toBeNull();
    expect(takeVerifyToken({ search: "?verify_token=v1", pathname: "/" }, { replaceState })).toBe("v1");
    expect(replaceState).toHaveBeenCalledTimes(1);
  });
});
