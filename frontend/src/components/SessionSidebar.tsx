import { useState } from "react";
import type { ChatSession } from "../types/chat";
import { UsageMeter } from "./UsageMeter";

interface SessionSidebarProps {
  sessions: ChatSession[];
  activeId: string | null;
  email: string;
  onSelect: (id: string) => void;
  onNew: () => void;
  onRename: (id: string, title: string) => void;
  onDelete: (id: string) => void;
  onSignOut: () => void;
  onOpenMemory: () => void;
  onOpenCompanion: () => void;
  onOpenBilling: () => void;
  onOpenAccount: () => void;
  /** Changes after every turn so the usage meter re-reads. */
  usageKey?: unknown;
}

/** The user's chats: switch, start, rename (double-click a title) and delete. */
export function SessionSidebar({
  sessions,
  activeId,
  email,
  onSelect,
  onNew,
  onRename,
  onDelete,
  onSignOut,
  onOpenMemory,
  onOpenCompanion,
  onOpenBilling,
  onOpenAccount,
  usageKey,
}: SessionSidebarProps): React.JSX.Element {
  const [editingId, setEditingId] = useState<string | null>(null);
  const [draft, setDraft] = useState("");

  const finishEdit = (session: ChatSession): void => {
    const title = draft.trim();
    setEditingId(null);
    if (title && title !== session.title) onRename(session.id, title);
  };

  return (
    <aside className="sidebar">
      <button className="sidebar-new" onClick={onNew}>
        + New chat
      </button>
      <ul className="session-list">
        {sessions.map((session) => (
          <li key={session.id} className={session.id === activeId ? "session session--active" : "session"}>
            {editingId === session.id ? (
              <input
                autoFocus
                value={draft}
                maxLength={120}
                onChange={(e) => setDraft(e.target.value)}
                onBlur={() => finishEdit(session)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") finishEdit(session);
                  if (e.key === "Escape") setEditingId(null);
                }}
              />
            ) : (
              <button
                className="session-title"
                onClick={() => onSelect(session.id)}
                onDoubleClick={() => {
                  setDraft(session.title);
                  setEditingId(session.id);
                }}
                title="Double-click to rename"
              >
                {session.title}
              </button>
            )}
            <button
              className="session-delete"
              aria-label={`Delete ${session.title}`}
              onClick={() => {
                if (window.confirm(`Delete "${session.title}" and all its messages?`)) onDelete(session.id);
              }}
            >
              ×
            </button>
          </li>
        ))}
      </ul>
      <UsageMeter refreshKey={usageKey} />
      <button className="link-button sidebar-memory" onClick={onOpenAccount}>
        Account
      </button>
      <button className="link-button sidebar-memory" onClick={onOpenBilling}>
        Plan &amp; billing
      </button>
      <button className="link-button sidebar-memory" onClick={onOpenCompanion}>
        Your companion
      </button>
      <button className="link-button sidebar-memory" onClick={onOpenMemory}>
        What I remember
      </button>
      <div className="sidebar-footer">
        <span className="sidebar-email" title={email}>
          {email}
        </span>
        <button className="link-button" onClick={onSignOut}>
          Sign out
        </button>
      </div>
    </aside>
  );
}
