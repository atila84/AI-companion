import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { Companion, Persona } from "../types/chat";
import { CompanionPanel } from "./CompanionPanel";

vi.mock("../api/companionClient");
vi.mock("../api/ageClient");
import * as age from "../api/ageClient";
import * as client from "../api/companionClient";
import { ApiError } from "../api/http";

const refusedForAge = (): ApiError => new ApiError(403, "That is for verified adults.", "age_verification_required");

const persona = (over: Partial<Persona>): Persona => ({
  id: crypto.randomUUID(),
  slug: null,
  name: "Persona",
  backstory: "",
  personality: "",
  tone: "",
  system_text: "",
  default_mode: "companionship",
  ...over,
});

const DEFAULT = persona({ slug: "companion", name: "Default Companion" });
const STORYTELLER = persona({ slug: "storyteller", name: "Storyteller", backstory: "A game master.", default_mode: "roleplay" });
const ROMANTIC = persona({ slug: "romantic-partner", name: "Romantic Partner", default_mode: "intimate" });

const companion = (over: Partial<Companion> = {}): Companion => ({
  id: "c1",
  name: "Default Companion",
  mode: "companionship",
  persona: DEFAULT,
  created_at: "2026-01-01T00:00:00Z",
  ...over,
});

function setup(mine: Persona[] = [], ageState: "none" | "verified" | "unavailable" | "pending" | "failed" = "none") {
  vi.mocked(age.getAgeStatus).mockResolvedValue({ state: ageState, redirect_url: null });
  vi.mocked(client.getCompanion).mockResolvedValue(companion());
  vi.mocked(client.listStarters).mockResolvedValue([DEFAULT, ROMANTIC, STORYTELLER]);
  vi.mocked(client.listMyPersonas).mockResolvedValue(mine);
  vi.mocked(client.updateCompanion).mockImplementation(async (_id, changes) =>
    companion({ ...(changes.mode ? { mode: changes.mode } : {}) }),
  );
  render(<CompanionPanel onClose={vi.fn()} />);
}

beforeEach(() => {
  vi.stubGlobal("confirm", vi.fn(() => true));
});

describe("CompanionPanel", () => {
  it("shows the starters, marks the current one and flags the adult persona", async () => {
    setup();

    expect(await screen.findByRole("button", { name: /Storyteller/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Default Companion.*Current/ })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: /Romantic Partner.*18\+/ })).toBeInTheDocument();
  });

  it("picking an ordinary starter sends only the persona, so the server decides name and mode", async () => {
    setup();

    await userEvent.click(await screen.findByRole("button", { name: /Storyteller/ }));

    await waitFor(() => expect(client.updateCompanion).toHaveBeenCalledWith("c1", { persona_id: STORYTELLER.id }));
    expect(window.confirm).not.toHaveBeenCalled();
  });

  it("picking the adult persona explicitly requests the intimate mode (the server decides who may)", async () => {
    setup();

    await userEvent.click(await screen.findByRole("button", { name: /Romantic Partner/ }));

    await waitFor(() => expect(client.updateCompanion).toHaveBeenCalledWith("c1", { persona_id: ROMANTIC.id, mode: "intimate" }));
    expect(window.confirm).not.toHaveBeenCalled();
  });

  it("when the server wants a verified adult, offers verification instead of an error", async () => {
    setup();
    vi.mocked(client.updateCompanion).mockRejectedValueOnce(refusedForAge());
    vi.mocked(age.getAgeStatus).mockResolvedValue({ state: "none", redirect_url: null });

    await userEvent.selectOptions(await screen.findByLabelText("Mode"), "intimate");

    expect(await screen.findByText("Verified adults only (18+)")).toBeInTheDocument();
    expect(within(screen.getByRole("alert")).getByRole("button", { name: "Verify my age" })).toBeInTheDocument();
    expect(screen.queryByText(/That is for verified adults/)).not.toBeInTheDocument();
  });

  it("verifies, then retries exactly what was refused", async () => {
    setup();
    vi.mocked(client.updateCompanion).mockRejectedValueOnce(refusedForAge());
    vi.mocked(age.getAgeStatus).mockResolvedValue({ state: "none", redirect_url: null });
    vi.mocked(age.startAgeVerification).mockResolvedValue({ state: "verified", redirect_url: null });

    await userEvent.selectOptions(await screen.findByLabelText("Mode"), "intimate");
    await userEvent.click(within(await screen.findByRole("alert")).getByRole("button", { name: "Verify my age" }));

    await waitFor(() => expect(client.updateCompanion).toHaveBeenCalledTimes(2));
    expect(client.updateCompanion).toHaveBeenLastCalledWith("c1", { mode: "intimate" });
    await waitFor(() => expect(screen.queryByText("Verified adults only (18+)")).not.toBeInTheDocument());
  });

  it("sends the user to the vendor when verification needs a redirect", async () => {
    setup();
    vi.mocked(client.updateCompanion).mockRejectedValueOnce(refusedForAge());
    vi.mocked(age.getAgeStatus).mockResolvedValue({ state: "none", redirect_url: null });
    vi.mocked(age.startAgeVerification).mockResolvedValue({ state: "pending", redirect_url: "https://vendor.example/v" });
    const location = { href: "" };
    vi.stubGlobal("location", location);

    await userEvent.selectOptions(await screen.findByLabelText("Mode"), "intimate");
    await userEvent.click(within(await screen.findByRole("alert")).getByRole("button", { name: "Verify my age" }));

    await waitFor(() => expect(location.href).toBe("https://vendor.example/v"));
  });

  it("says plainly that 18+ is off when no provider is configured, with no verify button", async () => {
    setup([], "unavailable");
    vi.mocked(client.updateCompanion).mockRejectedValueOnce(refusedForAge());
    vi.mocked(age.getAgeStatus).mockResolvedValue({ state: "unavailable", redirect_url: null });

    await userEvent.selectOptions(await screen.findByLabelText("Mode"), "intimate");

    const card = await screen.findByRole("alert");
    expect(within(card).getByText(/not available yet/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Verify my age" })).not.toBeInTheDocument();
  });

  it("'Not now' dismisses the offer and changes nothing", async () => {
    setup();
    vi.mocked(client.updateCompanion).mockRejectedValueOnce(refusedForAge());
    vi.mocked(age.getAgeStatus).mockResolvedValue({ state: "none", redirect_url: null });

    await userEvent.selectOptions(await screen.findByLabelText("Mode"), "intimate");
    await userEvent.click(await screen.findByRole("button", { name: "Not now" }));

    expect(screen.queryByText("Verified adults only (18+)")).not.toBeInTheDocument();
    expect(client.updateCompanion).toHaveBeenCalledTimes(1);
  });

  it("other modes are saved straight away", async () => {
    setup();

    const mode = await screen.findByLabelText("Mode");
    vi.mocked(age.getAgeStatus).mockClear();

    await userEvent.selectOptions(mode, "roleplay");

    expect(client.updateCompanion).toHaveBeenLastCalledWith("c1", { mode: "roleplay" });
    expect(age.getAgeStatus).not.toHaveBeenCalled();
  });

  it("renames the companion on blur, ignoring blank or unchanged names", async () => {
    setup();
    const name = await screen.findByLabelText("Name");

    await userEvent.click(name);
    await userEvent.tab();
    expect(client.updateCompanion).not.toHaveBeenCalled();

    await userEvent.clear(name);
    await userEvent.type(name, "Nova");
    await userEvent.tab();
    await waitFor(() => expect(client.updateCompanion).toHaveBeenCalledWith("c1", { name: "Nova" }));
  });

  it("creates a custom character and lists it", async () => {
    setup();
    const created = persona({ name: "Captain Vega", backstory: "A retired captain." });
    vi.mocked(client.createPersona).mockResolvedValue(created);

    await userEvent.click(await screen.findByRole("button", { name: "+ Create your own character" }));
    expect(screen.getByRole("button", { name: "Save character" })).toBeDisabled();
    await userEvent.type(screen.getByLabelText("Name", { selector: "input[required]" }), "Captain Vega");
    await userEvent.type(screen.getByLabelText("Backstory"), "A retired captain.");
    await userEvent.click(screen.getByRole("button", { name: "Save character" }));

    await waitFor(() =>
      expect(client.createPersona).toHaveBeenCalledWith(expect.objectContaining({ name: "Captain Vega", backstory: "A retired captain." })),
    );
    expect(await screen.findByRole("button", { name: /Captain Vega/ })).toBeInTheDocument();
  });

  it("tells the author their text can never change the safety rules", async () => {
    setup();

    await userEvent.click(await screen.findByRole("button", { name: "+ Create your own character" }));

    expect(screen.getByText(/can never change the app's safety rules/)).toBeInTheDocument();
  });

  it("shows the server's reason when a character cannot be saved", async () => {
    setup();
    vi.mocked(client.createPersona).mockRejectedValue(new Error("You can have at most 20 custom personas"));

    await userEvent.click(await screen.findByRole("button", { name: "+ Create your own character" }));
    await userEvent.type(screen.getByLabelText("Name", { selector: "input[required]" }), "Too many");
    await userEvent.click(screen.getByRole("button", { name: "Save character" }));

    expect(await screen.findByText("You can have at most 20 custom personas")).toBeInTheDocument();
  });

  it("deletes a custom character only after confirmation", async () => {
    const mine = persona({ name: "Captain Vega" });
    setup([mine]);
    vi.mocked(client.deletePersona).mockResolvedValue(undefined);
    vi.stubGlobal("confirm", vi.fn(() => false));

    await userEvent.click(await screen.findByRole("button", { name: "Delete" }));
    expect(client.deletePersona).not.toHaveBeenCalled();

    vi.stubGlobal("confirm", vi.fn(() => true));
    await userEvent.click(screen.getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(client.deletePersona).toHaveBeenCalledWith(mine.id));
    await waitFor(() => expect(screen.queryByRole("button", { name: /Captain Vega/ })).not.toBeInTheDocument());
  });

  it("shows a verified user that they only need to do it once, with no button", async () => {
    setup([], "verified");

    expect(await screen.findByText(/Verified. You only need to do this once/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Verify my age" })).not.toBeInTheDocument();
  });

  it("lets an unverified user start verification without being refused first", async () => {
    setup([], "none");
    vi.mocked(age.startAgeVerification).mockResolvedValue({ state: "verified", redirect_url: null });

    await userEvent.click(await screen.findByRole("button", { name: "Verify my age" }));

    await waitFor(() => expect(age.startAgeVerification).toHaveBeenCalledOnce());
    expect(await screen.findByText(/Verified. You only need to do this once/)).toBeInTheDocument();
  });

  it("explains when verification is not available at all", async () => {
    setup([], "unavailable");

    expect(await screen.findByText(/18\+ features are switched off/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Verify my age" })).not.toBeInTheDocument();
  });

  it("shares one of your characters, shows its link, and stops sharing", async () => {
    const mine = persona({ name: "Vega" });
    vi.mocked(client.shareUrl).mockImplementation((token) => `https://app.example/shared/${token}`);
    vi.mocked(client.sharePersona).mockResolvedValue({ ...mine, share_token: "tok123tok123tok123" });
    vi.mocked(client.unsharePersona).mockResolvedValue({ ...mine, share_token: null });
    setup([mine]);

    await userEvent.click(await screen.findByRole("button", { name: "Share" }));
    expect(client.sharePersona).toHaveBeenCalledWith(mine.id);
    expect(await screen.findByLabelText("Link to Vega")).toHaveValue("https://app.example/shared/tok123tok123tok123");

    await userEvent.click(screen.getByRole("button", { name: "Stop sharing" }));
    expect(client.unsharePersona).toHaveBeenCalledWith(mine.id);
    await waitFor(() => expect(screen.queryByLabelText("Link to Vega")).not.toBeInTheDocument());
  });

  it("says why a character cannot be shared", async () => {
    vi.mocked(client.sharePersona).mockRejectedValue(new ApiError(409, "Romantic / intimate (18+) characters cannot be shared."));
    setup([persona({ name: "Vega" })]);
    await userEvent.click(await screen.findByRole("button", { name: "Share" }));
    expect(await screen.findByText("Romantic / intimate (18+) characters cannot be shared.")).toBeInTheDocument();
  });
});
