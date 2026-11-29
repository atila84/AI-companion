import { apiFetch, ensureOk } from "./http";

export type AgeState = "unavailable" | "none" | "pending" | "verified" | "failed";

export interface AgeStatus {
  state: AgeState;
  redirect_url: string | null;
}

/** Where the user stands with age verification. */
export async function getAgeStatus(): Promise<AgeStatus> {
  const response = await ensureOk(await apiFetch("/api/age-verification"), "Could not check age verification");
  return (await response.json()) as AgeStatus;
}

/** Begin a check. Send the user to `redirect_url` when one comes back. */
export async function startAgeVerification(): Promise<AgeStatus> {
  const response = await ensureOk(
    await apiFetch("/api/age-verification", { method: "POST" }),
    "Could not start age verification",
  );
  return (await response.json()) as AgeStatus;
}
