/**
 * Read a password-reset token out of the page address and remove it, so it does not linger in the address bar,
 * browser history, a screenshot or a `Referer` header. Returns `null` when the page was not opened from a reset link.
 */
export function takeResetToken(
  location: Pick<Location, "search" | "pathname"> = window.location,
  history: Pick<History, "replaceState"> = window.history,
): string | null {
  const token = new URLSearchParams(location.search).get("reset_token");
  if (!token) return null;
  history.replaceState(null, "", location.pathname);
  return token;
}
