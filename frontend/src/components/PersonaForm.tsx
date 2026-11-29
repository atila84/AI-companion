import { useState } from "react";
import type { PersonaDraft } from "../api/companionClient";

const EMPTY: PersonaDraft = { name: "", backstory: "", personality: "", tone: "", system_text: "" };

interface PersonaFormProps {
  initial?: PersonaDraft;
  submitLabel: string;
  onSubmit: (draft: PersonaDraft) => Promise<void>;
  onCancel: () => void;
}

/** Write a character: who they are, how they behave and speak, and any extra instructions. */
export function PersonaForm({ initial = EMPTY, submitLabel, onSubmit, onCancel }: PersonaFormProps): React.JSX.Element {
  const [draft, setDraft] = useState<PersonaDraft>(initial);
  const [busy, setBusy] = useState(false);

  const set = (field: keyof PersonaDraft) => (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) =>
    setDraft((current) => ({ ...current, [field]: e.target.value }));

  const submit = async (e: React.FormEvent): Promise<void> => {
    e.preventDefault();
    setBusy(true);
    try {
      await onSubmit(draft);
    } finally {
      setBusy(false);
    }
  };

  return (
    <form className="persona-form" onSubmit={(e) => void submit(e)}>
      <label>
        Name
        <input value={draft.name} maxLength={80} required onChange={set("name")} />
      </label>
      <label>
        Backstory
        <textarea value={draft.backstory} maxLength={4000} rows={3} onChange={set("backstory")} placeholder="Who are they?" />
      </label>
      <label>
        Personality
        <textarea value={draft.personality} maxLength={4000} rows={2} onChange={set("personality")} placeholder="How do they behave?" />
      </label>
      <label>
        Tone
        <textarea value={draft.tone} maxLength={4000} rows={2} onChange={set("tone")} placeholder="How do they speak?" />
      </label>
      <label>
        Extra instructions
        <textarea value={draft.system_text} maxLength={4000} rows={3} onChange={set("system_text")} />
      </label>
      <p className="auth-hint">
        This is your character. It can shape how they talk, but it can never change the app&apos;s safety rules.
      </p>
      <div className="persona-form-actions">
        <button type="submit" disabled={busy || !draft.name.trim()}>
          {submitLabel}
        </button>
        <button type="button" className="link-button" onClick={onCancel}>
          Cancel
        </button>
      </div>
    </form>
  );
}
