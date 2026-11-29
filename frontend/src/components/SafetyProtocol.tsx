import { useEffect, useState } from "react";
import { getCrisisProtocol, type CrisisProtocol } from "../api/safetyClient";
import { useDisclosures } from "../hooks/useDisclosures";
import { renderMarkdown } from "./markdown";

interface SafetyProtocolProps {
  onClose: () => void;
}

/** "About and safety": what this app is, who it is for, and the crisis protocol SB 243 requires us to publish. */
export function SafetyProtocol({ onClose }: SafetyProtocolProps): React.JSX.Element {
  const disclosures = useDisclosures();
  const [protocol, setProtocol] = useState<CrisisProtocol | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    getCrisisProtocol()
      .then(setProtocol)
      .catch((err: unknown) => setError(err instanceof Error ? err.message : "Could not load the protocol."));
  }, []);

  return (
    <section className="memory-panel protocol" aria-label="About and safety">
      <header className="memory-header">
        <h2>About and safety</h2>
        <button className="link-button" onClick={onClose}>
          Close
        </button>
      </header>
      {/* The most important line is never behind a network call. */}
      <p className="protocol-urgent">
        <strong>In immediate danger, or thinking of ending your life: call or text 988 (US, 24/7) or call 911.</strong>{" "}
        Elsewhere: findahelpline.com
      </p>
      <p>
        <strong>{disclosures.ai_notice}</strong> {disclosures.suitability_notice}
      </p>
      {disclosures.markdown && renderMarkdown(disclosures.markdown)}
      <hr />
      <h2 className="protocol-title">{protocol?.title ?? "Crisis support and safety protocol"}</h2>
      {error && <div className="chat-error">{error}</div>}
      {protocol === null && !error && <p className="auth-hint">Loading…</p>}
      {protocol !== null && renderMarkdown(protocol.markdown)}
    </section>
  );
}
