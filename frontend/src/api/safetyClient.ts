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
