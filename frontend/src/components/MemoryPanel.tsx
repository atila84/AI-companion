import { useEffect, useState } from "react";
import { deleteFact, getMemoryEnabled, listFacts, resetMemory, setMemoryEnabled, setPinned, updateFact } from "../api/memoryClient";
import type { MemoryCategory, MemoryFact } from "../types/chat";

const CATEGORY_LABELS: Record<MemoryCategory, string> = {
  identity: "About you",
  relationship: "People and pets",
  preference: "Likes and preferences",
  goal: "Goals",
  event: "Events",
  other: "Other",
};
const CATEGORY_ORDER: MemoryCategory[] = ["identity", "relationship", "preference", "goal", "event", "other"];

/** `pet_name` -> `Pet name`. */
function labelFor(key: string): string {
  const spaced = key.replace(/_/g, " ").trim();
  return spaced.charAt(0).toUpperCase() + spaced.slice(1);
}

interface MemoryPanelProps {
  /** Whose memory; the oldest companion when omitted. */
  companionId?: string;
  onClose: () => void;
  onOpenSession: (id: string) => void;
}

/** Everything the companion remembers about the user, grouped by category. */
export function MemoryPanel({ companionId, onClose, onOpenSession }: MemoryPanelProps): React.JSX.Element {
  const scope: [string?] = companionId ? [companionId] : [];
  const [facts, setFacts] = useState<MemoryFact[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [enabled, setEnabled] = useState<boolean | null>(null);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [draft, setDraft] = useState("");

  const run = async (action: () => Promise<void>): Promise<void> => {
    setError(null);
    try {
      await action();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Something went wrong.");
    }
  };

  const saveEdit = (fact: MemoryFact): Promise<void> =>
    run(async () => {
      const value = draft.trim();
      setEditingId(null);
      if (!value || value === fact.value) return;
      const saved = await updateFact(fact.id, value, ...scope);
      setFacts((current) => current?.map((f) => (f.id === saved.id ? saved : f)) ?? null);
    });

  const togglePin = (fact: MemoryFact): Promise<void> =>
    run(async () => {
      const saved = await setPinned(fact.id, !fact.pinned, ...scope);
      // Pinned facts sort first, as the server returns them.
      setFacts((current) =>
        current === null
          ? null
          : current.map((f) => (f.id === saved.id ? saved : f)).sort((a, b) => Number(b.pinned) - Number(a.pinned)),
      );
    });

  const wipeAll = (): Promise<void> =>
    run(async () => {
      await resetMemory(...scope);
      setFacts([]);
    });

  const remove = (fact: MemoryFact): Promise<void> =>
    run(async () => {
      await deleteFact(fact.id, ...scope);
      setFacts((current) => current?.filter((f) => f.id !== fact.id) ?? null);
    });

  useEffect(() => {
    let cancelled = false;
    listFacts(...scope)
      .then((list) => {
        if (!cancelled) setFacts(list);
      })
      .catch((err: unknown) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "Could not load memory.");
      });
    getMemoryEnabled(...scope)
      .then((value) => {
        if (!cancelled) setEnabled(value);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
    // `scope` is rebuilt each render from this id.
  }, [companionId]);

  const toggleEnabled = (next: boolean): Promise<void> =>
    run(async () => {
      setEnabled(await setMemoryEnabled(next, ...scope));
    });

  return (
    <section className="memory-panel" aria-label="What your companion remembers">
      <header className="memory-header">
        <h2>What I remember about you</h2>
        <button className="link-button" onClick={onClose}>
          Back to chat
        </button>
      </header>
      {enabled !== null && (
        <label className="memory-switch">
          <input type="checkbox" checked={enabled} onChange={(e) => void toggleEnabled(e.target.checked)} />
          <span>
            Remember things from our chats
            {!enabled && " (paused: nothing new is learned, and what's below isn't used)"}
          </span>
        </label>
      )}
      {error && <div className="chat-error">{error}</div>}
      {facts === null && !error && <p className="auth-hint">Loading…</p>}
      {facts !== null && facts.length === 0 && (
        <p className="auth-hint">
          Nothing yet. As you chat, I&apos;ll remember things you tell me about yourself, and they&apos;ll show up here.
        </p>
      )}
      {facts !== null &&
        CATEGORY_ORDER.map((category) => {
          const inCategory = facts.filter((fact) => fact.category === category);
          if (inCategory.length === 0) return null;
          return (
            <div key={category} className="memory-group">
              <h3>{CATEGORY_LABELS[category]}</h3>
              <ul className="memory-list">
                {inCategory.map((fact) => (
                  <li key={fact.id} className="memory-fact">
                    <div className="memory-fact-main">
                      <span className="memory-key">{labelFor(fact.key)}</span>
                      {editingId === fact.id ? (
                        <input
                          className="memory-edit"
                          autoFocus
                          value={draft}
                          maxLength={300}
                          aria-label={`New value for ${labelFor(fact.key)}`}
                          onChange={(e) => setDraft(e.target.value)}
                          onKeyDown={(e) => {
                            if (e.key === "Enter") void saveEdit(fact);
                            if (e.key === "Escape") setEditingId(null);
                          }}
                        />
                      ) : (
                        <span className="memory-value">{fact.value}</span>
                      )}
                      {fact.pinned && (
                        <span className="memory-badge" title="Always remembered">
                          Pinned
                        </span>
                      )}
                      {fact.user_edited && <span className="memory-badge">Edited by you</span>}
                    </div>
                    <div className="memory-actions">
                      {editingId === fact.id ? (
                        <>
                          <button className="link-button" onClick={() => void saveEdit(fact)}>
                            Save
                          </button>
                          <button className="link-button" onClick={() => setEditingId(null)}>
                            Cancel
                          </button>
                        </>
                      ) : (
                        <>
                          <button
                            className="link-button"
                            onClick={() => {
                              setDraft(fact.value);
                              setEditingId(fact.id);
                            }}
                          >
                            Edit
                          </button>
                          <button className="link-button" onClick={() => void togglePin(fact)}>
                            {fact.pinned ? "Unpin" : "Pin"}
                          </button>
                          <button
                            className="link-button memory-delete"
                            onClick={() => {
                              if (window.confirm(`Make me forget "${labelFor(fact.key)}: ${fact.value}"?`)) void remove(fact);
                            }}
                          >
                            Forget
                          </button>
                        </>
                      )}
                    </div>
                    {fact.source && (
                      <button
                        className="link-button memory-source"
                        onClick={() => onOpenSession(fact.source!.id)}
                        title="Open the chat where this came up"
                      >
                        From &ldquo;{fact.source.title}&rdquo;
                      </button>
                    )}
                  </li>
                ))}
              </ul>
            </div>
          );
        })}
      {facts !== null && facts.length > 0 && (
        <footer className="memory-footer">
          <button
            className="link-button memory-delete"
            onClick={() => {
              if (
                window.confirm(
                  "Forget everything I know about you? This permanently deletes all remembered facts and chat summaries. Your chats stay. This cannot be undone.",
                )
              ) {
                void wipeAll();
              }
            }}
          >
            Forget everything
          </button>
        </footer>
      )}
    </section>
  );
}
