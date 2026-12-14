import { useState } from "react";
import { Link, Navigate, useNavigate, useParams } from "react-router-dom";
import { ChatProblem } from "../components/ChatProblem";
import { ChatWindow } from "../components/ChatWindow";
import { Portrait } from "../components/Portrait";
import { useAuth } from "../state/auth";
import { NotFoundPage } from "./NotFoundPage";
import { useCharacter } from "./useCharacter";

/** How many messages a visitor sends before being invited to keep the conversation. */
export const INVITE_AFTER = 3;

interface GuestFootnoteProps {
  name: string;
  joinUrl: string;
  sent: number;
  dismissed: boolean;
  onDismiss: () => void;
}

/** Under a guest chat: nothing is saved, and after a few messages an invitation to keep the conversation. */
export function GuestFootnote({ name, joinUrl, sent, dismissed, onDismiss }: GuestFootnoteProps): React.JSX.Element {
  if (sent >= INVITE_AFTER && !dismissed) {
    return (
      <div className="invite" role="status">
        <p>
          Would you like {name} to remember you? A free account saves your chats from here on. This guest chat is not
          carried over.
        </p>
        <div className="row">
          <Link className="button button--primary" to={joinUrl}>
            Create free account
          </Link>
          <button onClick={onDismiss}>Not now</button>
        </div>
      </div>
    );
  }
  return (
    <p className="small muted" style={{ margin: "0 16px" }}>
      Guest chat: nothing is saved.
    </p>
  );
}

/** Talk to a character without an account. Nothing is saved. */
export function TryPage({ onActivity }: { onActivity?: () => void }): React.JSX.Element {
  const { slug } = useParams();
  const character = useCharacter(slug);
  const { state } = useAuth();
  const navigate = useNavigate();
  const [dismissed, setDismissed] = useState(false);

  if (state.status === "signedIn") return <Navigate to={`/meet/${slug}`} replace />;
  if (character === undefined || state.status === "loading") return <p className="page muted">Loading…</p>;
  if (character === null) return <NotFoundPage />;

  const joinUrl = `/join?with=${character.slug}`;
  return (
    <div className="chat-page">
      <div className="chat-main">
        <header className="chat-head">
          <Portrait name={character.name} avatarKey={character.avatar_key} small />
          <h1>{character.name}</h1>
          <Link className="button small" to={joinUrl}>
            Sign up
          </Link>
        </header>
        <ChatWindow
          key={character.id}
          sessionId={null}
          character={character}
          onActivity={onActivity}
          problem={(code) => <ChatProblem code={code} signedIn={false} characterSlug={character.slug} />}
          onOpenProtocol={() => navigate("/safety")}
          footnote={(sent) => (
            <GuestFootnote name={character.name} joinUrl={joinUrl} sent={sent} dismissed={dismissed} onDismiss={() => setDismissed(true)} />
          )}
        />
      </div>
    </div>
  );
}
