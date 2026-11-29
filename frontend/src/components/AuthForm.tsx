import { useState } from "react";
import type { FormEvent } from "react";
import { login, register, requestPasswordReset } from "../api/authClient";
import { ApiError } from "../api/http";
import { useDisclosures } from "../hooks/useDisclosures";
import type { User } from "../types/chat";

interface AuthFormProps {
  onSignedIn: (user: User) => void;
  /** Chat without an account. Nothing is saved. */
  onContinueAnonymously: () => void;
}

/** Sign in or create an account. Registration also signs the user in. */
export function AuthForm({ onSignedIn, onContinueAnonymously }: AuthFormProps): React.JSX.Element {
  const [mode, setMode] = useState<"login" | "register" | "forgot">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const disclosures = useDisclosures();

  const [sent, setSent] = useState(false);

  const submit = async (event: FormEvent): Promise<void> => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      if (mode === "forgot") {
        await requestPasswordReset(email.trim());
        setSent(true); // the same message whether or not the address has an account
        return;
      }
      const user = await (mode === "login" ? login : register)(email.trim(), password);
      onSignedIn(user);
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setError("An account with this email already exists. Try signing in.");
      } else if (err instanceof ApiError && err.status === 401) {
        setError("Wrong email or password.");
      } else {
        setError(err instanceof Error ? err.message : "Something went wrong.");
      }
    } finally {
      setBusy(false);
    }
  };

  if (mode === "forgot") {
    return (
      <form className="auth-form" onSubmit={submit}>
        <h2>Reset your password</h2>
        {sent ? (
          // Deliberately the same wording whether or not the address has an account.
          <p className="auth-hint" role="status">
            If that address has an account, we have sent it a link to choose a new password. It works once and expires soon.
          </p>
        ) : (
          <>
            <p className="auth-hint">Enter your email and we will send you a link to choose a new password.</p>
            <label>
              Email
              <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="email" required />
            </label>
            {error && <div className="chat-error">{error}</div>}
            <button type="submit" disabled={busy}>
              Send me a link
            </button>
          </>
        )}
        <button
          type="button"
          className="link-button"
          onClick={() => {
            setMode("login");
            setSent(false);
            setError(null);
          }}
        >
          Back to sign in
        </button>
      </form>
    );
  }

  return (
    <form className="auth-form" onSubmit={submit}>
      <h2>{mode === "login" ? "Sign in" : "Create account"}</h2>
      <label>
        Email
        <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="email" required />
      </label>
      <label>
        Password
        <input
          type="password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          autoComplete={mode === "login" ? "current-password" : "new-password"}
          minLength={mode === "register" ? 12 : undefined}
          required
        />
      </label>
      {mode === "register" && <p className="auth-hint">At least 12 characters.</p>}
      {/* Before anyone creates an account they are told what this is and who it is not for (SB 243). */}
      {mode === "register" && (
        <p className="auth-hint auth-suitability">
          <strong>{disclosures.ai_notice}</strong> {disclosures.suitability_notice}
        </p>
      )}
      {error && <div className="chat-error">{error}</div>}
      <button type="submit" disabled={busy}>
        {mode === "login" ? "Sign in" : "Create account"}
      </button>
      <button
        type="button"
        className="link-button"
        onClick={() => {
          setMode(mode === "login" ? "register" : "login");
          setError(null);
        }}
      >
        {mode === "login" ? "Need an account? Create one" : "Have an account? Sign in"}
      </button>
      {mode === "login" && (
        <button
          type="button"
          className="link-button"
          onClick={() => {
            setMode("forgot");
            setError(null);
          }}
        >
          Forgot password?
        </button>
      )}
      <button type="button" className="link-button" onClick={onContinueAnonymously}>
        Continue without saving
      </button>
    </form>
  );
}
