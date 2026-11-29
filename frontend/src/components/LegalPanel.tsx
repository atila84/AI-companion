import { useEffect, useState } from "react";
import { getLegal, type LegalDocuments } from "../api/legalClient";
import { renderMarkdown } from "./markdown";

/** The Terms of Service and Privacy Policy, readable by anyone, signed in or not. */
export function LegalPanel({ onClose }: { onClose: () => void }): React.JSX.Element {
  const [docs, setDocs] = useState<LegalDocuments | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    getLegal()
      .then(setDocs)
      .catch((err: unknown) => setError(err instanceof Error ? err.message : "Could not load the terms."));
  }, []);

  return (
    <section className="memory-panel protocol" aria-label="Terms and privacy">
      <header className="memory-header">
        <h2>Terms &amp; Privacy</h2>
        <button className="link-button" onClick={onClose}>
          Close
        </button>
      </header>
      {error && <div className="chat-error">{error}</div>}
      {docs === null && !error && <p className="auth-hint">Loading…</p>}
      {docs !== null && (
        <>
          <p className="auth-hint">Version {docs.version}</p>
          {renderMarkdown(docs.terms_markdown)}
          <hr />
          {renderMarkdown(docs.privacy_markdown)}
        </>
      )}
    </section>
  );
}
