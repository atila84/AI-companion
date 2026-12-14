import { useEffect, useState } from "react";
import {
  fetchImageModelCatalog,
  fetchModelCatalog,
  fetchModelDefaults,
  fetchVideoModelCatalog,
  streamChatReply,
} from "../api/chatClient";
import { ApiError } from "../api/http";
import { listMessages } from "../api/sessionClient";
import {
  ChatRole,
  StreamChunkType,
  type CatalogEntry,
  type ModelDefaults,
  type ChatMessage,
  type Persona,
  type StoredMessage,
} from "../types/chat";
import { useDisclosures } from "../hooks/useDisclosures";
import { useModelSelection } from "../hooks/useModelSelection";
import { CatalogPicker } from "./CatalogPicker";
import { MessageInput } from "./MessageInput";
import { MessageList } from "./MessageList";

interface ChatWindowProps {
  /** A saved chat to show and continue. `null` is an unsaved, one-off chat. */
  sessionId: string | null;
  /** Who this chat is with, for the opening line and (unsaved) which character to try. */
  character?: Persona;
  /** A shared character tried without an account (S5.5); unsaved chats only. */
  shareToken?: string;
  /** Shown under the conversation, e.g. an invitation to sign up. */
  footnote?: (userMessages: number) => React.ReactNode;
  /** What to offer when a message was refused, given the server's code for why. */
  problem?: (code: string | null) => React.ReactNode;
  /** Called after a saved turn finishes, so the chat list can re-sort by recency. */
  onTurnComplete?: () => void;
  /** Opens the published crisis protocol from a crisis message. */
  onOpenProtocol?: () => void;
  /** Called whenever the user sends a message (drives the break reminder). */
  onActivity?: () => void;
}

/** Turn a saved message back into what the message list renders, media included. */
function toChatMessage(stored: StoredMessage): ChatMessage {
  return {
    role: stored.role,
    content: stored.content,
    imageUrl: stored.media_type === "image" ? (stored.media_url ?? undefined) : undefined,
    videoUrl: stored.media_type === "video" ? (stored.media_url ?? undefined) : undefined,
  };
}

export function ChatWindow({ sessionId, character, shareToken, footnote, problem, onTurnComplete, onOpenProtocol, onActivity }: ChatWindowProps): React.JSX.Element {
  const disclosures = useDisclosures();
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [isStreaming, setIsStreaming] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [errorCode, setErrorCode] = useState<string | null>(null);

  const [textModels, setTextModels] = useState<CatalogEntry[]>([]);
  const [imageModels, setImageModels] = useState<CatalogEntry[]>([]);
  const [videoModels, setVideoModels] = useState<CatalogEntry[]>([]);

  const [defaults, setDefaults] = useState<ModelDefaults | null>(null);
  const [storedSelection, setSelection] = useModelSelection();
  // An 18+ model picked earlier (or on someone else's account) is not sent unless 18+ models are open now:
  // the request would only be refused. Until the defaults load, nothing is assumed either way.
  const lockedOut = (id: string | undefined): boolean =>
    defaults !== null && !defaults.adult && textModels.some((entry) => entry.id === id && entry.uncensored);
  const selection = lockedOut(storedSelection.modelId) ? { ...storedSelection, modelId: undefined } : storedSelection;

  // A catalog that fails to load leaves its picker empty/disabled rather than
  // breaking the chat — generation still works off the backend's default.
  useEffect(() => {
    fetchModelCatalog()
      .then(setTextModels)
      .catch(() => setTextModels([]));
    fetchImageModelCatalog()
      .then(setImageModels)
      .catch(() => setImageModels([]));
    fetchVideoModelCatalog()
      .then(setVideoModels)
      .catch(() => setVideoModels([]));
    Promise.resolve()
      .then(fetchModelDefaults)
      .then((loaded) => setDefaults(loaded ?? null))
      .catch(() => setDefaults(null));
  }, []);

  const textInUse = textModels.find((entry) => entry.id === (selection.modelId ?? defaults?.model_id));

  // Load the saved conversation whenever the selected chat changes. `cancelled`
  // drops a slow response for a chat the user has already switched away from.
  useEffect(() => {
    setError(null);
    if (sessionId === null) {
      setMessages([]);
      return;
    }
    let cancelled = false;
    setMessages([]);
    listMessages(sessionId)
      .then((stored) => {
        if (!cancelled) setMessages(stored.map(toChatMessage));
      })
      .catch((err: unknown) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "Could not load this chat.");
      });
    return () => {
      cancelled = true;
    };
  }, [sessionId]);

  const handleSend = async (text: string): Promise<void> => {
    onActivity?.();
    const conversation: ChatMessage[] = [...messages, { role: ChatRole.User, content: text }];
    setMessages([...conversation, { role: ChatRole.Assistant, content: "" }]);
    setIsStreaming(true);
    setError(null);
    setErrorCode(null);

    try {
      // Strip the frontend-only `imageUrl`/`videoUrl` display fields before
      // sending — the backend's ChatMessage model doesn't know about them.
      // An image/video-only reply has no token content, but the backend
      // requires non-empty content, so substitute placeholder text for it.
      const wireConversation = conversation.map(({ role, content, imageUrl, videoUrl, crisis }) => ({
        role,
        // A reply that was only crisis resources has no text of its own; send those so it is never empty.
        content: content || crisis || (imageUrl ? "[Generated image]" : videoUrl ? "[Generated video]" : content),
      }));
      // A saved chat sends only the new message (the server keeps the history);
      // an unsaved one resends everything, as before.
      const outgoing = sessionId === null ? wireConversation : wireConversation.slice(-1);
      for await (const chunk of streamChatReply(outgoing, selection, undefined, sessionId ?? undefined, sessionId === null ? character?.slug ?? undefined : undefined, sessionId === null ? shareToken : undefined)) {
        if (chunk.type === StreamChunkType.Token && chunk.content) {
          setMessages((prev) => {
            const next = [...prev];
            const last = next[next.length - 1];
            next[next.length - 1] = { ...last, content: last.content + chunk.content };
            return next;
          });
        } else if (chunk.type === StreamChunkType.Image && chunk.content) {
          setMessages((prev) => {
            const next = [...prev];
            const last = next[next.length - 1];
            next[next.length - 1] = { ...last, imageUrl: chunk.content ?? undefined, fresh: true };
            return next;
          });
        } else if (chunk.type === StreamChunkType.Video && chunk.content) {
          setMessages((prev) => {
            const next = [...prev];
            const last = next[next.length - 1];
            next[next.length - 1] = { ...last, videoUrl: chunk.content ?? undefined, fresh: true };
            return next;
          });
        } else if (chunk.type === StreamChunkType.Crisis && chunk.content) {
          setMessages((prev) => {
            const next = [...prev];
            const last = next[next.length - 1];
            next[next.length - 1] = { ...last, crisis: chunk.content ?? undefined };
            return next;
          });
        } else if (chunk.type === StreamChunkType.Error) {
          setError(chunk.content ?? "Something went wrong.");
        }
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Something went wrong.");
      setErrorCode(err instanceof ApiError ? err.code : null);
    } finally {
      setIsStreaming(false);
      if (sessionId !== null) onTurnComplete?.();
      // A turn that produced zero tokens and no image/video (a provider error or
      // a safety-guard block) leaves a dead empty bubble — drop it so it
      // doesn't fail the non-empty-content check on a future send.
      setMessages((prev) => {
        const last = prev[prev.length - 1];
        if (last?.role === ChatRole.Assistant && !last.content && !last.imageUrl && !last.videoUrl && !last.crisis) {
          return prev.slice(0, -1);
        }
        return prev;
      });
    }
  };

  return (
    <div className="chat-window">
      <details className="advanced">
        <summary>
          {textInUse
            ? `Model: ${textInUse.display_name} · ${textInUse.cost_tier}${textInUse.uncensored ? " · uncensored, 18+" : ""}`
            : "Models"}
          <span className="advanced-change"> · change</span>
        </summary>
      <div className="model-toolbar">
        <CatalogPicker
          label="Chat"
          entries={textModels}
          value={selection.modelId}
          onChange={(modelId) => setSelection({ modelId })}
          emptyHint="none available — check API keys"
          defaultId={defaults?.model_id}
          adultAllowed={defaults?.adult ?? true}
        />
        <CatalogPicker
          label="Image"
          entries={imageModels}
          value={selection.imageModelId}
          onChange={(imageModelId) => setSelection({ imageModelId })}
          emptyHint="none available"
          defaultId={defaults?.image_model_id}
        />
        <CatalogPicker
          label="Video"
          entries={videoModels}
          value={selection.videoModelId}
          onChange={(videoModelId) => setSelection({ videoModelId })}
          emptyHint="none available — set COMFYUI_BASE_URL"
          defaultId={defaults?.video_model_id}
        />
      </div>
      </details>
      {messages.length === 0 && (
        <div className="chat-intro" role="note" aria-label="About this chat">
          <strong>{disclosures.ai_notice}</strong> {disclosures.suitability_notice}
        </div>
      )}
      <MessageList messages={messages} greeting={character?.greeting} waiting={isStreaming} onOpenProtocol={onOpenProtocol} />
      {footnote?.(messages.filter((m) => m.role === ChatRole.User).length)}
      {error && <div className="chat-error" role="alert">{error}</div>}
      {error && problem?.(errorCode)}
      <MessageInput disabled={isStreaming} onSend={handleSend} />
    </div>
  );
}
