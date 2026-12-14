import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { getSharedPersona, reportSharedPersona, type ReportReason } from "../api/companionClient";
import { ApiError } from "../api/http";
import { Portrait } from "../components/Portrait";
import { useAuth } from "../state/auth";
import { SHARE_TOKEN, startChatWithShared } from "../state/startChat";
import type { SharedPersona } from "../types/chat";
import { NotFoundPage } from "./NotFoundPage";

const REASONS: Record<ReportReason, string> = {
  minor: "It seems to involve someone under 18",
  sexual: "It is sexual",
  hateful: "It is hateful",
  harassment: "It targets a real person",
  other: "Something else",
};

/** A small, always-available way to flag a shared character (S5.4). */
function ReportCharacter({ token }: { token: string }): React.JSX.Element {
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState<ReportReason>("minor");
  const [state, setState] = useState<"idle" | "sending" | "sent" | "failed">("idle");

  if (state === "sent") return <p className="small muted" role="status">Thank you. We will look at this character.</p>;
  if (!open) {
    return (
      <button className="link-button small" onClick={() => setOpen(true)}>
        Report this character
      </button>
    );
  }
  const send = async (): Promise<void> => {
    setState("sending");
    try {
      await reportSharedPersona(token, reason);
      setState("sent");
    } catch {
      setState("failed");
    }
  };
  return (
    <div className="stack small" role="group" aria-label="Report this character">
      <label>
        What is wrong?
        <select value={reason} onChange={(e) => setReason(e.target.value as ReportReason)}>
          {(Object.keys(REASONS) as ReportReason[]).map((r) => (
            <option key={r} value={r}>
              {REASONS[r]}
            </option>
          ))}
        </select>
      </label>
      {state === "failed" && <p className="chat-error" role="alert">The report could not be sent. Please try again.</p>}
      <div className="row">
        <button className="button" disabled={state === "sending"} onClick={() => void send()}>
          Send report
        </button>
        <button className="link-button" onClick={() => setOpen(false)}>
          Cancel
        </button>
      </div>
    </div>
  );
}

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
          <ReportCharacter token={token} />
        </div>
      </div>
    </div>
  );
}
