import type { Companion, CompanionMode, Persona, SharedPersona } from "../types/chat";
import { apiFetch, ensureOk } from "./http";

const JSON_HEADERS = { "Content-Type": "application/json" };

/** The starter personas shipped with the app. */
export async function listStarters(): Promise<Persona[]> {
  const response = await ensureOk(await apiFetch("/api/personas/starters"), "Could not load personas");
  return (await response.json()) as Persona[];
}

/** The signed-in user's companions, oldest first. Listing never creates one. */
export async function listCompanions(): Promise<Companion[]> {
  const response = await ensureOk(await apiFetch("/api/companions?existing_only=true"), "Could not load your companions");
  return (await response.json()) as Companion[];
}

/** One of the signed-in user's companions; their first when no id is given. */
export async function getCompanion(id?: string): Promise<Companion> {
  const response = await ensureOk(await apiFetch("/api/companions"), "Could not load your companion");
  const list = (await response.json()) as Companion[];
  const found = id ? list.find((c) => c.id === id) : list[0];
  if (!found) throw new Error("No companion found");
  return found;
}

/** Start a companion with its own chats and memory. Never enters the 18+ mode. */
export async function createCompanion(personaId: string): Promise<Companion> {
  const response = await ensureOk(
    await apiFetch("/api/companions", { method: "POST", headers: JSON_HEADERS, body: JSON.stringify({ persona_id: personaId }) }),
    "Could not start this companion",
  );
  return (await response.json()) as Companion;
}

/** Delete a companion with its chats and memory, for good. */
export async function deleteCompanion(id: string): Promise<void> {
  await ensureOk(await apiFetch(`/api/companions/${id}`, { method: "DELETE" }), "Could not delete the companion");
}

export interface CompanionChanges {
  name?: string;
  persona_id?: string;
  mode?: CompanionMode;
}

/** Rename the companion, switch its persona, or change its mode. */
export async function updateCompanion(id: string, changes: CompanionChanges): Promise<Companion> {
  const response = await ensureOk(
    await apiFetch(`/api/companions/${id}`, { method: "PATCH", headers: JSON_HEADERS, body: JSON.stringify(changes) }),
    "Could not save your companion",
  );
  return (await response.json()) as Companion;
}

/** The fields a user writes for a custom persona. */
export interface PersonaDraft {
  name: string;
  backstory: string;
  personality: string;
  tone: string;
  system_text: string;
  /** One of the preset faces. */
  avatar_key?: string;
}

/** The user's own personas. */
export async function listMyPersonas(): Promise<Persona[]> {
  const response = await ensureOk(await apiFetch("/api/personas/mine"), "Could not load your characters");
  return (await response.json()) as Persona[];
}

/** Save a new custom persona. Its text is not screened; the server's rules always come first. */
export async function createPersona(draft: PersonaDraft): Promise<Persona> {
  const response = await ensureOk(
    await apiFetch("/api/personas", { method: "POST", headers: JSON_HEADERS, body: JSON.stringify(draft) }),
    "Could not save the character",
  );
  return (await response.json()) as Persona;
}

/** Edit one of your personas. */
export async function updatePersona(id: string, draft: PersonaDraft): Promise<Persona> {
  const response = await ensureOk(
    await apiFetch(`/api/personas/${id}`, { method: "PATCH", headers: JSON_HEADERS, body: JSON.stringify(draft) }),
    "Could not save the character",
  );
  return (await response.json()) as Persona;
}

/** Delete one of your personas (refused while your companion is playing it). */
export async function deletePersona(id: string): Promise<void> {
  await ensureOk(await apiFetch(`/api/personas/${id}`, { method: "DELETE" }), "Could not delete the character");
}

/** Share one of your characters; the server answers with its `share_token`. Refused (409, with the reason) if it may not be public. */
export async function sharePersona(id: string): Promise<Persona> {
  const response = await ensureOk(await apiFetch(`/api/personas/${id}/share`, { method: "POST" }), "Could not share the character");
  return (await response.json()) as Persona;
}

/** Stop sharing one of your characters: its link stops working at once. */
export async function unsharePersona(id: string): Promise<Persona> {
  const response = await ensureOk(await apiFetch(`/api/personas/${id}/share`, { method: "DELETE" }), "Could not stop sharing");
  return (await response.json()) as Persona;
}

/** A shared character behind a link, or `null` if the link no longer works. Needs no account. */
export async function getSharedPersona(token: string): Promise<SharedPersona | null> {
  const response = await apiFetch(`/api/shared/${encodeURIComponent(token)}`);
  if (response.status === 404) return null;
  return (await (await ensureOk(response, "Could not load this character")).json()) as SharedPersona;
}

/** Make a shared character your own: an independent copy, counted like writing one. */
export async function copySharedPersona(token: string): Promise<Persona> {
  const response = await ensureOk(
    await apiFetch(`/api/shared/${encodeURIComponent(token)}/copy`, { method: "POST" }),
    "Could not add this character",
  );
  return (await response.json()) as Persona;
}

/** Why someone reports a shared character: a reason only, never free text. Mirrors backend `ReportReason`. */
export type ReportReason = "minor" | "sexual" | "hateful" | "harassment" | "other";

/** Report a shared character. Works without an account; the answer never says whether it changed anything. */
export async function reportSharedPersona(token: string, reason: ReportReason): Promise<void> {
  await ensureOk(
    await apiFetch(`/api/shared/${encodeURIComponent(token)}/report`, {
      method: "POST",
      headers: JSON_HEADERS,
      body: JSON.stringify({ reason }),
    }),
    "Could not send the report",
  );
}

/** The address someone can open to meet a shared character. */
export function shareUrl(token: string): string {
  return `${window.location.origin}/shared/${token}`;
}
