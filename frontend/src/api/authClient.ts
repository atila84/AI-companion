import type { User } from "../types/chat";
import { apiFetch, ApiError, ensureOk } from "./http";

const JSON_HEADERS = { "Content-Type": "application/json" };

/** The signed-in user, or `null` when there is no valid session. */
export async function getCurrentUser(): Promise<User | null> {
  const response = await apiFetch("/api/auth/me");
  if (response.status === 401) return null;
  return (await (await ensureOk(response, "Could not check sign-in")).json()) as User;
}

async function submitCredentials(
  path: string,
  email: string,
  password: string,
  acceptedTermsVersion?: string,
): Promise<User> {
  const response = await apiFetch(path, {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify(acceptedTermsVersion ? { email, password, accepted_terms_version: acceptedTermsVersion } : { email, password }),
  });
  if (response.status === 422) {
    // The backend rejected the shape (bad email, password too short). Its field
    // messages are technical, so show one plain sentence instead.
    throw new ApiError(422, "Enter a valid email and a password of at least 12 characters.");
  }
  if (response.status === 429) throw new ApiError(429, "Too many attempts. Wait a minute and try again.");
  return (await (await ensureOk(response, "Sign-in failed")).json()) as User;
}

/** Create an account and sign in. Rejects with status 409 if the email is taken. */
export const register = (email: string, password: string, acceptedTermsVersion?: string): Promise<User> =>
  submitCredentials("/api/auth/register", email, password, acceptedTermsVersion);

/** Sign in. Rejects with status 401 for a wrong email or password. */
export const login = (email: string, password: string): Promise<User> =>
  submitCredentials("/api/auth/login", email, password);

/** End the session on the server and clear its cookies. */
export async function logout(): Promise<void> {
  await ensureOk(await apiFetch("/api/auth/logout", { method: "POST" }), "Sign-out failed");
}

/** The new-password rule, mirrored from the backend so people see it before they submit. */
export const MIN_PASSWORD_LENGTH = 12;

/**
 * Ask for a password-reset link. The server answers the same way whether or not the address has an account, so this
 * never says which: the UI must not either.
 */
export async function requestPasswordReset(email: string): Promise<void> {
  const response = await apiFetch("/api/auth/forgot-password", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email }),
  });
  if (response.status === 422) throw new ApiError(422, "Enter a valid email address.");
  if (response.status === 429) throw new ApiError(429, "Too many attempts. Wait a minute and try again.");
  await ensureOk(response, "Could not send the link");
}

/** Choose a new password with the token from the emailed link. Rejects with code `invalid_or_expired_link`. */
export async function resetPassword(token: string, newPassword: string): Promise<void> {
  const response = await apiFetch("/api/auth/reset-password", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ token, new_password: newPassword }),
  });
  if (response.status === 400) {
    throw new ApiError(400, "That link has expired or was already used. Ask for a new one.", "invalid_or_expired_link");
  }
  if (response.status === 422) {
    throw new ApiError(422, `Choose a password of at least ${MIN_PASSWORD_LENGTH} characters.`);
  }
  await ensureOk(response, "Could not reset the password");
}

/** Change the password of the signed-in account. Every other device is signed out. */
export async function changePassword(current: string, next: string): Promise<void> {
  const response = await apiFetch("/api/auth/change-password", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ current_password: current, new_password: next }),
  });
  if (response.status === 422) {
    throw new ApiError(422, `Choose a new password of at least ${MIN_PASSWORD_LENGTH} characters.`);
  }
  await ensureOk(response, "Could not change the password");
}

/** End every session of this account on every device, this one included. */
export async function logoutEverywhere(): Promise<void> {
  await ensureOk(await apiFetch("/api/auth/logout-everywhere", { method: "POST" }), "Could not sign out everywhere");
}

/** Confirm an address with the emailed token. Throws `ApiError(400)` for a link that is unknown, expired or used. */
export async function verifyEmail(token: string): Promise<void> {
  const response = await apiFetch("/api/auth/verify-email", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ token }),
  });
  if (response.status === 400) {
    throw new ApiError(400, "That link has expired or was already used. Ask for a new one.", "invalid_or_expired_link");
  }
  await ensureOk(response, "Could not confirm your email");
}

/** Ask for a new confirmation link. The answer is the same whether or not one was sent. */
export async function resendVerification(): Promise<void> {
  await ensureOk(await apiFetch("/api/auth/resend-verification", { method: "POST" }), "Could not send the link");
}
