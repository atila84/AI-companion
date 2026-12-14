import { useEffect, useState } from "react";
import {
  createPersona,
  deletePersona,
  getCompanion,
  listMyPersonas,
  listStarters,
  sharePersona,
  shareUrl,
  unsharePersona,
  updateCompanion,
  updatePersona,
  type CompanionChanges,
  type PersonaDraft,
} from "../api/companionClient";
import { getAgeStatus, startAgeVerification, type AgeState } from "../api/ageClient";
import { ApiError } from "../api/http";
import { PersonaForm } from "./PersonaForm";
import type { Companion, CompanionMode, Persona } from "../types/chat";

const MODE_LABELS: Record<CompanionMode, string> = {
  companionship: "Companionship",
  roleplay: "Roleplay",
  intimate: "Romantic / intimate (18+)",
};

interface CompanionPanelProps {
  /** Which companion; the first when omitted. */
  companionId?: string;
  onClose: () => void;
}

/** Choose who your companion is: a starter persona, a name, and a conversation mode. */
export function CompanionPanel({ companionId, onClose }: CompanionPanelProps): React.JSX.Element {
  const [companion, setCompanion] = useState<Companion | null>(null);
  const [starters, setStarters] = useState<Persona[]>([]);
  const [mine, setMine] = useState<Persona[]>([]);
  const [editing, setEditing] = useState<Persona | "new" | null>(null);
  const [name, setName] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  // Set when the server refused a change because it needs a verified adult; holds the change to retry.
  const [gate, setGate] = useState<{ changes: CompanionChanges; state: AgeState } | null>(null);
  // The user's standing with age verification, shown at the bottom so it can be started without being refused first.
  const [ageState, setAgeState] = useState<AgeState | null>(null);

  useEffect(() => {
    let cancelled = false;
    getAgeStatus()
      .then((status) => {
        if (!cancelled) setAgeState(status.state);
      })
      .catch(() => undefined);
    Promise.all([getCompanion(companionId), listStarters(), listMyPersonas()])
      .then(([current, personas, own]) => {
        if (cancelled) return;
        setCompanion(current);
        setName(current.name);
        setStarters(personas);
        setMine(own);
      })
      .catch((err: unknown) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "Could not load your companion.");
      });
    return () => {
      cancelled = true;
    };
  }, [companionId]);

  const save = async (changes: CompanionChanges): Promise<void> => {
    if (companion === null) return;
    setError(null);
    setSaving(true);
    try {
      const saved = await updateCompanion(companion.id, changes);
      setCompanion(saved);
      setName(saved.name);
      setGate(null);
    } catch (err) {
      if (err instanceof ApiError && err.code === "age_verification_required") {
        // Not an error to show: offer the verification flow, and remember what the user was trying to do.
        const status = await getAgeStatus().catch(() => null);
        setGate({ changes, state: status?.state ?? "none" });
      } else {
        setError(err instanceof Error ? err.message : "Something went wrong.");
      }
    } finally {
      setSaving(false);
    }
  };

  /** Anything that enters the intimate tier needs an explicit yes first. */
  const attempt = async (action: () => Promise<void>): Promise<void> => {
    setError(null);
    try {
      await action();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Something went wrong.");
    }
  };

  const saveDraft = (draft: PersonaDraft): Promise<void> =>
    attempt(async () => {
      if (editing !== null && editing !== "new") {
        const saved = await updatePersona(editing.id, draft);
        setMine((list) => list.map((p) => (p.id === saved.id ? saved : p)));
        // The companion playing it changes at once, so refresh what we show.
        if (companion?.persona.id === saved.id) setCompanion(await getCompanion(companionId));
      } else {
        const saved = await createPersona(draft);
        setMine((list) => [...list, saved]);
      }
      setEditing(null);
    });

  /** Turn sharing on or off; the server says why when a character may not be public. */
  const toggleShare = (persona: Persona): Promise<void> =>
    attempt(async () => {
      const saved = persona.share_token ? await unsharePersona(persona.id) : await sharePersona(persona.id);
      setMine((list) => list.map((p) => (p.id === saved.id ? saved : p)));
    });

  const removePersona = (persona: Persona): Promise<void> =>
    attempt(async () => {
      await deletePersona(persona.id);
      setMine((list) => list.filter((p) => p.id !== persona.id));
    });

  /** Start (or re-check) verification from the standing section, with nothing to retry afterwards. */
  const verifyFromSettings = async (): Promise<void> => {
    setError(null);
    try {
      const status = ageState === "pending" ? await getAgeStatus() : await startAgeVerification();
      setAgeState(status.state);
      if (status.state !== "verified" && status.redirect_url) window.location.href = status.redirect_url;
    } catch (err) {
      setError(err instanceof Error ? err.message : "Something went wrong.");
    }
  };

  const verifyAge = async (): Promise<void> => {
    if (gate === null) return;
    setError(null);
    try {
      const status = gate.state === "pending" ? await getAgeStatus() : await startAgeVerification();
      setAgeState(status.state);
      if (status.state === "verified") {
        const retry = gate.changes;
        setGate(null);
        await save(retry); // the server now accepts what it refused a moment ago
      } else if (status.redirect_url) {
        window.location.href = status.redirect_url;
      } else {
        setGate({ ...gate, state: status.state });
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Something went wrong.");
    }
  };

  const pick = (persona: Persona): void => {
    if (companion === null || persona.id === companion.persona.id) return;
    if (persona.default_mode === "intimate") {
      // The server never enters the intimate tier on a persona pick alone: request it explicitly, and the
      // server will say if a verified adult is needed.
      void save({ persona_id: persona.id, mode: "intimate" });
      return;
    }
    void save({ persona_id: persona.id });
  };

  const changeMode = (mode: CompanionMode): void => {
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
      {gate !== null && (
        <div className="age-gate" role="alert">
          <strong>Verified adults only (18+)</strong>
          {gate.state === "unavailable" ? (
            <p>Age verification is not available yet, so 18+ features are switched off for everyone.</p>
          ) : (
            <>
              <p>
                {gate.state === "pending"
                  ? "Your age check is still in progress."
                  : gate.state === "failed"
                    ? "The last age check did not pass. You can try again."
                    : "To continue, verify that you are 18 or older. We only keep the result, never your documents."}
              </p>
              <button onClick={() => void verifyAge()}>{gate.state === "pending" ? "Check again" : "Verify my age"}</button>
            </>
          )}
          <button className="link-button" onClick={() => setGate(null)}>
            Not now
          </button>
        </div>
      )}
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
          <h3 className="companion-heading">Your own characters</h3>
          {mine.length > 0 && (
            <ul className="persona-list">
              {mine.map((persona) => {
                const current = persona.id === companion.persona.id;
                return (
                  <li key={persona.id} className={current ? "persona persona--current" : "persona"}>
                    <button className="persona-card" disabled={saving} onClick={() => pick(persona)} aria-pressed={current}>
                      <span className="persona-name">
                        {persona.name}
                        {current && <span className="memory-badge">Current</span>}
                      </span>
                      <span className="persona-blurb">{persona.backstory || persona.personality || persona.tone || "No description yet."}</span>
                    </button>
                    {persona.share_token && (
                      <div className="share-link">
                        <input readOnly aria-label={`Link to ${persona.name}`} value={shareUrl(persona.share_token)}
                          onFocus={(e) => e.currentTarget.select()} />
                        <button className="link-button" onClick={() => void navigator.clipboard?.writeText(shareUrl(persona.share_token ?? ""))}>
                          Copy link
                        </button>
                        <span className="small muted">Anyone with the link sees everything you wrote for them, but not who you are.</span>
                      </div>
                    )}
                    <div className="memory-actions">
                      <button className="link-button" onClick={() => setEditing(persona)}>
                        Edit
                      </button>
                      <button className="link-button" onClick={() => void toggleShare(persona)}>
                        {persona.share_token ? "Stop sharing" : "Share"}
                      </button>
                      <button
                        className="link-button memory-delete"
                        onClick={() => {
                          if (window.confirm(`Delete the character "${persona.name}"?`)) void removePersona(persona);
                        }}
                      >
                        Delete
                      </button>
                    </div>
                  </li>
                );
              })}
            </ul>
          )}
          {editing === null ? (
            <button className="link-button" onClick={() => setEditing("new")}>
              + Create your own character
            </button>
          ) : (
            <PersonaForm
              key={editing === "new" ? "new" : editing.id}
              initial={
                editing === "new"
                  ? undefined
                  : {
                      name: editing.name,
                      backstory: editing.backstory,
                      personality: editing.personality,
                      tone: editing.tone,
                      system_text: editing.system_text,
                    }
              }
              submitLabel={editing === "new" ? "Save character" : "Save changes"}
              onSubmit={saveDraft}
              onCancel={() => setEditing(null)}
            />
          )}
          <h3 className="companion-heading">Age verification</h3>
          <div className="age-status">
            {ageState === "verified" && <span>✓ Verified. You only need to do this once.</span>}
            {ageState === "unavailable" && <span>Not available yet: 18+ features are switched off.</span>}
            {ageState === "pending" && <span>Your age check is in progress.</span>}
            {ageState === "failed" && <span>The last age check did not pass.</span>}
            {ageState === "none" && <span>Not verified. Needed for 18+ modes and uncensored models.</span>}
            {(ageState === "none" || ageState === "failed" || ageState === "pending") && (
              <button className="link-button" onClick={() => void verifyFromSettings()}>
                {ageState === "pending" ? "Check again" : "Verify my age"}
              </button>
            )}
          </div>
          <p className="auth-hint">Your memories stay with you whichever persona you pick.</p>
        </>
      )}
    </section>
  );
}
