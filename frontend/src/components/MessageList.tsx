import { useEffect, useRef } from "react";
import { ChatMedia } from "./ChatMedia";
import { ChatRole, type ChatMessage } from "../types/chat";

interface MessageListProps {
  messages: ChatMessage[];
  /** The character's opening line. Display only: it is never stored or sent to a model. */
  greeting?: string;
  /** A reply is on its way. */
  waiting?: boolean;
  /** Opens the published crisis protocol, linked from every crisis message. */
  onOpenProtocol?: () => void;
}

export function MessageList({ messages, greeting, waiting = false, onOpenProtocol }: MessageListProps): React.JSX.Element {
  const bottomRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  return (
    <div className="message-list" aria-live="polite">
      {greeting && <div className="message message--assistant">{greeting}</div>}
      {messages.map((message, index) => (
        <div
          key={index}
          className={`message message--${message.role === ChatRole.User ? "user" : "assistant"}`}
        >
          {message.crisis && (
            <div className="crisis-card" role="note" aria-label="Crisis support">
              {message.crisis.split("\n").map((line, i) => (
                <p key={i}>{line}</p>
              ))}
              {onOpenProtocol && (
                <button className="link-button" onClick={onOpenProtocol}>
                  How this works
                </button>
              )}
            </div>
          )}
          {message.content}
          {waiting && index === messages.length - 1 && !message.content && !message.imageUrl && !message.videoUrl && !message.crisis && (
            <span className="typing">typing…</span>
          )}
          {message.imageUrl && (
            <ChatMedia kind="image" url={message.imageUrl} alt={message.content || "Generated image"} fresh={message.fresh} />
          )}
          {message.videoUrl && (
            <ChatMedia kind="video" url={message.videoUrl} alt="Generated video" fresh={message.fresh} />
          )}
        </div>
      ))}
      <div ref={bottomRef} />
    </div>
  );
}
