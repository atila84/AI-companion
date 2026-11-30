import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { listCompanions } from "../api/companionClient";
import { listSessions } from "../api/sessionClient";
import { Portrait } from "../components/Portrait";
import { openChatWith } from "../state/startChat";
import type { ChatSession, Companion } from "../types/chat";

/** The people you talk to, most recent first. */
export function ChatsPage(): React.JSX.Element {
  const navigate = useNavigate();
  const [companions, setCompanions] = useState<Companion[] | null>(null);
  const [sessions, setSessions] = useState<ChatSession[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    Promise.all([listCompanions(), listSessions()])
      .then(([people, chats]) => {
        if (cancelled) return;
        const order = new Map<string, number>();
        chats.forEach((chat, i) => {
          if (!order.has(chat.companion_id)) order.set(chat.companion_id, i);
        });
        const rank = (c: Companion): number => order.get(c.id) ?? Number.MAX_SAFE_INTEGER;
        setCompanions([...people].sort((a, b) => rank(a) - rank(b)));
        setSessions(chats);
      })
      .catch((err: unknown) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "Could not load your companions.");
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const open = async (companion: Companion): Promise<void> => {
    try {
      navigate(`/chat/${await openChatWith(companion.id)}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not open the chat.");
    }
  };

  const lastTime = (companion: Companion): string => {
    const latest = sessions.find((s) => s.companion_id === companion.id);
    return latest ? `Last talked ${new Date(latest.last_message_at).toLocaleDateString()}` : "Say hello";
  };

  return (
    <div className="page page--narrow">
      <h1 className="page-title">Your companions</h1>
      {error && <p className="chat-error" role="alert">{error}</p>}
      {companions === null && !error && <p className="muted">Loading…</p>}
      {companions?.length === 0 && <p className="muted">You have not met anyone yet.</p>}
      <ul className="people">
        {companions?.map((c) => (
          <li key={c.id}>
            <a
              className="person"
              href={`/companion/${c.id}`}
              onClick={(e) => {
                e.preventDefault();
                void open(c);
              }}
            >
              <Portrait name={c.name} avatarKey={c.persona.avatar_key} small />
              <span>
                <b>{c.name}</b>
                <small>{lastTime(c)}</small>
              </span>
            </a>
            <Link className="small" to={`/companion/${c.id}`} aria-label={`Settings for ${c.name}`}>
              Settings
            </Link>
          </li>
        ))}
      </ul>
      <div className="row">
        <Link className="button button--primary" to="/">
          Meet someone new
        </Link>
        <Link className="button" to="/create">
          Create your own
        </Link>
      </div>
      <p className="small muted">Each companion keeps separate chats and memories.</p>
    </div>
  );
}
