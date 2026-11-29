import { apiFetch, ensureOk } from "./http";

const JSON_HEADERS = { "Content-Type": "application/json" };

/** What the server needs to know it is really the owner: the password, or for a Google-only account the email. */
export interface Proof {
  password?: string;
  confirm_email?: string;
}

/**
 * Download everything the app stores about the user. Asks for proof again, because it is the most sensitive
 * thing this API can return.
 *
 * @returns The JSON file's contents as a Blob, ready to save.
 */
export async function exportMyData(proof: Proof): Promise<Blob> {
  const response = await ensureOk(
    await apiFetch("/api/account/export", { method: "POST", headers: JSON_HEADERS, body: JSON.stringify(proof) }),
    "Could not export your data",
  );
  return await response.blob();
}

/** Permanently delete the account and everything personal in it. */
export async function deleteMyAccount(proof: Proof): Promise<void> {
  await ensureOk(
    await apiFetch("/api/account/delete", { method: "POST", headers: JSON_HEADERS, body: JSON.stringify(proof) }),
    "Could not delete your account",
  );
}
