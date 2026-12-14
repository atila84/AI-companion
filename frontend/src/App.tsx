import { useEffect, useMemo, useRef, useState } from "react";
import { Link, Navigate, NavLink, Outlet, Route, Routes, useLocation, useNavigate, useParams } from "react-router-dom";
import { getCurrentUser, verifyEmail } from "./api/authClient";
import { takeResetToken, takeVerifyToken } from "./api/resetLink";
import { AccountPanel } from "./components/AccountPanel";
import { BillingPanel } from "./components/BillingPanel";
import { CompanionPanel } from "./components/CompanionPanel";
import { DeleteCompanion } from "./components/DeleteCompanion";
import { LegalPanel } from "./components/LegalPanel";
import { MemoryPanel } from "./components/MemoryPanel";
import { ResetPasswordForm } from "./components/ResetPasswordForm";
import { SafetyProtocol } from "./components/SafetyProtocol";
import { TermsUpdateBanner } from "./components/TermsUpdateBanner";
import { VerifyEmailBanner } from "./components/VerifyEmailBanner";
import { useBreakReminder } from "./hooks/useBreakReminder";
import { useDisclosures } from "./hooks/useDisclosures";
import { ChatPage } from "./pages/ChatPage";
import { ChatsPage } from "./pages/ChatsPage";
import { CreatePage } from "./pages/CreatePage";
import { DiscoverPage } from "./pages/DiscoverPage";
import { NotFoundPage } from "./pages/NotFoundPage";
import { ProfilePage } from "./pages/ProfilePage";
import { SharedPage, SharedTryPage } from "./pages/SharedPage";
import { SignInPage } from "./pages/SignInPage";
import { TryPage } from "./pages/TryPage";
import { YouPage } from "./pages/YouPage";
import { AuthContext, useAuth, type Auth, type AuthState } from "./state/auth";
import { BRAND } from "./config";

/**
 * Keep the tab title of the page the visitor arrived on (prerendered for search engines, S5.1), and use the product
 * name once they move inside the app, so a character's title never sticks to another page.
 */
function useTitleAfterNavigation(): void {
  const { pathname } = useLocation();
  const first = useRef(pathname);
  useEffect(() => {
    if (pathname !== first.current) document.title = BRAND;
  }, [pathname]);
}

/** Pages that need an account. Waits for the session check so a reload never bounces a signed-in person. */
function Private(): React.JSX.Element {
  const { state } = useAuth();
  if (state.status === "loading") return <p className="page muted">Loading…</p>;
  return state.status === "signedIn" ? <Outlet /> : <Navigate to="/sign-in" replace />;
}

/** Back to where the person was, or their chats when they opened this page directly. */
function useBack(): () => void {
  const navigate = useNavigate();
  const { key } = useLocation();
  return () => (key === "default" ? void navigate("/") : void navigate(-1));
}

function MemoryRoute(): React.JSX.Element {
  const { companionId } = useParams();
  const navigate = useNavigate();
  return <MemoryPanel companionId={companionId} onClose={useBack()} onOpenSession={(id) => navigate(`/chat/${id}`)} />;
}

function CompanionRoute(): React.JSX.Element {
  const { companionId } = useParams();
  const navigate = useNavigate();
  const back = useBack();
  return (
    <>
      <CompanionPanel companionId={companionId} onClose={back} />
      {companionId && <DeleteCompanion companionId={companionId} onDeleted={() => navigate("/chats", { replace: true })} />}
    </>
  );
}

function AccountRoute(): React.JSX.Element {
  const { state, forget } = useAuth();
  const navigate = useNavigate();
  const back = useBack();
  if (state.status !== "signedIn") return <Navigate to="/sign-in" replace />;
  const leave = (): void => {
    forget();
    navigate("/");
  };
  return <AccountPanel user={state.user} onClose={back} onSignedOut={leave} onDeleted={leave} />;
}

/** Everything around a page: the AI notice, banners and navigation. The notice and billing are on every screen. */
function Shell({ verifyNotice }: { verifyNotice: string | null }): React.JSX.Element {
  const { state } = useAuth();
  const navigate = useNavigate();
  const disclosures = useDisclosures();
  const signedIn = state.status === "signedIn";
  return (
    <div className="shell">
      <header className="notice">
        <span>{disclosures.ai_notice}</span>
        <Link to="/safety">About and safety</Link>
        <Link to="/legal">Terms &amp; Privacy</Link>
        {signedIn && <Link to="/billing">Plan &amp; billing</Link>}
      </header>
      <div className="banners">
        {verifyNotice && <div className="chat-error" role="status">{verifyNotice}</div>}
        {signedIn && !state.user.email_verified && <VerifyEmailBanner email={state.user.email} />}
        {signedIn && <TermsUpdateBanner onRead={() => navigate("/legal")} />}
      </div>
      <div className="frame">
        <nav className="nav" aria-label="Main">
          <NavLink to="/" end>Discover</NavLink>
          <NavLink to="/chats">Chats</NavLink>
          <NavLink to="/create">Create</NavLink>
          <NavLink to="/you">You</NavLink>
        </nav>
        <main className="view">
          <Outlet />
        </main>
      </div>
    </div>
  );
}

export function App(): React.JSX.Element {
  const [state, setState] = useState<AuthState>({ status: "loading" });
  // A reset link opens the app at `/?reset_token=...`. The token is taken out of the address bar at once, so it does
  // not linger in history, a screenshot, or a Referer header.
  const [resetToken, setResetToken] = useState<string | null>(() => takeResetToken());
  const [resetDone, setResetDone] = useState(false);
  const [verifyNotice, setVerifyNotice] = useState<string | null>(null);
  const breakReminder = useBreakReminder();
  const navigate = useNavigate();
  useTitleAfterNavigation();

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
      .then((user) => setState(user ? { status: "signedIn", user } : { status: "anonymous" }))
      .catch(() => setState({ status: "anonymous" }));
  }, []);

  const auth = useMemo<Auth>(
    () => ({ state, signIn: (user) => setState({ status: "signedIn", user }), forget: () => setState({ status: "anonymous" }) }),
    [state],
  );
  const home = (): void => void navigate("/");

  return (
    <AuthContext.Provider value={auth}>
      {breakReminder.visible && (
        <div className="break-reminder" role="status">
          <span>You have been chatting for a while. Maybe stretch, get some water, or take a break.</span>
          <button className="link-button" onClick={breakReminder.dismiss}>
            Dismiss
          </button>
        </div>
      )}
      <Routes>
        <Route element={<Shell verifyNotice={verifyNotice} />}>
          <Route
            index
            element={
              resetToken !== null ? (
                <ResetPasswordForm
                  token={resetToken}
                  onDone={() => {
                    setResetToken(null);
                    setResetDone(true);
                    navigate("/sign-in");
                  }}
                  onCancel={() => setResetToken(null)}
                />
              ) : (
                <DiscoverPage />
              )
            }
          />
          <Route path="meet/:slug" element={<ProfilePage />} />
          <Route path="shared/:token" element={<SharedPage />} />
          <Route path="shared/:token/try" element={<SharedTryPage onActivity={breakReminder.noteActivity} />} />
          <Route path="try/:slug" element={<TryPage onActivity={breakReminder.noteActivity} />} />
          <Route
            path="sign-in"
            element={<SignInPage mode="login" notice={resetDone ? "Your password was changed. Sign in with the new one." : undefined} />}
          />
          <Route path="join" element={<SignInPage key="join" mode="register" />} />
          <Route path="safety" element={<SafetyProtocol onClose={home} />} />
          <Route path="legal" element={<LegalPanel onClose={home} />} />
          <Route element={<Private />}>
            <Route path="create" element={<CreatePage />} />
            <Route path="chats" element={<ChatsPage />} />
            <Route path="chat/:sessionId" element={<ChatPage onActivity={breakReminder.noteActivity} />} />
            <Route path="companion/:companionId" element={<CompanionRoute />} />
            <Route path="memory/:companionId" element={<MemoryRoute />} />
            <Route path="billing" element={<BillingPanel onClose={home} />} />
            <Route path="account" element={<AccountRoute />} />
            <Route path="you" element={<YouPage />} />
          </Route>
          <Route path="*" element={<NotFoundPage />} />
        </Route>
      </Routes>
    </AuthContext.Provider>
  );
}
