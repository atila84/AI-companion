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
