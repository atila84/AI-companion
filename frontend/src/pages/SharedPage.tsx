import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { getSharedPersona } from "../api/companionClient";
import { ApiError } from "../api/http";
import { Portrait } from "../components/Portrait";
import { useAuth } from "../state/auth";
import { SHARE_TOKEN, startChatWithShared } from "../state/startChat";
import type { SharedPersona } from "../types/chat";
import { NotFoundPage } from "./NotFoundPage";

/** Meet a character someone shared with a link, and make them yours (S5.2). The author is never shown. */
export function SharedPage(): React.JSX.Element {
  const { token = "" } = useParams();
  const valid = SHARE_TOKEN.test(token);
  const { state } = useAuth();
  const navigate = useNavigate();
  // undefined = loading, null = the link does not work (any reason: they all look the same).
  const [character, setCharacter] = useState<SharedPersona | null | undefined>(valid ? undefined : null);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<{ text: string; upgrade: boolean } | null>(null);

  useEffect(() => {
    if (!valid) return;
    let cancelled = false;
    getSharedPersona(token)
      .then((found) => !cancelled && setCharacter(found))
      .catch(() => !cancelled && setCharacter(null));
    return () => {
      cancelled = true;
    };
  }, [token, valid]);

  if (character === undefined) return <p className="page muted">Loading…</p>;
  if (character === null) return <NotFoundPage />;

  const makeMine = async (): Promise<void> => {
    if (state.status !== "signedIn") {
      navigate(`/join?share=${token}`);
      return;
    }
    setBusy(true);
    setProblem(null);
    try {
      navigate(`/chat/${await startChatWithShared(token)}`);
    } catch (err) {
      setProblem({
        upgrade: err instanceof ApiError && err.code === "upgrade_required",
        text: err instanceof Error ? err.message : "Something went wrong.",
      });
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
          <p className="muted small">Shared with you. Written by another person, played by an AI. A fictional adult.</p>
          <h1>{character.name}</h1>
          {character.backstory && <p>{character.backstory}</p>}
          {character.personality && <p>{character.personality}</p>}
          {character.tone && <p className="muted">Speaks: {character.tone}</p>}
          {character.system_text && (
            <details>
              <summary className="small">Extra instructions from the author</summary>
              <p className="small">{character.system_text}</p>
            </details>
          )}
          {problem && (
            <div className="invite" role="alert">
              <p>{problem.text}</p>
              {problem.upgrade && <Link className="button button--primary" to="/billing">See plans</Link>}
            </div>
          )}
          <button className="button button--primary" disabled={busy || state.status === "loading"} onClick={() => void makeMine()}>
            Make {character.name} yours
          </button>
          <p className="small muted">
            You get your own copy to talk to and change. {state.status === "anonymous" ? "It takes a free account." : ""}
          </p>
        </div>
      </div>
    </div>
  );
}
