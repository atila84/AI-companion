import { useState } from "react";
import type { FormEvent } from "react";
import { MIN_PASSWORD_LENGTH, resetPassword } from "../api/authClient";

interface ResetPasswordFormProps {
  /** The token from the emailed link. */
  token: string;
  /** Called once the password is changed, so the app can show the sign-in form. */
  onDone: () => void;
  /** Called when the person gives up (goes back to sign in). */
  onCancel: () => void;
}

/** Choose a new password with the link from the email. */
export function ResetPasswordForm({ token, onDone, onCancel }: ResetPasswordFormProps): React.JSX.Element {
  const [password, setPassword] = useState("");
  const [again, setAgain] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (event: FormEvent): Promise<void> => {
    event.preventDefault();
    setError(null);
    if (password !== again) {
      setError("The two passwords do not match.");
      return;
    }
    setBusy(true);
    try {
      await resetPassword(token, password);
      onDone();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Something went wrong.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <form className="auth-form" onSubmit={submit}>
      <h2>Choose a new password</h2>
      <label>
        New password
        <input
          type="password"
          value={password}
          minLength={MIN_PASSWORD_LENGTH}
          autoComplete="new-password"
          onChange={(e) => setPassword(e.target.value)}
          required
        />
      </label>
      <label>
        New password again
        <input
          type="password"
          value={again}
          minLength={MIN_PASSWORD_LENGTH}
          autoComplete="new-password"
          onChange={(e) => setAgain(e.target.value)}
          required
        />
      </label>
      <p className="auth-hint">At least {MIN_PASSWORD_LENGTH} characters. You will be signed out everywhere and asked to sign in again.</p>
      {error && <div className="chat-error">{error}</div>}
      <button type="submit" disabled={busy}>
        Change password
      </button>
      <button type="button" className="link-button" onClick={onCancel}>
        Back to sign in
      </button>
    </form>
  );
}
