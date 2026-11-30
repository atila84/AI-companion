import type { ChatSession, StoredMessage } from "../types/chat";
import { apiFetch, ensureOk } from "./http";

const JSON_HEADERS = { "Content-Type": "application/json" };

/** The user's chat sessions, most recently active first. */
export async function listSessions(): Promise<ChatSession[]> {
  const response = await ensureOk(await apiFetch("/api/sessions"), "Could not load chats");
  return (await response.json()) as ChatSession[];
}

/** Start a new named chat. */
export async function createSession(title?: string, companionId?: string): Promise<ChatSession> {
  const response = await ensureOk(
    await apiFetch("/api/sessions", {
      method: "POST",
      headers: JSON_HEADERS,
      body: JSON.stringify({ ...(title ? { title } : {}), ...(companionId ? { companion_id: companionId } : {}) }),
    }),
    "Could not create chat",
  );
  return (await response.json()) as ChatSession;
}

/** Rename a chat. */
export async function renameSession(id: string, title: string): Promise<ChatSession> {
  const response = await ensureOk(
    await apiFetch(`/api/sessions/${id}`, {
      method: "PATCH",
      headers: JSON_HEADERS,
      body: JSON.stringify({ title }),
    }),
    "Could not rename chat",
  );
  return (await response.json()) as ChatSession;
}

/** Delete a chat and every message in it. */
export async function deleteSession(id: string): Promise<void> {
  await ensureOk(await apiFetch(`/api/sessions/${id}`, { method: "DELETE" }), "Could not delete chat");
}

/** A chat's saved messages, oldest first. */
export async function listMessages(sessionId: string): Promise<StoredMessage[]> {
  const response = await ensureOk(
    await apiFetch(`/api/sessions/${sessionId}/messages`),
    "Could not load messages",
  );
  return (await response.json()) as StoredMessage[];
}

/**
 * Tell the server the user has left a chat, so it can be summarised for later recall.
 *
 * Best effort and silent: a failed close costs nothing but a later summary (the
 * server also closes idle chats on its own). `keepalive` lets the request
 * outlive a page that is being closed.
 */
export async function closeSession(id: string): Promise<void> {
  try {
    await apiFetch(`/api/sessions/${id}/close`, { method: "POST", keepalive: true });
  } catch {
    // Intentionally ignored.
  }
}
