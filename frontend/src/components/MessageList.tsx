import { useEffect, useRef } from "react";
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
            <img src={message.imageUrl} alt={message.content || "Generated image"} className="message-image" />
          )}
          {message.videoUrl && (
            <video src={message.videoUrl} controls className="message-video" />
          )}
        </div>
      ))}
      <div ref={bottomRef} />
    </div>
  );
}
