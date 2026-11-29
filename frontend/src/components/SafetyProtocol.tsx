import { useEffect, useState } from "react";
import { getCrisisProtocol, type CrisisProtocol } from "../api/safetyClient";

interface SafetyProtocolProps {
  onClose: () => void;
}

/** Render the small Markdown subset the protocol uses (headings, bullets, tables, bold, italics) without a library. */
function renderInline(text: string): React.ReactNode[] {
  return text.split(/(\*\*[^*]+\*\*|\*[^*]+\*)/g).map((part, i) => {
    if (part.startsWith("**") && part.endsWith("**")) return <strong key={i}>{part.slice(2, -2)}</strong>;
    if (part.startsWith("*") && part.endsWith("*") && part.length > 2) return <em key={i}>{part.slice(1, -1)}</em>;
    return part;
  });
}

function renderMarkdown(markdown: string): React.ReactNode[] {
  const blocks: React.ReactNode[] = [];
  const lines = markdown.split("\n");
  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i];
    if (!line.trim()) continue;
    if (line.startsWith("## ")) {
      blocks.push(<h3 key={i}>{line.slice(3)}</h3>);
    } else if (line.startsWith("# ")) {
      continue; // the title is shown by the panel header
    } else if (line.startsWith("|")) {
      const rows: string[][] = [];
      while (i < lines.length && lines[i].startsWith("|")) {
        if (!/^\|[\s|:-]+\|?$/.test(lines[i])) rows.push(lines[i].split("|").slice(1, -1).map((c) => c.trim()));
        i += 1;
      }
      i -= 1;
      blocks.push(
        <table key={i} className="protocol-table">
          <thead>
            <tr>
              {rows[0].map((cell, c) => (
                <th key={c}>{renderInline(cell)}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.slice(1).map((row, r) => (
              <tr key={r}>
                {row.map((cell, c) => (
                  <td key={c}>{renderInline(cell)}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>,
      );
    } else if (line.startsWith("- ")) {
      const items: string[] = [];
      while (i < lines.length && lines[i].startsWith("- ")) {
        items.push(lines[i].slice(2));
        i += 1;
      }
      i -= 1;
      blocks.push(
        <ul key={i}>
          {items.map((item, n) => (
            <li key={n}>{renderInline(item)}</li>
          ))}
        </ul>,
      );
    } else {
      blocks.push(<p key={i}>{renderInline(line)}</p>);
    }
  }
  return blocks;
}

/** The crisis protocol SB 243 requires us to publish, readable from every screen without signing in. */
export function SafetyProtocol({ onClose }: SafetyProtocolProps): React.JSX.Element {
  const [protocol, setProtocol] = useState<CrisisProtocol | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    getCrisisProtocol()
      .then(setProtocol)
      .catch((err: unknown) => setError(err instanceof Error ? err.message : "Could not load the protocol."));
  }, []);

  return (
    <section className="memory-panel protocol" aria-label="Crisis support and safety protocol">
      <header className="memory-header">
        <h2>{protocol?.title ?? "Crisis support and safety protocol"}</h2>
        <button className="link-button" onClick={onClose}>
          Close
        </button>
      </header>
      {/* The most important line is never behind a network call. */}
      <p className="protocol-urgent">
        <strong>In immediate danger, or thinking of ending your life: call or text 988 (US, 24/7) or call 911.</strong>{" "}
        Elsewhere: findahelpline.com
      </p>
      {error && <div className="chat-error">{error}</div>}
      {protocol === null && !error && <p className="auth-hint">Loading…</p>}
      {protocol !== null && renderMarkdown(protocol.markdown)}
    </section>
  );
}
