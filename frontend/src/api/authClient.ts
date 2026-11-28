import type { User } from "../types/chat";
import { apiFetch, ApiError, ensureOk } from "./http";

const JSON_HEADERS = { "Content-Type": "application/json" };

/** The signed-in user, or `null` when there is no valid session. */
export async function getCurrentUser(): Promise<User | null> {
  const response = await apiFetch("/api/auth/me");
  if (response.status === 401) return null;
  return (await (await ensureOk(response, "Could not check sign-in")).json()) as User;
}

async function submitCredentials(path: string, email: string, password: string): Promise<User> {
  const response = await apiFetch(path, {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify({ email, password }),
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
export const register = (email: string, password: string): Promise<User> =>
  submitCredentials("/api/auth/register", email, password);

/** Sign in. Rejects with status 401 for a wrong email or password. */
export const login = (email: string, password: string): Promise<User> =>
  submitCredentials("/api/auth/login", email, password);

/** End the session on the server and clear its cookies. */
export async function logout(): Promise<void> {
  await ensureOk(await apiFetch("/api/auth/logout", { method: "POST" }), "Sign-out failed");
}
