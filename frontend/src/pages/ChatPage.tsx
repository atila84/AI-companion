import { useCallback, useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { listCompanions } from "../api/companionClient";
import { closeSession, createSession, deleteSession, listSessions, renameSession } from "../api/sessionClient";
import { ChatProblem } from "../components/ChatProblem";
import { MemoryMoments } from "../components/MemoryMoments";
import { ChatWindow } from "../components/ChatWindow";
import { Portrait } from "../components/Portrait";
import { SessionSidebar } from "../components/SessionSidebar";
import type { ChatSession, Companion } from "../types/chat";
import { NotFoundPage } from "./NotFoundPage";

/** A saved chat with one companion, beside the other chats with them. */
export function ChatPage({ onActivity }: { onActivity?: () => void }): React.JSX.Element {
  const { sessionId } = useParams();
  const navigate = useNavigate();
  const [sessions, setSessions] = useState<ChatSession[] | null>(null);
  const [companions, setCompanions] = useState<Companion[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [turns, setTurns] = useState(0);
  const [listOpen, setListOpen] = useState(false); // phones only: wider screens always show the list

  const refresh = useCallback(async (): Promise<ChatSession[]> => {
    const list = await listSessions();
    setSessions(list);
    return list;
  }, []);

  useEffect(() => {
    setListOpen(false);
    setTurns(0);
    Promise.all([refresh(), listCompanions().then(setCompanions)]).catch((err: unknown) =>
      setError(err instanceof Error ? err.message : "Could not load your chats."),
    );
  }, [refresh, sessionId]);

  // Leaving a chat (switching, signing out, closing the page) asks the server to summarise it.
  useEffect(() => {
    if (!sessionId) return;
    const close = (): void => void closeSession(sessionId);
    window.addEventListener("pagehide", close);
    return () => {
      window.removeEventListener("pagehide", close);
      close();
    };
  }, [sessionId]);

  if (error && sessions === null) return <p className="page chat-error" role="alert">{error}</p>;
  if (sessions === null) return <p className="page muted">Loading…</p>;
  const session = sessions.find((s) => s.id === sessionId);
  const companion = companions.find((c) => c.id === session?.companion_id);
  if (!session || !companion) return companions.length === 0 && session ? <p className="page muted">Loading…</p> : <NotFoundPage />;

  const run = async (action: () => Promise<void>): Promise<void> => {
    setError(null);
    try {
      await action();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Something went wrong.");
    }
  };

  return (
    <div className="chat-page chat-page--split">
      <aside className={listOpen ? "chat-side chat-side--open" : "chat-side"} aria-label={`Chats with ${companion.name}`}>
        <SessionSidebar
          sessions={sessions.filter((s) => s.companion_id === companion.id)}
          activeId={session.id}
          onSelect={(id) => navigate(`/chat/${id}`)}
          onNew={() => void run(async () => navigate(`/chat/${(await createSession(undefined, companion.id)).id}`))}
          onRename={(id, title) =>
            void run(async () => {
              await renameSession(id, title);
              await refresh();
            })
          }
          onDelete={(id) =>
            void run(async () => {
              await deleteSession(id);
              const left = (await refresh()).find((s) => s.companion_id === companion.id);
              if (id === session.id) navigate(left ? `/chat/${left.id}` : "/chats", { replace: true });
            })
          }
          usageKey={session.last_message_at}
        />
      </aside>
      <div className="chat-main">
        <header className="chat-head">
          <Portrait name={companion.name} avatarKey={companion.persona.avatar_key} small />
          <h1>{companion.name}</h1>
          <button className="button small chat-list-toggle" aria-expanded={listOpen} onClick={() => setListOpen(!listOpen)}>
            Chats
          </button>
          <Link className="button small" to={`/memory/${companion.id}`}>
            Memory
          </Link>
          <Link className="button small" to={`/companion/${companion.id}`}>
            Settings
          </Link>
        </header>
        {error && <div className="chat-error" role="alert">{error}</div>}
        <ChatWindow
          key={session.id}
          sessionId={session.id}
          character={companion.persona}
          onTurnComplete={() => {
            setTurns((n) => n + 1);
            void refresh().catch(() => undefined);
          }}
          footnote={() => (
            <MemoryMoments companionId={companion.id} companionName={companion.name} sessionId={session.id} turns={turns} />
          )}
          problem={(code) => <ChatProblem code={code} signedIn companionId={companion.id} />}
          onOpenProtocol={() => navigate("/safety")}
          onActivity={onActivity}
        />
      </div>
    </div>
  );
}
