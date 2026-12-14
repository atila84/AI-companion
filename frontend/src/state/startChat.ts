import { copySharedPersona, createCompanion, listCompanions, listStarters } from "../api/companionClient";
import { createSession, listSessions } from "../api/sessionClient";

/**
 * The saved chat to open with a character: the latest one with them, or a new one, meeting them first if needed.
 *
 * @returns The chat's id.
 */
export async function startChatWith(slug: string): Promise<string> {
  const persona = (await listStarters()).find((p) => p.slug === slug);
  if (!persona) throw new Error("This character is not available.");
  const companion = (await listCompanions()).find((c) => c.persona.id === persona.id) ?? (await createCompanion(persona.id));
  return openChatWith(companion.id);
}

/** The latest saved chat with a companion, or a new one. */
export async function openChatWith(companionId: string): Promise<string> {
  const existing = (await listSessions()).find((s) => s.companion_id === companionId);
  return (existing ?? (await createSession(undefined, companionId))).id;
}

/** Only ever a share token, so an address cannot smuggle anything else through sign-up (S5.2). */
export const SHARE_TOKEN = /^[A-Za-z0-9_-]{16,64}$/;

/**
 * Make a shared character yours and open a chat with them.
 *
 * @returns The new chat's id.
 */
export async function startChatWithShared(token: string): Promise<string> {
  const persona = await copySharedPersona(token);
  return openChatWith((await createCompanion(persona.id)).id);
}
