import type { MemoryFact } from "../types/chat";
import { apiFetch, ensureOk } from "./http";

/** Everything the companion remembers, pinned first. */
export async function listFacts(): Promise<MemoryFact[]> {
  const response = await ensureOk(await apiFetch("/api/memory/facts"), "Could not load memory");
  return (await response.json()) as MemoryFact[];
}

const JSON_HEADERS = { "Content-Type": "application/json" };

/** Correct a fact's value. The server then protects it from automatic overwrite. */
export async function updateFact(id: string, value: string): Promise<MemoryFact> {
  const response = await ensureOk(
    await apiFetch(`/api/memory/facts/${id}`, { method: "PATCH", headers: JSON_HEADERS, body: JSON.stringify({ value }) }),
    "Could not save the change",
  );
  return (await response.json()) as MemoryFact;
}

/** Make the companion forget a fact for good. */
export async function deleteFact(id: string): Promise<void> {
  await ensureOk(await apiFetch(`/api/memory/facts/${id}`, { method: "DELETE" }), "Could not delete the fact");
}

/** Pin a fact so it is always considered first, or unpin it. */
export async function setPinned(id: string, pinned: boolean): Promise<MemoryFact> {
  const response = await ensureOk(
    await apiFetch(`/api/memory/facts/${id}`, { method: "PATCH", headers: JSON_HEADERS, body: JSON.stringify({ pinned }) }),
    "Could not update the pin",
  );
  return (await response.json()) as MemoryFact;
}

/** Wipe everything the companion remembers, for good. Chats are kept. */
export async function resetMemory(): Promise<void> {
  await ensureOk(
    await apiFetch("/api/memory/reset", { method: "POST", headers: JSON_HEADERS, body: JSON.stringify({ confirm: true }) }),
    "Could not reset memory",
  );
}

/** Whether the companion currently learns from chats and uses what it remembers. */
export async function getMemoryEnabled(): Promise<boolean> {
  const response = await ensureOk(await apiFetch("/api/memory/settings"), "Could not load memory settings");
  return ((await response.json()) as { enabled: boolean }).enabled;
}

/** Pause or resume memory. Pausing keeps everything stored; it only stops learning and use. */
export async function setMemoryEnabled(enabled: boolean): Promise<boolean> {
  const response = await ensureOk(
    await apiFetch("/api/memory/settings", { method: "PUT", headers: JSON_HEADERS, body: JSON.stringify({ enabled }) }),
    "Could not change memory settings",
  );
  return ((await response.json()) as { enabled: boolean }).enabled;
}
