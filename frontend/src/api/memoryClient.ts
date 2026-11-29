import type { MemoryFact } from "../types/chat";
import { apiFetch, ensureOk } from "./http";

/** Everything the companion remembers, pinned first. */
export async function listFacts(): Promise<MemoryFact[]> {
  const response = await ensureOk(await apiFetch("/api/memory/facts"), "Could not load memory");
  return (await response.json()) as MemoryFact[];
}
