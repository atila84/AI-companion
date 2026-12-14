import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { StreamChunkType, type StreamChunk } from "../types/chat";
import { ChatWindow } from "./ChatWindow";

vi.mock("../api/safetyClient", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../api/safetyClient")>()),
  getDisclosures: vi.fn(),
}));
vi.mock("../api/chatClient");
vi.mock("../api/sessionClient");
import * as chat from "../api/chatClient";
import * as safety from "../api/safetyClient";

const chunk = (type: StreamChunkType, content: string | null = null): StreamChunk => ({ type, content });

async function* stream(...chunks: StreamChunk[]): AsyncGenerator<StreamChunk> {
  for (const c of chunks) yield c;
}

const CRISIS_TEXT = "I'm really sorry you're hurting.\n\nCall or text 988.";

beforeEach(() => {
  vi.mocked(safety.getDisclosures).mockRejectedValue(new Error("offline")); // the built-in copy must be enough
  vi.mocked(chat.fetchModelCatalog).mockResolvedValue([]);
  vi.mocked(chat.fetchImageModelCatalog).mockResolvedValue([]);
  vi.mocked(chat.fetchVideoModelCatalog).mockResolvedValue([]);
  vi.mocked(chat.fetchModelDefaults).mockRejectedValue(new Error("offline"));
  localStorage.clear();
});

async function send(text: string): Promise<void> {
  await userEvent.type(screen.getByPlaceholderText("Message your companion..."), text);
  await userEvent.click(screen.getByRole("button", { name: "Send" }));
}

describe("ChatWindow crisis handling", () => {
  it("shows the crisis resources as a card above the reply, and links to the protocol", async () => {
    vi.mocked(chat.streamChatReply).mockReturnValue(
      stream(chunk(StreamChunkType.Crisis, CRISIS_TEXT), chunk(StreamChunkType.Done)),
    );
    const onOpenProtocol = vi.fn();
    render(<ChatWindow sessionId={null} onOpenProtocol={onOpenProtocol} />);

    await send("I want to die");

    const card = await screen.findByRole("note", { name: "Crisis support" });
    expect(card).toHaveTextContent("Call or text 988");
    await userEvent.click(screen.getByRole("button", { name: "How this works" }));
    expect(onOpenProtocol).toHaveBeenCalled();
  });

  it("keeps a reply that is only crisis resources (it is not dropped as an empty bubble)", async () => {
    vi.mocked(chat.streamChatReply).mockReturnValue(
      stream(chunk(StreamChunkType.Crisis, CRISIS_TEXT), chunk(StreamChunkType.Done)),
    );
    render(<ChatWindow sessionId={null} />);

    await send("I want to die");

    await screen.findByRole("note", { name: "Crisis support" });
    await waitFor(() => expect(screen.getByRole("button", { name: "Send" })).toBeDisabled()); // empty input again
    expect(screen.getByRole("note", { name: "Crisis support" })).toBeInTheDocument();
  });

  it("sends the resources back as the reply's text on the next turn, so the history is never empty", async () => {
    vi.mocked(chat.streamChatReply)
      .mockReturnValueOnce(stream(chunk(StreamChunkType.Crisis, CRISIS_TEXT), chunk(StreamChunkType.Done)))
      .mockReturnValueOnce(stream(chunk(StreamChunkType.Token, "I'm here."), chunk(StreamChunkType.Done)));
    render(<ChatWindow sessionId={null} />);

    await send("I want to die");
    await screen.findByRole("note", { name: "Crisis support" });
    await send("thanks");

    await waitFor(() => expect(chat.streamChatReply).toHaveBeenCalledTimes(2));
    const secondCall = vi.mocked(chat.streamChatReply).mock.calls[1][0];
    expect(secondCall.map((m) => m.content)).toEqual(["I want to die", CRISIS_TEXT, "thanks"]);
    expect(secondCall.every((m) => m.content.length > 0)).toBe(true);
  });

  it("shows a passive disclosure's resources and then the companion's careful reply", async () => {
    vi.mocked(chat.streamChatReply).mockReturnValue(
      stream(
        chunk(StreamChunkType.Crisis, CRISIS_TEXT),
        chunk(StreamChunkType.Token, "I'm listening."),
        chunk(StreamChunkType.Done),
      ),
    );
    render(<ChatWindow sessionId={null} />);

    await send("I wish I could disappear");

    expect(await screen.findByRole("note", { name: "Crisis support" })).toBeInTheDocument();
    expect(await screen.findByText(/I'm listening\./)).toBeInTheDocument();
  });

  it("an ordinary reply has no crisis card", async () => {
    vi.mocked(chat.streamChatReply).mockReturnValue(stream(chunk(StreamChunkType.Token, "Hello!"), chunk(StreamChunkType.Done)));
    render(<ChatWindow sessionId={null} />);

    await send("hi there");

    expect(await screen.findByText("Hello!")).toBeInTheDocument();
    expect(screen.queryByRole("note", { name: "Crisis support" })).not.toBeInTheDocument();
  });

  it("tells the user at the start of every chat that this is an AI and who it may not suit", async () => {
    render(<ChatWindow sessionId={null} />);

    const intro = await screen.findByRole("note", { name: "About this chat" });
    expect(intro).toHaveTextContent("You are chatting with an AI, not a person.");
    expect(intro).toHaveTextContent("may not be suitable for some minors");
  });

  it("drops the introduction once the conversation has started", async () => {
    vi.mocked(chat.streamChatReply).mockReturnValue(stream(chunk(StreamChunkType.Token, "Hello!"), chunk(StreamChunkType.Done)));
    render(<ChatWindow sessionId={null} />);

    await send("hi there");

    await screen.findByText("Hello!");
    expect(screen.queryByRole("note", { name: "About this chat" })).not.toBeInTheDocument();
  });

  it("reports activity when the user sends a message", async () => {
    vi.mocked(chat.streamChatReply).mockReturnValue(stream(chunk(StreamChunkType.Done)));
    const onActivity = vi.fn();
    render(<ChatWindow sessionId={null} onActivity={onActivity} />);

    await send("hi there");

    expect(onActivity).toHaveBeenCalledOnce();
  });
});


describe("ChatWindow model choice (S8.3)", () => {
  const entry = (id: string, name: string, uncensored: boolean) => ({
    id, provider_id: "ollama", model: id, display_name: name, cost_tier: "free" as const, uncensored, enabled: true,
  });
  const CATALOG = [entry("free/safe", "Safe Model", false), entry("ollama/dolphin", "Dolphin", true)];

  function withDefaults(adult: boolean, modelId: string): void {
    vi.mocked(chat.fetchModelCatalog).mockResolvedValue(CATALOG);
    vi.mocked(chat.fetchModelDefaults).mockResolvedValue({
      model_id: modelId, image_model_id: "a1111/sd", video_model_id: "comfy/v", adult,
    });
    vi.mocked(chat.streamChatReply).mockReturnValue(stream(chunk(StreamChunkType.Done)));
  }

  it("says which model is in use without opening anything, and names what Default means", async () => {
    withDefaults(true, "ollama/dolphin");
    render(<ChatWindow sessionId={null} />);

    expect(await screen.findByText(/Model: Dolphin · free · uncensored, 18\+/)).toBeInTheDocument();
    expect(screen.getByRole("option", { name: "Default: Dolphin (free, uncensored, 18+)" })).toBeInTheDocument();
  });

  it("shows 18+ models locked to someone who is not verified, and never sends one picked earlier", async () => {
    localStorage.setItem("model-selection", JSON.stringify({ modelId: "ollama/dolphin" }));
    withDefaults(false, "free/safe");
    render(<ChatWindow sessionId={null} />);

    const locked = await screen.findByRole("option", { name: "Dolphin (free, 18+: verify your age)" });
    expect(locked).toBeDisabled();
    await screen.findByText(/Model: Safe Model · free/);

    await send("hello");
    expect(vi.mocked(chat.streamChatReply).mock.calls[0]?.[1]?.modelId).toBeUndefined();
    expect(chat.streamChatReply).toHaveBeenCalledTimes(1);
  });
});
