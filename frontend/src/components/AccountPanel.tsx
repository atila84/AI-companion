import { useState } from "react";
import { deleteMyAccount, exportMyData, type Proof } from "../api/accountClient";
import { MIN_PASSWORD_LENGTH, changePassword, logoutEverywhere } from "../api/authClient";
import type { User } from "../types/chat";

/** The word the user must type to arm the delete button: a deliberate speed bump for an irreversible act. */
export const CONFIRM_WORD = "DELETE";

interface AccountPanelProps {
  user: User;
  onClose: () => void;
  /** Called after "sign out everywhere", which ends this session too. */
  onSignedOut: () => void;
  /** Called after the account has been deleted, so the app can return to the sign-in screen. */
  onDeleted: () => void;
}

/** Hand the downloaded data to the browser as a file. */
function saveFile(blob: Blob, name: string): void {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  URL.revokeObjectURL(url);
}

/** Your account: download your data, or delete the account and everything in it. */
export function AccountPanel({ user, onClose, onSignedOut, onDeleted }: AccountPanelProps): React.JSX.Element {
  const [secret, setSecret] = useState("");
  const [typed, setTyped] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [nextAgain, setNextAgain] = useState("");

  // An account with a password proves ownership with it; a Google-only account retypes its email.
  const proof = (): Proof => (user.has_password ? { password: secret } : { confirm_email: secret });
  const proofLabel = user.has_password ? "Your password" : "Type your email to confirm";
  const ready = secret.trim().length > 0;

  const run = async (action: () => Promise<void>): Promise<void> => {
    setError(null);
    setNotice(null);
    setBusy(true);
    try {
      await action();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Something went wrong.");
    } finally {
      setBusy(false);
    }
  };

  const download = (): Promise<void> =>
    run(async () => {
      saveFile(await exportMyData(proof()), "my-data.json");
      setNotice("Your data was downloaded as my-data.json.");
    });

  const change = (): Promise<void> =>
    run(async () => {
      if (next !== nextAgain) throw new Error("The two new passwords do not match.");
      await changePassword(current, next);
      setCurrent("");
      setNext("");
      setNextAgain("");
      setNotice("Password changed. Every other device was signed out.");
    });

  const signOutEverywhere = (): Promise<void> =>
    run(async () => {
      await logoutEverywhere();
      onSignedOut();
    });

  const remove = (): Promise<void> =>
    run(async () => {
      await deleteMyAccount(proof());
      onDeleted();
    });

  return (
    <section className="memory-panel" aria-label="Your account">
      <header className="memory-header">
        <h2>Your account</h2>
        <button className="link-button" onClick={onClose}>
          Back to chat
        </button>
      </header>
      <p className="billing-current">
        Signed in as <strong>{user.email}</strong>
      </p>
      {error && <div className="chat-error">{error}</div>}
      {notice && <div className="auth-hint">{notice}</div>}

      <label className="account-proof">
        {proofLabel}
        <input
          type={user.has_password ? "password" : "email"}
          value={secret}
          autoComplete={user.has_password ? "current-password" : "email"}
          onChange={(e) => setSecret(e.target.value)}
        />
      </label>
      <p className="auth-hint">We ask again before anything that shows or removes everything.</p>

      {user.has_password && (
        <>
          <h3 className="companion-heading">Change your password</h3>
          <div className="account-fields">
            <label>
              Current password
              <input type="password" value={current} autoComplete="current-password" onChange={(e) => setCurrent(e.target.value)} />
            </label>
            <label>
              New password
              <input type="password" value={next} minLength={MIN_PASSWORD_LENGTH} autoComplete="new-password" onChange={(e) => setNext(e.target.value)} />
            </label>
            <label>
              New password again
              <input type="password" value={nextAgain} minLength={MIN_PASSWORD_LENGTH} autoComplete="new-password" onChange={(e) => setNextAgain(e.target.value)} />
            </label>
            <button disabled={busy || !current || next.length < MIN_PASSWORD_LENGTH || !nextAgain} onClick={() => void change()}>
              Change password
            </button>
          </div>
        </>
      )}

      <h3 className="companion-heading">Sign out everywhere</h3>
      <p className="auth-hint">Ends your session on every device, including this one. Useful if you lost a device or shared a computer.</p>
      <button disabled={busy} onClick={() => void signOutEverywhere()}>
        Sign out of all devices
      </button>

      <h3 className="companion-heading">Download your data</h3>
      <p className="auth-hint">
        Everything the app stores about you in one file: your chats, what your companion remembers, your characters, your
        billing history and more. It does not include your password or any keys.
      </p>
      <button disabled={busy || !ready} onClick={() => void download()}>
        Download my data
      </button>

      <h3 className="companion-heading">Delete your account</h3>
      <div className="account-danger">
        <p>
          This permanently deletes your account, every chat, everything your companion remembers and your characters. It
          cannot be undone. Any subscription is cancelled. Records of payments and safety referrals are kept without your
          identity.
        </p>
        <label>
          Type <strong>{CONFIRM_WORD}</strong> to confirm
          <input value={typed} onChange={(e) => setTyped(e.target.value)} autoComplete="off" />
        </label>
        <button className="billing-cancel" disabled={busy || !ready || typed !== CONFIRM_WORD} onClick={() => void remove()}>
          Delete my account
        </button>
      </div>
    </section>
  );
}
