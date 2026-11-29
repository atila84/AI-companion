import { useEffect, useState } from "react";
import { getCompanion, listStarters, updateCompanion, type CompanionChanges } from "../api/companionClient";
import type { Companion, CompanionMode, Persona } from "../types/chat";

const MODE_LABELS: Record<CompanionMode, string> = {
  companionship: "Companionship",
  roleplay: "Roleplay",
  intimate: "Romantic / intimate (18+)",
};

const ADULTS_ONLY =
  "This is for adults only and can include sexual content. Are you 18 or older, and do you want to continue?";

interface CompanionPanelProps {
  onClose: () => void;
}

/** Choose who your companion is: a starter persona, a name, and a conversation mode. */
export function CompanionPanel({ onClose }: CompanionPanelProps): React.JSX.Element {
  const [companion, setCompanion] = useState<Companion | null>(null);
  const [starters, setStarters] = useState<Persona[]>([]);
  const [name, setName] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    let cancelled = false;
    Promise.all([getCompanion(), listStarters()])
      .then(([mine, personas]) => {
        if (cancelled) return;
        setCompanion(mine);
        setName(mine.name);
        setStarters(personas);
      })
      .catch((err: unknown) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "Could not load your companion.");
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const save = async (changes: CompanionChanges): Promise<void> => {
    if (companion === null) return;
    setError(null);
    setSaving(true);
    try {
      const saved = await updateCompanion(companion.id, changes);
      setCompanion(saved);
      setName(saved.name);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Something went wrong.");
    } finally {
      setSaving(false);
    }
  };

  /** Anything that enters the intimate tier needs an explicit yes first. */
  const confirmAdult = (): boolean => window.confirm(ADULTS_ONLY);

  const pick = (persona: Persona): void => {
    if (companion === null || persona.id === companion.persona.id) return;
    if (persona.default_mode === "intimate") {
      // The server never enters the intimate tier on a persona pick alone, so ask, then request it explicitly.
      if (!confirmAdult()) return;
      void save({ persona_id: persona.id, mode: "intimate" });
      return;
    }
    void save({ persona_id: persona.id });
  };

  const changeMode = (mode: CompanionMode): void => {
    if (mode === "intimate" && !confirmAdult()) return;
    void save({ mode });
  };

  const rename = (): void => {
    const trimmed = name.trim();
    if (companion !== null && trimmed && trimmed !== companion.name) void save({ name: trimmed });
    else if (companion !== null) setName(companion.name);
  };

  return (
    <section className="memory-panel" aria-label="Your companion">
      <header className="memory-header">
        <h2>Your companion</h2>
        <button className="link-button" onClick={onClose}>
          Back to chat
        </button>
      </header>
      {error && <div className="chat-error">{error}</div>}
      {companion === null && !error && <p className="auth-hint">Loading…</p>}
      {companion !== null && (
        <>
          <div className="companion-fields">
            <label>
              Name
              <input
                value={name}
                maxLength={80}
                disabled={saving}
                onChange={(e) => setName(e.target.value)}
                onBlur={rename}
                onKeyDown={(e) => {
                  if (e.key === "Enter") e.currentTarget.blur();
                }}
              />
            </label>
            <label>
              Mode
              <select value={companion.mode} disabled={saving} onChange={(e) => changeMode(e.target.value as CompanionMode)}>
                {(Object.keys(MODE_LABELS) as CompanionMode[]).map((mode) => (
                  <option key={mode} value={mode}>
                    {MODE_LABELS[mode]}
                  </option>
                ))}
              </select>
            </label>
          </div>
          <h3 className="companion-heading">Who they are</h3>
          <ul className="persona-list">
            {starters.map((persona) => {
              const current = persona.id === companion.persona.id;
              return (
                <li key={persona.id} className={current ? "persona persona--current" : "persona"}>
                  <button className="persona-card" disabled={saving} onClick={() => pick(persona)} aria-pressed={current}>
                    <span className="persona-name">
                      {persona.name}
                      {persona.default_mode === "intimate" && <span className="memory-badge">18+</span>}
                      {current && <span className="memory-badge">Current</span>}
                    </span>
                    <span className="persona-blurb">{persona.backstory || "A supportive, honest companion. The classic."}</span>
                    {persona.personality && <span className="persona-blurb">{persona.personality}</span>}
                  </button>
                </li>
              );
            })}
          </ul>
          <p className="auth-hint">Your memories stay with you whichever persona you pick.</p>
        </>
      )}
    </section>
  );
}
