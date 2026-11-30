import { useEffect, useState } from "react";
import { deleteCompanion, listCompanions } from "../api/companionClient";

interface DeleteCompanionProps {
  companionId: string;
  onDeleted: () => void;
}

/** Remove a companion for good. Asks for their name, because their chats and memory go with them. */
export function DeleteCompanion({ companionId, onDeleted }: DeleteCompanionProps): React.JSX.Element | null {
  const [name, setName] = useState<string | null>(null);
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    listCompanions()
      .then((all) => {
        if (!cancelled) setName(all.find((c) => c.id === companionId)?.name ?? null);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [companionId]);

  if (name === null) return null;
  const remove = async (): Promise<void> => {
    setBusy(true);
    setError(null);
    try {
      await deleteCompanion(companionId);
      onDeleted();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Something went wrong.");
      setBusy(false);
    }
  };

  return (
    <section className="memory-panel" aria-label="Remove this companion">
      <div className="account-danger">
        <p>Removing {name} deletes your chats with them and everything they remember. This cannot be undone.</p>
        <label>
          Type {name} to confirm
          <input value={typed} onChange={(e) => setTyped(e.target.value)} autoComplete="off" />
        </label>
        {error && <div className="chat-error" role="alert">{error}</div>}
        <button className="billing-cancel" disabled={busy || typed.trim() !== name} onClick={() => void remove()}>
          Remove {name}
        </button>
      </div>
    </section>
  );
}
