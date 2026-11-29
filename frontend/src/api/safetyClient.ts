import { API_BASE_URL } from "./http";

export interface CrisisProtocol {
  title: string;
  markdown: string;
}

/** The published crisis protocol. Public: no sign-in, and it must load even when nothing else does. */
export async function getCrisisProtocol(): Promise<CrisisProtocol> {
  const response = await fetch(`${API_BASE_URL}/api/safety/crisis-protocol`);
  if (!response.ok) throw new Error(`Could not load the protocol (${response.status})`);
  return (await response.json()) as CrisisProtocol;
}

export interface Disclosures {
  ai_notice: string;
  suitability_notice: string;
  markdown: string;
}

/**
 * Used when the server cannot be reached, so the AI disclosure is never absent from the screen. Keep the
 * wording in step with `backend/src/services/safety/disclosures.py` (the server's copy is the source of truth).
 */
export const FALLBACK_DISCLOSURES: Disclosures = {
  ai_notice: "You are chatting with an AI, not a person.",
  suitability_notice:
    "AI companions can feel very real and may not be suitable for some minors. If you are under 18, please talk to a parent or guardian before using this app.",
  markdown: "",
};

/** The AI and suitability disclosures. Public: shown before anyone has an account. */
export async function getDisclosures(): Promise<Disclosures> {
  const response = await fetch(`${API_BASE_URL}/api/safety/disclosures`);
  if (!response.ok) throw new Error(`Could not load the disclosures (${response.status})`);
  return (await response.json()) as Disclosures;
}
