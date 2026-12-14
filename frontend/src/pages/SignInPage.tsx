import { useState } from "react";
import { Navigate, useNavigate, useSearchParams } from "react-router-dom";
import { AuthForm } from "../components/AuthForm";
import { useAuth } from "../state/auth";
import { SHARE_TOKEN, startChatWith, startChatWithShared } from "../state/startChat";

interface SignInPageProps {
  mode: "login" | "register";
  /** A message to show above the form, e.g. after a password reset. */
  notice?: string;
}

/** Sign in or join, then go where the person was heading: to the character they were meeting, or their chats. */
export function SignInPage({ mode, notice }: SignInPageProps): React.JSX.Element {
  const { state, signIn } = useAuth();
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const [entering, setEntering] = useState(false);
  // Only ever a character's slug, so the address cannot send anyone somewhere else.
  const slug = /^[a-z-]{1,64}$/.test(params.get("with") ?? "") ? params.get("with") : null;
  // Or a shared character's link token (S5.2); likewise never an address.
  const share = SHARE_TOKEN.test(params.get("share") ?? "") ? params.get("share") : null;

  if (state.status === "signedIn" && !entering) return <Navigate to="/chats" replace />;

  return (
    <div className="page">
      {notice && (
        <p className="muted" role="status">
          {notice}
        </p>
      )}
      <AuthForm
        initialMode={mode}
        onSignedIn={(user) => {
          setEntering(true);
          signIn(user);
          const heading = share
            ? startChatWithShared(share).then((id) => `/chat/${id}`)
            : slug
              ? startChatWith(slug).then((id) => `/chat/${id}`)
              : Promise.resolve("/chats");
          // If the chat cannot be opened the account still exists: back to the shared page (which explains why, e.g.
          // the free character is used up), or their chats, rather than an error.
          const fallback = share ? `/shared/${share}` : "/chats";
          void heading.catch(() => fallback).then((to) => navigate(to, { replace: true }));
        }}
        onContinueAnonymously={() => navigate(slug ? `/try/${slug}` : share ? `/shared/${share}` : "/")}
        onOpenLegal={() => window.open("/legal", "_blank", "noopener")}
      />
    </div>
  );
}
