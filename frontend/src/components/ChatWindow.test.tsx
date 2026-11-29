import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { StreamChunkType, type StreamChunk } from "../types/chat";
import { ChatWindow } from "./ChatWindow";

vi.mock("../api/chatClient");
vi.mock("../api/sessionClient");
import * as chat from "../api/chatClient";

const chunk = (type: StreamChunkType, content: string | null = null): StreamChunk => ({ type, content });

async function* stream(...chunks: StreamChunk[]): AsyncGenerator<StreamChunk> {
  for (const c of chunks) yield c;
}

const CRISIS_TEXT = "I'm really sorry you're hurting.\n\nCall or text 988.";

beforeEach(() => {
  vi.mocked(chat.fetchModelCatalog).mockResolvedValue([]);
  vi.mocked(chat.fetchImageModelCatalog).mockResolvedValue([]);
  vi.mocked(chat.fetchVideoModelCatalog).mockResolvedValue([]);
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
});
