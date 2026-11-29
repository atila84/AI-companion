import { useCallback, useEffect, useState } from "react";
import { getCurrentUser, logout } from "./api/authClient";
import { closeSession, createSession, deleteSession, listSessions, renameSession } from "./api/sessionClient";
import { AuthForm } from "./components/AuthForm";
import { takeResetToken, takeVerifyToken } from "./api/resetLink";
import { verifyEmail } from "./api/authClient";
import { VerifyEmailBanner } from "./components/VerifyEmailBanner";
import { ResetPasswordForm } from "./components/ResetPasswordForm";
import { AccountPanel } from "./components/AccountPanel";
import { BillingPanel } from "./components/BillingPanel";
import { CompanionPanel } from "./components/CompanionPanel";
import { clearModelSelection } from "./hooks/useModelSelection";
import { useBreakReminder } from "./hooks/useBreakReminder";
import { useDisclosures } from "./hooks/useDisclosures";
import { TermsUpdateBanner } from "./components/TermsUpdateBanner";
import { LegalPanel } from "./components/LegalPanel";
import { SafetyProtocol } from "./components/SafetyProtocol";
import { MemoryPanel } from "./components/MemoryPanel";
import { ChatWindow } from "./components/ChatWindow";
import { SessionSidebar } from "./components/SessionSidebar";
import type { ChatSession, User } from "./types/chat";

type AuthState = { status: "loading" } | { status: "anonymous" } | { status: "signedIn"; user: User } | { status: "guest" };

export function App(): React.JSX.Element {
  const [auth, setAuth] = useState<AuthState>({ status: "loading" });
  const [sessions, setSessions] = useState<ChatSession[]>([]);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [panel, setPanel] = useState<"memory" | "companion" | "billing" | "account" | null>(null);
  // The crisis protocol is reachable from every screen, signed in or not.
  const [showProtocol, setShowProtocol] = useState(false);
  const [showLegal, setShowLegal] = useState(false);
  // A reset link opens the app at `/?reset_token=...`. The token is taken out of the address bar at once, so it does
  // not linger in history, a screenshot, or a Referer header.
  const [resetToken, setResetToken] = useState<string | null>(() => takeResetToken());
  const [resetDone, setResetDone] = useState(false);
  const [verifyNotice, setVerifyNotice] = useState<string | null>(null);
  const disclosures = useDisclosures();
  const breakReminder = useBreakReminder();

  // On load: confirm the address if the page was opened from a verification link, then find out whether the
  // browser still holds a valid session (after, so the user it returns already shows as verified).
  useEffect(() => {
    const token = takeVerifyToken();
    const confirmed: Promise<void> = token
      ? verifyEmail(token).then(
          () => setVerifyNotice("Thanks, your email address is confirmed."),
          () => setVerifyNotice("That confirmation link has expired or was already used. Sign in and ask for a new one."),
        )
      : Promise.resolve();
    void confirmed
      .then(() => getCurrentUser())
      .then((user) => setAuth(user ? { status: "signedIn", user } : { status: "anonymous" }))
      .catch(() => setAuth({ status: "anonymous" }));
  }, []);

  const refreshSessions = useCallback(async (): Promise<ChatSession[]> => {
    const list = await listSessions();
    setSessions(list);
    return list;
  }, []);

  // Once signed in: load the chats, and make sure there is one to type into.
  useEffect(() => {
    if (auth.status !== "signedIn") return;
    let cancelled = false;
    (async () => {
      try {
        let list = await refreshSessions();
        if (list.length === 0) {
          await createSession();
          list = await refreshSessions();
        }
        if (!cancelled) setActiveId((current) => current ?? list[0]?.id ?? null);
      } catch (err) {
        if (!cancelled) setError(err instanceof Error ? err.message : "Could not load your chats.");
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [auth.status, refreshSessions]);

  // Leaving a chat (switching, signing out, closing the page) asks the server to summarise it.
  useEffect(() => {
    if (activeId === null) return;
    const onPageHide = (): void => void closeSession(activeId);
    window.addEventListener("pagehide", onPageHide);
    return () => window.removeEventListener("pagehide", onPageHide);
  }, [activeId]);

  const handleSelect = (id: string): void => {
    setPanel(null);
    if (activeId !== null && id !== activeId) void closeSession(activeId);
    setActiveId(id);
  };

  const run = async (action: () => Promise<void>): Promise<void> => {
    setError(null);
    try {
      await action();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Something went wrong.");
    }
  };

  const handleNew = (): Promise<void> =>
    run(async () => {
      if (activeId !== null) void closeSession(activeId);
      const created = await createSession();
      await refreshSessions();
      setPanel(null);
      setActiveId(created.id);
    });

  const handleRename = (id: string, title: string): Promise<void> =>
    run(async () => {
      await renameSession(id, title);
      await refreshSessions();
    });

  const handleDelete = (id: string): Promise<void> =>
    run(async () => {
      await deleteSession(id);
      let list = await refreshSessions();
      if (list.length === 0) {
        await createSession();
        list = await refreshSessions();
      }
      setActiveId((current) => (current === id ? (list[0]?.id ?? null) : current));
    });

  const handleSignOut = (): Promise<void> =>
    run(async () => {
      if (activeId !== null) await closeSession(activeId);
      await logout();
      clearModelSelection();
      setSessions([]);
      setActiveId(null);
      setAuth({ status: "anonymous" });
    });

  return (
    <main className="app">
      <header className="app-header">
        <h1>AI Companion</h1>
        <p className="disclosure">
          {disclosures.ai_notice}{" "}
          <button className="link-button" onClick={() => setShowProtocol(true)}>
            About and safety
          </button>
          {" "}
          <button className="link-button" onClick={() => setShowLegal(true)}>
            Terms &amp; Privacy
          </button>
          {auth.status === "signedIn" && (
            <>
              {" "}
              <button
                className="link-button"
                onClick={() => {
                  // One click from any screen, including the safety page and the memory screen.
                  setShowProtocol(false);
                  setPanel("billing");
                }}
              >
                Plan &amp; billing
              </button>
            </>
          )}
        </p>
      </header>

      {breakReminder.visible && (
        <div className="break-reminder" role="status">
          <span>You have been chatting for a while. Maybe stretch, get some water, or take a break.</span>
          <button className="link-button" onClick={breakReminder.dismiss}>
            Dismiss
          </button>
        </div>
      )}

      {showLegal && <LegalPanel onClose={() => setShowLegal(false)} />}
      {showProtocol && <SafetyProtocol onClose={() => setShowProtocol(false)} />}

      {!showProtocol && !showLegal && auth.status === "loading" && <p className="auth-hint">Loading…</p>}

      {!showProtocol && !showLegal && resetToken !== null && (
        <ResetPasswordForm
          token={resetToken}
          onDone={() => {
            setResetToken(null);
            setResetDone(true);
          }}
          onCancel={() => setResetToken(null)}
        />
      )}

      {!showProtocol && !showLegal && resetToken === null && auth.status === "anonymous" && (
        <>
          {resetDone && (
            <p className="auth-hint" role="status">
              Your password was changed. Sign in with the new one.
            </p>
          )}
        <AuthForm
          onSignedIn={(user) => setAuth({ status: "signedIn", user })}
          onContinueAnonymously={() => setAuth({ status: "guest" })}
          onOpenLegal={() => setShowLegal(true)}
        />
        </>
      )}

      {!showProtocol && !showLegal && auth.status === "guest" && (
        <>
          <p className="auth-hint">
            Chatting without an account: nothing is saved.{" "}
            <button className="link-button" onClick={() => setAuth({ status: "anonymous" })}>
              Sign in to keep your chats
            </button>
          </p>
          <ChatWindow
            sessionId={null}
            onOpenProtocol={() => setShowProtocol(true)}
            onActivity={breakReminder.noteActivity}
          />
        </>
      )}

      {verifyNotice && (
        <div className="chat-error" role="status">
          {verifyNotice}
        </div>
      )}
      {auth.status === "signedIn" && !auth.user.email_verified && <VerifyEmailBanner email={auth.user.email} />}
      {auth.status === "signedIn" && <TermsUpdateBanner onRead={() => setShowLegal(true)} />}
      {!showProtocol && !showLegal && auth.status === "signedIn" && (
        <div className="workspace">
          <SessionSidebar
            sessions={sessions}
            activeId={activeId}
            email={auth.user.email}
            onSelect={handleSelect}
            onNew={handleNew}
            onRename={handleRename}
            onDelete={handleDelete}
            onSignOut={handleSignOut}
            onOpenMemory={() => setPanel("memory")}
            onOpenCompanion={() => setPanel("companion")}
            onOpenBilling={() => setPanel("billing")}
            onOpenAccount={() => setPanel("account")}
            usageKey={sessions.map((s) => s.last_message_at).join("|")}
          />
          <div className="workspace-main">
            {error && <div className="chat-error">{error}</div>}
            {panel === "memory" && <MemoryPanel onClose={() => setPanel(null)} onOpenSession={handleSelect} />}
            {panel === "companion" && <CompanionPanel onClose={() => setPanel(null)} />}
            {panel === "billing" && <BillingPanel onClose={() => setPanel(null)} />}
            {panel === "account" && (
              <AccountPanel
                user={auth.user}
                onClose={() => setPanel(null)}
                onSignedOut={() => {
                  setSessions([]);
                  setActiveId(null);
                  setPanel(null);
                  setAuth({ status: "anonymous" });
                }}
                onDeleted={() => {
                  // The server has ended the session; go back to the start rather than leave a signed-in shell.
                  setSessions([]);
                  setActiveId(null);
                  setPanel(null);
                  setAuth({ status: "anonymous" });
                }}
              />
            )}
            {panel === null && activeId !== null && (
              <ChatWindow
                key={activeId}
                sessionId={activeId}
                onTurnComplete={() => void refreshSessions().catch(() => undefined)}
                onOpenProtocol={() => setShowProtocol(true)}
                onActivity={breakReminder.noteActivity}
              />
            )}
          </div>
        </div>
      )}
    </main>
  );
}
