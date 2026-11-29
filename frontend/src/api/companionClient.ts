import type { Companion, CompanionMode, Persona } from "../types/chat";
import { apiFetch, ensureOk } from "./http";

const JSON_HEADERS = { "Content-Type": "application/json" };

/** The starter personas shipped with the app. */
export async function listStarters(): Promise<Persona[]> {
  const response = await ensureOk(await apiFetch("/api/personas/starters"), "Could not load personas");
  return (await response.json()) as Persona[];
}

/** The signed-in user's main companion. */
export async function getCompanion(): Promise<Companion> {
  const response = await ensureOk(await apiFetch("/api/companions"), "Could not load your companion");
  const list = (await response.json()) as Companion[];
  if (list.length === 0) throw new Error("No companion found");
  return list[0];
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
