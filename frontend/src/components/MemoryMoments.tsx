import { useEffect, useRef, useState } from "react";
import { deleteFact, getMemoryEnabled, listFacts, updateFact } from "../api/memoryClient";
import type { MemoryFact } from "../types/chat";

interface MemoryMomentsProps {
  companionId: string;
  companionName: string;
  sessionId: string;
  /** Goes up by one each time a reply finishes. */
  turns: number;
}

/** When to look after a reply. Learning happens in the background and takes as long as the model takes. */
export const LOOK_AFTER_MS = [1500, 4000, 9000, 18000];

const stamp = (fact: MemoryFact): string => `${fact.id}:${fact.value}`;

/**
 * Shows what the companion has just learned in this chat, where it can be corrected or forgotten on the spot.
 *
 * It only ever looks at stored facts, after the reply, so it can never slow a reply down; and any failure means
 * nothing is shown.
 */
export function MemoryMoments({ companionId, companionName, sessionId, turns }: MemoryMomentsProps): React.JSX.Element | null {
  const known = useRef<Set<string> | null>(null);
  const [fresh, setFresh] = useState<MemoryFact[]>([]);
  const [editing, setEditing] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const [error, setError] = useState<string | null>(null);

  // What was known when the chat was opened is not news.
  useEffect(() => {
    let cancelled = false;
    known.current = null;
    setFresh([]);
    listFacts(companionId)
      .then((facts) => {
        if (!cancelled) known.current = new Set(facts.map(stamp));
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [companionId, sessionId]);

  useEffect(() => {
    if (turns === 0) return;
    let cancelled = false;
    const look = async (): Promise<void> => {
      if (known.current === null || !(await getMemoryEnabled(companionId))) return;
      const facts = await listFacts(companionId);
      if (cancelled || known.current === null) return;
      const news = facts.filter((f) => f.source?.id === sessionId && !known.current?.has(stamp(f)));
      facts.forEach((f) => known.current?.add(stamp(f)));
      if (news.length > 0) setFresh((shown) => [...shown.filter((s) => !news.some((n) => n.id === s.id)), ...news].slice(-3));
    };
    const timers = LOOK_AFTER_MS.map((ms) => setTimeout(() => void look().catch(() => undefined), ms));
    return () => {
      cancelled = true;
      timers.forEach(clearTimeout);
    };
  }, [turns, companionId, sessionId]);

  const run = async (action: () => Promise<void>): Promise<void> => {
    setError(null);
    try {
      await action();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Something went wrong.");
    }
  };

  const save = (fact: MemoryFact): Promise<void> =>
    run(async () => {
      const value = draft.trim();
      setEditing(null);
      if (!value || value === fact.value) return;
      const saved = await updateFact(fact.id, value, companionId);
      setFresh((shown) => shown.map((f) => (f.id === saved.id ? saved : f)));
    });

  const forget = (fact: MemoryFact): Promise<void> =>
    run(async () => {
      await deleteFact(fact.id, companionId);
      setFresh((shown) => shown.filter((f) => f.id !== fact.id));
    });

  if (fresh.length === 0) return null;
  return (
    <div className="moments" role="status" aria-label="Just remembered">
      {fresh.map((fact) => (
        <div key={fact.id} className="moment">
          <span>
            {companionName} will remember: {fact.key.replace(/_/g, " ")},{" "}
            {editing === fact.id ? (
              <input aria-label="Memory" value={draft} maxLength={500} autoFocus onChange={(e) => setDraft(e.target.value)} />
            ) : (
              <mark>{fact.value}</mark>
            )}
          </span>
          {editing === fact.id ? (
            <button className="link-button" onClick={() => void save(fact)}>Save</button>
          ) : (
            <button
              className="link-button"
              onClick={() => {
                setEditing(fact.id);
                setDraft(fact.value);
              }}
            >
              Edit
            </button>
          )}
          <button className="link-button" onClick={() => void forget(fact)}>Forget</button>
        </div>
      ))}
      {error && <span className="chat-error">{error}</span>}
    </div>
  );
}
