/**
 * Read a password-reset token out of the page address and remove it, so it does not linger in the address bar,
 * browser history, a screenshot or a `Referer` header. Returns `null` when the page was not opened from a reset link.
 */
export function takeResetToken(
  location: Pick<Location, "search" | "pathname"> = window.location,
  history: Pick<History, "replaceState"> = window.history,
): string | null {
  return takeLinkToken("reset_token", location, history);
}

/** Same for an email-verification link (`?verify_token=`). */
export function takeVerifyToken(
  location: Pick<Location, "search" | "pathname"> = window.location,
  history: Pick<History, "replaceState"> = window.history,
): string | null {
  return takeLinkToken("verify_token", location, history);
}

function takeLinkToken(
  name: string,
  location: Pick<Location, "search" | "pathname">,
  history: Pick<History, "replaceState">,
): string | null {
  const token = new URLSearchParams(location.search).get(name);
  if (!token) return null;
  history.replaceState(null, "", location.pathname);
  return token;
}
