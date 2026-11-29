import { useEffect, useState } from "react";
import { acceptLegal, getLegalStatus, type LegalStatus } from "../api/legalClient";

/** Asks a signed-in user to accept a new version of the Terms and Privacy Policy. Renders nothing when up to date. */
export function TermsUpdateBanner({ onRead }: { onRead: () => void }): React.JSX.Element | null {
  const [status, setStatus] = useState<LegalStatus | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    getLegalStatus()
      .then(setStatus)
      .catch(() => undefined); // never block the app because this check failed
  }, []);

  if (status === null || status.up_to_date) return null;

  async function accept(): Promise<void> {
    try {
      setStatus(await acceptLegal(status!.version));
    } catch {
      setError("Could not record your acceptance. Please try again.");
    }
  }

  return (
    <div className="chat-error" role="alert">
      Our Terms and Privacy Policy have been updated.{" "}
      <button className="link-button" onClick={onRead}>
        Read them
      </button>{" "}
      <button onClick={() => void accept()}>I accept</button>
      {error && <div>{error}</div>}
    </div>
  );
}
