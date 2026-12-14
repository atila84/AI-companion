import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";
import { INVITE_AFTER } from "./pages/TryPage";
import { StreamChunkType, type Companion, type Persona, type User } from "./types/chat";


  vi.mock("./api/authClient");
  vi.mock("./api/companionClient");
  vi.mock("./api/sessionClient");
  vi.mock("./api/chatClient");
  vi.mock("./api/legalClient");
  vi.mock("./api/memoryClient");
  vi.mock("./api/ageClient");
  vi.mock("./api/usageClient");
  vi.mock("./api/billingClient");
  vi.mock("./api/safetyClient", async (original) => ({
    ...(await original<typeof import("./api/safetyClient")>()),
    getDisclosures: vi.fn(),
    getCrisisProtocol: vi.fn(),
  }));
import * as auth from "./api/authClient";
import * as billing from "./api/billingClient";
import * as chat from "./api/chatClient";
import * as companions from "./api/companionClient";
import * as legal from "./api/legalClient";
import * as safety from "./api/safetyClient";
import * as sessions from "./api/sessionClient";
import * as age from "./api/ageClient";
import * as memory from "./api/memoryClient";
import { ApiError } from "./api/http";
import { LOOKS } from "./pages/CreatePage";
import * as usage from "./api/usageClient";

const persona = (slug: string, vibe: string, extra: Partial<Persona> = {}): Persona => ({
  id: `p-${slug}`, slug, name: slug.charAt(0).toUpperCase() + slug.slice(1), backstory: `${slug} story`, personality: "kind", tone: "",
  system_text: "", default_mode: "companionship", tagline: `${slug} line`, vibe, greeting: `Hello from ${slug}`, avatar_key: slug, age: 31,
  ...extra,
});
const MARA = persona("mara", "warm");
const NORA = persona("nora", "calm");
const PLAIN = persona("companion", "", { avatar_key: "", name: "Default Companion" });
const ada: User = { id: "u", email: "ada@example.com", tier: "free", created_at: "", has_password: true, email_verified: true };
const companion = (p: Persona): Companion => ({ id: `c-${p.slug}`, name: p.name, mode: "companionship", persona: p, created_at: "" });
const session = (id: string, p: Persona) => ({ id, companion_id: `c-${p.slug}`, title: `Chat ${id}`, last_message_at: "2026-11-30T00:00:00Z", created_at: "" });

function open(path: string): void {
  render(
    <MemoryRouter initialEntries={[path]}>
      <App />
    </MemoryRouter>,
  );
}

beforeEach(() => {
  vi.resetAllMocks();
  localStorage.clear();
  const never = new Promise<never>(() => undefined);
  vi.mocked(auth.getCurrentUser).mockResolvedValue(null);
  vi.mocked(companions.listStarters).mockResolvedValue([MARA, NORA, PLAIN]);
  vi.mocked(companions.listCompanions).mockResolvedValue([]);
  vi.mocked(companions.listMyPersonas).mockResolvedValue([]);
  vi.mocked(companions.getCompanion).mockResolvedValue(companion(MARA));
  vi.mocked(age.getAgeStatus).mockReturnValue(never);
  vi.mocked(memory.listFacts).mockResolvedValue([]);
  vi.mocked(memory.getMemoryEnabled).mockResolvedValue(true);
  vi.mocked(companions.createCompanion).mockImplementation((id) => Promise.resolve(companion(id === MARA.id ? MARA : NORA)));
  vi.mocked(sessions.listSessions).mockResolvedValue([]);
  vi.mocked(sessions.listMessages).mockResolvedValue([]);
  vi.mocked(sessions.createSession).mockResolvedValue(session("s1", MARA));
  vi.mocked(sessions.closeSession).mockResolvedValue();
  for (const f of [chat.fetchModelCatalog, chat.fetchImageModelCatalog, chat.fetchVideoModelCatalog]) vi.mocked(f).mockResolvedValue([]);
  vi.mocked(safety.getDisclosures).mockRejectedValue(new Error("offline"));
  for (const f of Object.values({ ...legal, ...usage, ...billing })) if (vi.isMockFunction(f)) f.mockReturnValue(never);
  if (vi.isMockFunction(safety.getCrisisProtocol)) vi.mocked(safety.getCrisisProtocol).mockReturnValue(never);
});

describe("a visitor", () => {
  it("meets faces before any form, and only characters that have one", async () => {
    open("/");
    expect(await screen.findByRole("link", { name: /Mara/ })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Nora/ })).toBeInTheDocument();
    expect(screen.queryByText("Default Companion")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Password")).not.toBeInTheDocument();
  });

  it("filters by feeling", async () => {
    open("/");
    await screen.findByRole("link", { name: /Mara/ });
    await userEvent.click(screen.getByRole("button", { name: "Calm" }));
    expect(screen.queryByRole("link", { name: /Mara/ })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Nora/ })).toBeInTheDocument();
  });

  it("tries the character they chose, is invited after a few messages, and can decline", async () => {
    vi.mocked(chat.streamChatReply).mockImplementation(async function* () {
      yield { type: StreamChunkType.Token, content: "ok" };
      yield { type: StreamChunkType.Done, content: null };
    });
    open("/meet/mara");
    await waitFor(() => expect(screen.getByRole("button", { name: "Start talking" })).toBeEnabled());
    await userEvent.click(screen.getByRole("button", { name: "Start talking" }));
    expect(await screen.findByText("Hello from mara")).toBeInTheDocument();

    for (let i = 0; i < INVITE_AFTER; i++) {
      expect(screen.queryByRole("link", { name: "Create free account" })).not.toBeInTheDocument();
      await userEvent.type(screen.getByPlaceholderText("Message your companion..."), `m${i}`);
      await userEvent.click(screen.getByRole("button", { name: "Send" }));
    }

    const call = vi.mocked(chat.streamChatReply).mock.calls[0];
    expect(call[4]).toBe("mara");
    expect(JSON.stringify(call[0])).not.toContain("Hello from mara"); // the greeting is never sent to a model
    expect(await screen.findByRole("link", { name: "Create free account" })).toHaveAttribute("href", "/join?with=mara");
    await userEvent.click(screen.getByRole("button", { name: "Not now" }));
    expect(screen.queryByRole("link", { name: "Create free account" })).not.toBeInTheDocument();
  });

  it.each(["/chats", "/chat/s1", "/you", "/billing", "/account", "/memory/c", "/companion/c", "/create"])("must sign in for %s", async (path) => {
    open(path);
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
  });

  it.each(["/meet/nobody", "/meet/companion", "/try/nobody", "/nowhere"])("gets a useful page for %s", async (path) => {
    open(path);
    expect(await screen.findByRole("link", { name: "See all characters" })).toBeInTheDocument();
  });
});

describe("signing up or in", () => {
  async function signIn(path: string): Promise<void> {
    vi.mocked(auth.login).mockResolvedValue(ada);
    open(path);
    await userEvent.type(await screen.findByLabelText("Email"), ada.email);
    await userEvent.type(screen.getByLabelText("Password"), "correct horse battery");
    vi.mocked(sessions.listSessions).mockResolvedValueOnce([]).mockResolvedValue([session("s1", MARA)]);
    vi.mocked(companions.listCompanions).mockResolvedValueOnce([]).mockResolvedValue([companion(MARA)]);
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
  }

  it("keeps the character the visitor was meeting", async () => {
    await signIn("/sign-in?with=mara");
    expect(await screen.findByRole("heading", { name: "Mara" })).toBeInTheDocument();
    expect(companions.createCompanion).toHaveBeenCalledWith(MARA.id);
    expect(sessions.createSession).toHaveBeenCalledWith(undefined, "c-mara");
  });

  it.each(["", "?with=//evil.example", "?with=https://evil.example"])("goes to the chats when no character was chosen (%s)", async (query) => {
    await signIn(`/sign-in${query}`);
    expect(await screen.findByRole("heading", { name: "Your companions" })).toBeInTheDocument();
    expect(companions.createCompanion).not.toHaveBeenCalled();
  });

  it("opens on registration from an invitation", async () => {
    open("/join?with=mara");
    expect(await screen.findByRole("heading", { name: "Create account" })).toBeInTheDocument();
  });
});

describe("the page title (S5.1)", () => {
  it("keeps the prerendered title on arrival and uses the product name after moving on", async () => {
    document.title = "Mara: Night-shift radio host | Ember";
    open("/meet/mara");
    await screen.findByRole("heading", { name: "Mara" });
    expect(document.title).toBe("Mara: Night-shift radio host | Ember");
    await userEvent.click(screen.getByRole("link", { name: "All characters" }));
    await waitFor(() => expect(document.title).toBe("Ember"));
  });
});

describe("a shared character (S5.2)", () => {
  const TOKEN = "AbCdEf0123456789_-xyZ";
  const VEGA = { name: "Vega", backstory: "A retired starship captain.", personality: "Gruff.", tone: "Dry.", system_text: "", default_mode: "companionship" as const, avatar_key: "dusk" };
  const COPY: Persona = { id: "p-copy", slug: null, ...VEGA };

  beforeEach(() => {
    vi.mocked(companions.getSharedPersona).mockResolvedValue(VEGA);
    vi.mocked(companions.copySharedPersona).mockResolvedValue(COPY);
  });

  it("is met by a visitor, who is sent to sign up with the link kept", async () => {
    open(`/shared/${TOKEN}`);
    expect(await screen.findByRole("heading", { name: "Vega" })).toBeInTheDocument();
    expect(screen.getByText("A retired starship captain.")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("button", { name: "Make Vega yours" })).toBeEnabled());
    await userEvent.click(screen.getByRole("button", { name: "Make Vega yours" }));
    expect(await screen.findByRole("heading", { name: "Create account" })).toBeInTheDocument();
    expect(companions.copySharedPersona).not.toHaveBeenCalled();
  });

  it("becomes theirs after signing in, and opens a chat with the copy", async () => {
    vi.mocked(auth.login).mockResolvedValue(ada);
    open(`/sign-in?share=${TOKEN}`);
    await userEvent.type(await screen.findByLabelText("Email"), ada.email);
    await userEvent.type(screen.getByLabelText("Password"), "correct horse battery");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    await waitFor(() => expect(sessions.createSession).toHaveBeenCalled());
    expect(companions.copySharedPersona).toHaveBeenCalledWith(TOKEN);
    expect(companions.createCompanion).toHaveBeenCalledWith("p-copy");
  });

  it("can be tried by a visitor without an account, and the invitation keeps the link", async () => {
    vi.mocked(chat.streamChatReply).mockImplementation(async function* () {
      yield { type: StreamChunkType.Token, content: "Ahoy" };
      yield { type: StreamChunkType.Done, content: null };
    });
    open(`/shared/${TOKEN}`);
    await userEvent.click(await screen.findByRole("link", { name: "Try talking first" }));
    expect(await screen.findByText("Guest chat: nothing is saved.")).toBeInTheDocument();

    for (let i = 0; i < INVITE_AFTER; i++) {
      await userEvent.type(screen.getByPlaceholderText("Message your companion..."), `m${i}`);
      await userEvent.click(screen.getByRole("button", { name: "Send" }));
    }
    const call = vi.mocked(chat.streamChatReply).mock.calls[0];
    expect([call[3], call[4], call[5]]).toEqual([undefined, undefined, TOKEN]);
    expect(await screen.findByRole("link", { name: "Create free account" })).toHaveAttribute("href", `/join?share=${TOKEN}`);
  });

  it.each(["?share=short", "?share=../../evil", "?share=https://evil.example/aaaaaaaaaaaa"])("is ignored when the token is not one (%s)", async (query) => {
    vi.mocked(auth.login).mockResolvedValue(ada);
    open(`/sign-in${query}`);
    await userEvent.type(await screen.findByLabelText("Email"), ada.email);
    await userEvent.type(screen.getByLabelText("Password"), "correct horse battery");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByRole("heading", { name: "Your companions" })).toBeInTheDocument();
    expect(companions.copySharedPersona).not.toHaveBeenCalled();
  });

  it.each([`/shared/${TOKEN}`, "/shared/not-a-token"])("gets a useful page when the link no longer works (%s)", async (path) => {
    vi.mocked(companions.getSharedPersona).mockResolvedValue(null);
    open(path);
    expect(await screen.findByRole("link", { name: "See all characters" })).toBeInTheDocument();
  });

  it("can be reported by anyone who sees it, with a reason only", async () => {
    vi.mocked(companions.reportSharedPersona).mockResolvedValue();
    open(`/shared/${TOKEN}`);
    await userEvent.click(await screen.findByRole("button", { name: "Report this character" }));
    await userEvent.selectOptions(screen.getByLabelText("What is wrong?"), "It is hateful");
    await userEvent.click(screen.getByRole("button", { name: "Send report" }));
    expect(await screen.findByText("Thank you. We will look at this character.")).toBeInTheDocument();
    expect(companions.reportSharedPersona).toHaveBeenCalledWith(TOKEN, "hateful");
  });

  it("says when a report could not be sent, so it can be tried again", async () => {
    vi.mocked(companions.reportSharedPersona).mockRejectedValue(new Error("offline"));
    open(`/shared/${TOKEN}`);
    await userEvent.click(await screen.findByRole("button", { name: "Report this character" }));
    await userEvent.click(screen.getByRole("button", { name: "Send report" }));
    expect(await screen.findByText("The report could not be sent. Please try again.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Send report" })).toBeEnabled();
  });

  it("explains the free allowance to someone signed in who has used it", async () => {
    vi.mocked(auth.getCurrentUser).mockResolvedValue(ada);
    vi.mocked(companions.copySharedPersona).mockRejectedValue(new ApiError(403, "That needs the Companion plan.", "upgrade_required"));
    open(`/shared/${TOKEN}`);
    await waitFor(() => expect(screen.getByRole("button", { name: "Make Vega yours" })).toBeEnabled());
    await userEvent.click(screen.getByRole("button", { name: "Make Vega yours" }));
    expect(await screen.findByText("That needs the Companion plan.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "See plans" })).toHaveAttribute("href", "/billing");
  });
});

describe("someone signed in", () => {
  beforeEach(() => {
    vi.mocked(auth.getCurrentUser).mockResolvedValue(ada);
    vi.mocked(companions.listCompanions).mockResolvedValue([companion(MARA), companion(NORA)]);
    vi.mocked(sessions.listSessions).mockResolvedValue([session("n1", NORA), session("m1", MARA), session("m2", MARA)]);
  });

  it("sees their companions, most recent first", async () => {
    open("/chats");
    const names = (await screen.findAllByRole("link", { name: /Last talked/ })).map((l) => l.textContent);
    expect(names[0]).toContain("Nora");
    expect(names[1]).toContain("Mara");
  });

  it("resumes the latest chat with a companion instead of starting another", async () => {
    open("/meet/mara");
    await waitFor(() => expect(screen.getByRole("button", { name: "Start talking" })).toBeEnabled());
    await userEvent.click(screen.getByRole("button", { name: "Start talking" }));
    await waitFor(() => expect(sessions.listMessages).toHaveBeenCalledWith("m1"));
    expect(companions.createCompanion).not.toHaveBeenCalled();
    expect(sessions.createSession).not.toHaveBeenCalled();
  });

  it("sees only this companion's chats beside the conversation", async () => {
    open("/chat/m1");
    expect(await screen.findByText("Chat m2")).toBeInTheDocument();
    expect(screen.queryByText("Chat n1")).not.toBeInTheDocument();
  });

  it("closes a chat when leaving it, so it can be summarised", async () => {
    open("/chat/m1");
    await userEvent.click(await screen.findByText("Chat m2"));
    await waitFor(() => expect(sessions.closeSession).toHaveBeenCalledWith("m1"));
  });

  it("can reach the other chats on a phone, and the list folds away after choosing one", async () => {
    open("/chat/m1");
    const toggle = await screen.findByRole("button", { name: "Chats" });
    await userEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    await userEvent.click(screen.getByText("Chat m2"));
    await waitFor(() => expect(screen.getByRole("button", { name: "Chats" })).toHaveAttribute("aria-expanded", "false"));
  });

  it("cannot open a chat that is not theirs", async () => {
    open("/chat/someone-elses");
    expect(await screen.findByRole("link", { name: "See all characters" })).toBeInTheDocument();
  });

  it("is never shown the sign-in page, and a guest page leads back to the character", async () => {
    open("/try/mara");
    expect(await screen.findByRole("heading", { name: "Mara" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Start talking" })).toBeInTheDocument();
  });
});

describe("every screen", () => {
  it.each(["/", "/meet/mara", "/chats", "/chat/m1", "/create", "/companion/c-mara", "/memory/c-mara", "/you", "/billing", "/account", "/safety", "/legal", "/nowhere"])(
    "says this is an AI and is one click from safety and billing: %s",
    async (path) => {
      vi.mocked(auth.getCurrentUser).mockResolvedValue(ada);
      vi.mocked(companions.listCompanions).mockResolvedValue([companion(MARA)]);
      vi.mocked(sessions.listSessions).mockResolvedValue([session("m1", MARA)]);
      open(path);
      expect(await screen.findByRole("link", { name: "Plan & billing" })).toHaveAttribute("href", "/billing");
      expect(document.querySelector(".notice")).toHaveTextContent("You are chatting with an AI, not a person.");
      expect(screen.getAllByRole("link", { name: "About and safety" })[0]).toHaveAttribute("href", "/safety");
    },
  );
});

describe("creating a character", () => {
  beforeEach(() => {
    vi.mocked(auth.getCurrentUser).mockResolvedValue(ada);
    const vi_ = persona("vi", "", { id: "p-vi", slug: null, greeting: "" });
    vi.mocked(companions.createPersona).mockResolvedValue(vi_);
    vi.mocked(companions.createCompanion).mockResolvedValue({ ...companion(MARA), id: "c-vi", name: "Vi", persona: vi_ });
    vi.mocked(sessions.createSession).mockResolvedValue({ ...session("v1", MARA), companion_id: "c-vi" });
  });

  async function toTheEnd(): Promise<void> {
    open("/create");
    for (const pick of ["Playful", "Mischievous", "Witty"]) {
      await userEvent.click(await screen.findByRole("button", { name: pick }));
      await userEvent.click(screen.getByRole("button", { name: "Continue" }));
    }
    await userEvent.type(screen.getByLabelText("Backstory"), "Keeps a lighthouse.");
    await userEvent.click(screen.getByRole("button", { name: "Continue" }));
    await userEvent.click(screen.getByRole("button", { name: "Face 4" }));
    await userEvent.click(screen.getByRole("button", { name: "Continue" }));
    expect(screen.getByRole("button", { name: "Meet them" })).toBeDisabled();
    await userEvent.type(screen.getByLabelText("Name"), "Vi");
    await userEvent.click(screen.getByRole("button", { name: "Meet Vi" }));
  }

  it("saves what was chosen and opens a chat with them", async () => {
    await toTheEnd();
    await waitFor(() => expect(sessions.createSession).toHaveBeenCalledWith(undefined, "c-vi"));
    expect(companions.createPersona).toHaveBeenCalledWith({
      name: "Vi", backstory: "Keeps a lighthouse.", personality: "Playful and mischievous.", tone: "Witty.", system_text: "", avatar_key: LOOKS[3],
    });
  });

  it("does not write the character twice when opening the chat failed the first time", async () => {
    vi.mocked(companions.createCompanion).mockRejectedValueOnce(new Error("offline"));
    await toTheEnd();
    expect(await screen.findByText("offline")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Meet Vi" }));
    await waitFor(() => expect(sessions.createSession).toHaveBeenCalled());
    expect(companions.createPersona).toHaveBeenCalledOnce();
  });

  it("explains the free allowance and offers plans when it is used", async () => {
    vi.mocked(companions.createPersona).mockRejectedValue(new ApiError(403, "x", "upgrade_required"));
    vi.mocked(companions.listMyPersonas).mockResolvedValue([persona("iris", "", { name: "Iris" })]);
    await toTheEnd();
    expect(await screen.findByText(/first character is free, and you already wrote Iris/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "See plans" })).toHaveAttribute("href", "/billing");
  });
});

describe("when something is refused in a chat", () => {
  async function refused(code: string, path: string): Promise<void> {
    vi.mocked(chat.streamChatReply).mockImplementation(async function* () {
      throw new ApiError(403, "refused", code);
    });
    open(path);
    await userEvent.type(await screen.findByPlaceholderText("Message your companion..."), "hi");
    await userEvent.click(screen.getByRole("button", { name: "Send" }));
  }

  it.each([
    ["upgrade_required", "See plans", "/billing"],
    ["age_verification_required", "Verify my age", "/companion/c-mara"],
    ["usage_limit_reached", "See plans", "/billing"],
    ["free_capacity_reached", "See plans", "/billing"],
  ])("%s offers the next step to someone signed in", async (code, label, href) => {
    vi.mocked(auth.getCurrentUser).mockResolvedValue(ada);
    vi.mocked(companions.listCompanions).mockResolvedValue([companion(MARA)]);
    vi.mocked(sessions.listSessions).mockResolvedValue([session("m1", MARA)]);
    await refused(code, "/chat/m1");
    expect(await screen.findByRole("link", { name: label })).toHaveAttribute("href", href);
  });

  it.each(["upgrade_required", "age_verification_required", "usage_limit_reached", "free_capacity_reached"])(
    "%s offers a guest an account, keeping the character",
    async (code) => {
      await refused(code, "/try/mara");
      expect(await screen.findByRole("link", { name: "Create free account" })).toHaveAttribute("href", "/join?with=mara");
    },
  );

  it("offers nothing for an ordinary failure", async () => {
    await refused("boom", "/try/mara");
    expect(await screen.findByRole("alert")).toHaveTextContent("refused");
    expect(screen.queryByRole("link", { name: "Create free account" })).not.toBeInTheDocument();
  });
});

describe("removing a companion", () => {
  it("needs their name typed, then goes back to the chats", async () => {
    vi.mocked(auth.getCurrentUser).mockResolvedValue(ada);
    vi.mocked(companions.listCompanions).mockResolvedValue([companion(MARA)]);
    open("/companion/c-mara");
    const button = await screen.findByRole("button", { name: "Remove Mara" });
    expect(button).toBeDisabled();
    await userEvent.type(screen.getByLabelText("Type Mara to confirm"), "Nora");
    expect(button).toBeDisabled();
    await userEvent.clear(screen.getByLabelText("Type Mara to confirm"));
    await userEvent.type(screen.getByLabelText("Type Mara to confirm"), "Mara");
    await userEvent.click(button);
    expect(await screen.findByRole("heading", { name: "Your companions" })).toBeInTheDocument();
    expect(companions.deleteCompanion).toHaveBeenCalledWith("c-mara");
  });
});
