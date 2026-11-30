import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { Portrait } from "../components/Portrait";
import { useAuth } from "../state/auth";
import { startChatWith } from "../state/startChat";
import { NotFoundPage } from "./NotFoundPage";
import { useCharacter } from "./useCharacter";

/** Meet one character. */
export function ProfilePage(): React.JSX.Element {
  const { slug } = useParams();
  const character = useCharacter(slug);
  const { state } = useAuth();
  const navigate = useNavigate();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (character === undefined) return <p className="page muted">Loading…</p>;
  if (character === null) return <NotFoundPage />;

  const talk = async (): Promise<void> => {
    if (state.status !== "signedIn") {
      navigate(`/try/${character.slug}`);
      return;
    }
    setBusy(true);
    setError(null);
    try {
      navigate(`/chat/${await startChatWith(character.slug ?? "")}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Something went wrong.");
      setBusy(false);
    }
  };

  return (
    <div className="page">
      <p>
        <Link to="/">All characters</Link>
      </p>
      <div className="profile">
        <Portrait name={character.name} avatarKey={character.avatar_key} />
        <div className="stack">
          <h1>{character.name}</h1>
          <p className="muted">{character.age ? `${character.age}. ` : ""}A fictional character, played by an AI.</p>
          <p>{character.backstory}</p>
          <p>{character.personality}</p>
          <p className="quote">“{character.greeting}”</p>
          {error && <p className="chat-error" role="alert">{error}</p>}
          <button className="button button--primary" disabled={busy || state.status === "loading"} onClick={() => void talk()}>
            Start talking
          </button>
          {state.status === "anonymous" && <p className="small muted">No account needed. Guest chats are not saved.</p>}
        </div>
      </div>
    </div>
  );
}
