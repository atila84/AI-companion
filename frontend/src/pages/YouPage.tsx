import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { logout } from "../api/authClient";
import { UsageMeter } from "../components/UsageMeter";
import { clearModelSelection } from "../hooks/useModelSelection";
import { useAuth } from "../state/auth";

/** The account's front page. */
export function YouPage(): React.JSX.Element {
  const { state, forget } = useAuth();
  const navigate = useNavigate();
  const [error, setError] = useState<string | null>(null);

  const signOut = async (): Promise<void> => {
    try {
      await logout();
      clearModelSelection();
      forget();
      navigate("/");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not sign you out.");
    }
  };

  return (
    <div className="page page--narrow">
      <h1 className="page-title">You</h1>
      {state.status === "signedIn" && <p className="muted">{state.user.email}</p>}
      {error && <p className="chat-error" role="alert">{error}</p>}
      <UsageMeter refreshKey="you" />
      <nav className="you-links" aria-label="Account">
        <Link className="button" to="/account">Account and data</Link>
        <Link className="button" to="/billing">Plan and billing</Link>
        <Link className="button" to="/safety">About and safety</Link>
        <Link className="button" to="/legal">Terms and privacy</Link>
        <button onClick={() => void signOut()}>Sign out</button>
      </nav>
    </div>
  );
}
