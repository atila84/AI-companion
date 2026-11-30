import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { listStarters } from "../api/companionClient";
import { Portrait } from "../components/Portrait";
import { BRAND } from "../config";
import { useAuth } from "../state/auth";
import type { Persona } from "../types/chat";

const VIBES = ["all", "warm", "calm", "playful", "story"];

/** The front door: faces before forms. */
export function DiscoverPage(): React.JSX.Element {
  const { state } = useAuth();
  const [people, setPeople] = useState<Persona[] | null>(null);
  const [vibe, setVibe] = useState("all");
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    listStarters()
      .then((all) => {
        if (!cancelled) setPeople(all.filter((p) => p.avatar_key && p.slug));
      })
      .catch(() => {
        if (!cancelled) setError("The characters could not be loaded. Check your connection and reload.");
      });
    return () => {
      cancelled = true;
    };
  }, []);

  return (
    <div className="page">
      <div className="page-top">
        <span className="brand">{BRAND}</span>
        {state.status === "anonymous" && (
          <Link className="button" to="/sign-in">
            Sign in
          </Link>
        )}
      </div>
      <h1 className="hero">Someone who remembers you.</h1>
      <p className="muted">
        Choose someone and start talking.{state.status !== "signedIn" && " No account needed."}
      </p>
      <div className="row" role="group" aria-label="Filter characters">
        {VIBES.map((v) => (
          <button key={v} className="chip" aria-pressed={v === vibe} onClick={() => setVibe(v)}>
            {v.charAt(0).toUpperCase() + v.slice(1)}
          </button>
        ))}
      </div>
      {error && <p className="chat-error" role="alert">{error}</p>}
      {people === null && !error && <p className="muted">Loading…</p>}
      <ul className="gallery">
        {people
          ?.filter((p) => vibe === "all" || p.vibe === vibe)
          .map((p) => (
            <li key={p.id}>
              <Link className="card" to={`/meet/${p.slug}`}>
                <Portrait name={p.name} avatarKey={p.avatar_key} />
                <h2>{p.name}</h2>
                <p>{p.tagline}</p>
              </Link>
            </li>
          ))}
      </ul>
    </div>
  );
}
