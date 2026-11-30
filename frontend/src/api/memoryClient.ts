import type { MemoryFact } from "../types/chat";
import { apiFetch, ensureOk } from "./http";

/** Everything the companion remembers, pinned first. */
export async function listFacts(companionId?: string): Promise<MemoryFact[]> {
  const response = await ensureOk(await apiFetch(scoped("/api/memory/facts", companionId)), "Could not load memory");
  return (await response.json()) as MemoryFact[];
}

const JSON_HEADERS = { "Content-Type": "application/json" };

/** Names whose memory a call is about; the server uses the oldest companion when omitted. */
function scoped(path: string, companionId?: string): string {
  return companionId ? `${path}?companion_id=${encodeURIComponent(companionId)}` : path;
}

/** Correct a fact's value. The server then protects it from automatic overwrite. */
export async function updateFact(id: string, value: string, companionId?: string): Promise<MemoryFact> {
  const response = await ensureOk(
    await apiFetch(scoped(`/api/memory/facts/${id}`, companionId), { method: "PATCH", headers: JSON_HEADERS, body: JSON.stringify({ value }) }),
    "Could not save the change",
  );
  return (await response.json()) as MemoryFact;
}

/** Make the companion forget a fact for good. */
export async function deleteFact(id: string, companionId?: string): Promise<void> {
  await ensureOk(await apiFetch(scoped(`/api/memory/facts/${id}`, companionId), { method: "DELETE" }), "Could not delete the fact");
}

/** Pin a fact so it is always considered first, or unpin it. */
export async function setPinned(id: string, pinned: boolean, companionId?: string): Promise<MemoryFact> {
  const response = await ensureOk(
    await apiFetch(scoped(`/api/memory/facts/${id}`, companionId), { method: "PATCH", headers: JSON_HEADERS, body: JSON.stringify({ pinned }) }),
    "Could not update the pin",
  );
  return (await response.json()) as MemoryFact;
}

/** Wipe everything the companion remembers, for good. Chats are kept. */
export async function resetMemory(companionId?: string): Promise<void> {
  await ensureOk(
    await apiFetch(scoped("/api/memory/reset", companionId), { method: "POST", headers: JSON_HEADERS, body: JSON.stringify({ confirm: true }) }),
    "Could not reset memory",
  );
}

/** Whether the companion currently learns from chats and uses what it remembers. */
export async function getMemoryEnabled(companionId?: string): Promise<boolean> {
  const response = await ensureOk(await apiFetch(scoped("/api/memory/settings", companionId)), "Could not load memory settings");
  return ((await response.json()) as { enabled: boolean }).enabled;
}

/** Pause or resume memory. Pausing keeps everything stored; it only stops learning and use. */
export async function setMemoryEnabled(enabled: boolean, companionId?: string): Promise<boolean> {
  const response = await ensureOk(
    await apiFetch(scoped("/api/memory/settings", companionId), { method: "PUT", headers: JSON_HEADERS, body: JSON.stringify({ enabled }) }),
    "Could not change memory settings",
  );
  return ((await response.json()) as { enabled: boolean }).enabled;
}
