import { useEffect, useState } from "react";
import { listFacts } from "../api/memoryClient";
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
  onClose: () => void;
  onOpenSession: (id: string) => void;
}

/** Everything the companion remembers about the user, grouped by category. */
export function MemoryPanel({ onClose, onOpenSession }: MemoryPanelProps): React.JSX.Element {
  const [facts, setFacts] = useState<MemoryFact[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    listFacts()
      .then((list) => {
        if (!cancelled) setFacts(list);
      })
      .catch((err: unknown) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "Could not load memory.");
      });
    return () => {
      cancelled = true;
    };
  }, []);

  return (
    <section className="memory-panel" aria-label="What your companion remembers">
      <header className="memory-header">
        <h2>What I remember about you</h2>
        <button className="link-button" onClick={onClose}>
          Back to chat
        </button>
      </header>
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
                      <span className="memory-value">{fact.value}</span>
                      {fact.pinned && (
                        <span className="memory-badge" title="Always remembered">
                          Pinned
                        </span>
                      )}
                      {fact.user_edited && <span className="memory-badge">Edited by you</span>}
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
    </section>
  );
}
