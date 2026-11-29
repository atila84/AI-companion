import { useEffect, useRef } from "react";
import { ChatMedia } from "./ChatMedia";
import { ChatRole, type ChatMessage } from "../types/chat";

interface MessageListProps {
  messages: ChatMessage[];
  /** Opens the published crisis protocol, linked from every crisis message. */
  onOpenProtocol?: () => void;
}

export function MessageList({ messages, onOpenProtocol }: MessageListProps): React.JSX.Element {
  const bottomRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  return (
    <div className="message-list">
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
