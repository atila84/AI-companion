import { API_BASE_URL, apiFetch, ensureOk } from "./http";

export interface LegalDocuments {
  version: string;
  terms_markdown: string;
  privacy_markdown: string;
}

export interface LegalStatus {
  version: string;
  accepted_version: string | null;
  accepted_at: string | null;
  up_to_date: boolean;
}

/** The current Terms and Privacy Policy. Public: read before signing up. */
export async function getLegal(): Promise<LegalDocuments> {
  const response = await fetch(`${API_BASE_URL}/api/legal`);
  if (!response.ok) throw new Error(`Could not load the terms (${response.status})`);
  return (await response.json()) as LegalDocuments;
}

export async function getLegalStatus(): Promise<LegalStatus> {
  return (await (await ensureOk(await apiFetch("/api/legal/status"), "Could not check the terms")).json()) as LegalStatus;
}

/** Accept the given (current) version. */
export async function acceptLegal(version: string): Promise<LegalStatus> {
  const response = await ensureOk(
    await apiFetch("/api/legal/accept", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ version }),
    }),
    "Could not record your acceptance",
  );
  return (await response.json()) as LegalStatus;
}
