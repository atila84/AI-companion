import { useState } from "react";

interface ChatMediaProps {
  kind: "image" | "video";
  url: string;
  alt: string;
  /** Made just now at the user's request: loading it again tells the service nothing new. */
  fresh?: boolean;
}

function outsideHost(url: string): string | null {
  try {
    const parsed = new URL(url, window.location.href);
    return /^https?:$/.test(parsed.protocol) && parsed.origin !== window.location.origin ? parsed.host : null;
  } catch {
    return null;
  }
}

/**
 * A generated picture or clip. One saved earlier that lives on an outside service is not loaded by itself: its
 * address can contain the request text, so merely opening an old chat would send that text out again.
 */
export function ChatMedia({ kind, url, alt, fresh = false }: ChatMediaProps): React.JSX.Element {
  const host = outsideHost(url);
  const [load, setLoad] = useState(fresh || host === null);

  if (!load) {
    return (
      <button className="external-media" onClick={() => setLoad(true)}>
        External {kind} on {host}. Click to load.
      </button>
    );
  }
  if (kind === "video") return <video src={url} controls className="message-video" />;
  return <img src={url} alt={alt} className="message-image" referrerPolicy="no-referrer" />;
}
