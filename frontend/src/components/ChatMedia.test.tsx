import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { clearModelSelection } from "../hooks/useModelSelection";
import type { CatalogEntry, StreamChunk } from "../types/chat";
import { ChatRole, StreamChunkType } from "../types/chat";
import { ChatMedia } from "./ChatMedia";
import { ChatWindow } from "./ChatWindow";

vi.mock("../api/chatClient");
vi.mock("../api/sessionClient");
import * as chat from "../api/chatClient";
import * as sessions from "../api/sessionClient";

const OUTSIDE = "https://image.pollinations.ai/prompt/private%20words";
const local: CatalogEntry = {
  id: "automatic1111/sdxl", provider_id: "automatic1111", model: "sdxl", display_name: "Local", cost_tier: "free",
  uncensored: true, external: false, enabled: true,
};
const outside: CatalogEntry = { ...local, id: "pollinations/flux", display_name: "Flux", external: true };

async function* stream(...chunks: StreamChunk[]): AsyncGenerator<StreamChunk> {
  for (const c of chunks) yield c;
}

beforeEach(() => {
  localStorage.clear();
  vi.mocked(chat.fetchModelCatalog).mockResolvedValue([]);
  vi.mocked(chat.fetchImageModelCatalog).mockResolvedValue([local, outside]);
  vi.mocked(chat.fetchVideoModelCatalog).mockResolvedValue([]);
  vi.mocked(sessions.listMessages).mockResolvedValue([]);
});

describe("ChatMedia", () => {
  it.each(["image", "video"] as const)("does not contact an outside service for a saved %s until asked", async (kind) => {
    const { container } = render(<ChatMedia kind={kind} url={OUTSIDE} alt="x" />);
    expect(container.innerHTML).not.toContain("private");

    await userEvent.click(screen.getByRole("button", { name: /image\.pollinations\.ai.*Click to load/ }));

    expect(container.querySelector("img, video")).toHaveAttribute("src", OUTSIDE);
  });

  it("shows a local file and a just-generated one at once", () => {
    const { container } = render(
      <>
        <ChatMedia kind="image" url="data:image/png;base64,QUJD" alt="a" />
        <ChatMedia kind="image" url={OUTSIDE} alt="b" fresh />
      </>,
    );
    expect(container.querySelectorAll("img")).toHaveLength(2);
  });

  it("keeps a reopened chat's outside images unloaded", async () => {
    vi.mocked(sessions.listMessages).mockResolvedValue([
      { id: "1", role: ChatRole.Assistant, content: "", media_url: OUTSIDE, media_type: "image", created_at: "" },
    ]);
    const { container } = render(<ChatWindow sessionId="s" />);

    await screen.findByRole("button", { name: /Click to load/ });
    expect(container.querySelector("img")).toBeNull();
  });
});

describe("the model choice", () => {
  it("survives closing the chat and is what gets sent", async () => {
    const first = render(<ChatWindow sessionId={null} />);
    await screen.findByRole("option", { name: /Flux.*external service/ });
    await userEvent.selectOptions(screen.getByLabelText("Image"), local.id);
    first.unmount();

    vi.mocked(chat.streamChatReply).mockReturnValue(stream({ type: StreamChunkType.Done, content: null }));
    render(<ChatWindow sessionId={null} />);
    await screen.findByRole("option", { name: /^Local/ });
    expect(screen.getByLabelText("Image")).toHaveValue(local.id);
    await userEvent.type(screen.getByPlaceholderText("Message your companion..."), "hi");
    await userEvent.click(screen.getByRole("button", { name: "Send" }));

    expect(vi.mocked(chat.streamChatReply).mock.lastCall?.[1]).toMatchObject({ imageModelId: local.id });
  });

  it("is shown as unavailable rather than silently becoming Default", async () => {
    localStorage.setItem("model-selection", JSON.stringify({ imageModelId: "gone/model" }));
    render(<ChatWindow sessionId={null} />);

    expect(await screen.findByRole("option", { name: "gone/model (not available now)" })).toBeInTheDocument();
    expect(screen.getByLabelText("Image")).toHaveValue("gone/model");
  });

  it("is forgotten on sign-out and survives damaged storage", () => {
    localStorage.setItem("model-selection", "{broken");
    render(<ChatWindow sessionId={null} />);
    clearModelSelection();
    expect(localStorage.getItem("model-selection")).toBeNull();
  });
});
