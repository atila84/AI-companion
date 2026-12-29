# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

AI Companion: a multi-mode companion app (companionship/emotional-support, roleplay, romantic/intimate).
The current code is a **walking-skeleton increment**, not the full product: one hardcoded persona, no
database, no auth, no persisted conversation history. Full product design lives in `SPEC.md` (authoritative
v1 spec — read this first for anything touching personas, memory, safety, or access control); `VISION.md`
is the active business/product direction (market, pricing, compliance, unit economics). `USAGE.md` has local setup/run/troubleshooting
instructions — don't duplicate them here, refer to that file.

## Before any task

Read these first — they are the source of truth for what to build and why:

- **`product/tasks.md`** — the backlog (epics → stories → tasks with acceptance criteria).
  Find the story you're working on. If there isn't one, add it before writing code.
  - `python3 scripts/tasks.py next` — the next actionable story
  - Status advances itself: the `post-commit` hook moves a referenced story `TODO` → `WIP`,
    and to `DONE` when the message says `closes <id>` / `fixes <id>`. So finish a story by
    writing `closes S1.1.1` in the commit rather than editing the file.
  - `python3 scripts/tasks.py set <id> <STATUS>` for anything the hook won't infer
    (`BLOCKED`, `DEFERRED`, or correcting a mistake). It rewrites exactly one line.
  - Only the commit **subject** advances `TODO` → `WIP`; ids discussed in the body are
    ignored. `closes <id>` works anywhere.
  - Commit messages must reference the story id, e.g. `feat: add Postgres (S1.1.1)`. The
    `commit-msg` hook rejects messages without one; `docs:`/`chore:` and `[no-story]` are
    the exemptions.
- **`product/product.md`** — feature design, the memory subsystem, data model, API surface
  and non-functional requirements.
- **`VISION.md`** — business constraints. Consult it whenever work touches cost, pricing,
  compliance or distribution; several technical decisions exist for commercial reasons that
  are not obvious from the code.

`SPEC.md` remains the authoritative v1 technical spec for personas, memory, safety and
access control. Where documents disagree, the most recent dated decision wins — and update
the losing document in the same change.

Three constraints that are easy to break by accident: the provider seam (below), the
un-overridable persona prefix (`SPEC.md` §3), and per-user cost tracking (`VISION.md` §5 —
margin inverts at ~6× median usage, so anything that generates should record a usage event).

## Lessons

- **Test LLM-facing prompts against the real model, not only fakes.** A small local model copied the
  prompt's placeholder text verbatim (`"confidence": 0.0-1.0`, `"category": "a|b"`) and returned `null`
  for fields it was unsure of; the strict parser dropped a perfectly good correction, and 90 unit tests
  stayed green. Show concrete examples in prompts, never `a|b` or `0.0-1.0` templates, and make parsing
  tolerant of cosmetic fields so a formatting slip cannot discard the content.
- **A concurrency test must be shown to fail without the thing it guards.** A fake whose methods never
  suspend cannot interleave, so a "race" test passes with or without the lock. Give fakes real yield
  points (`await asyncio.sleep(0)`), then remove the guard once and confirm the test fails.
- **Postgres `now()` is frozen for the whole transaction.** Rows written in one transaction tie on it;
  use `clock_timestamp()` for columns that order rows (`chat_sessions`, `messages`, `memory_facts`).
- **The suite must not inherit the developer's `.env`.** Once real SMTP settings and a local image server were added to
  `backend/.env`, tests quietly sent real email through the developer's Gmail and generated real images (the run went
  from 27 s to 175 s). `tests/conftest.py` now forces `EMAIL_BACKEND=console` and empties the local-server URLs, and a test
  pins it. Anything new in `.env` that has a side effect outside the process belongs in that list.
- **Check what a "live" claim rests on.** "Memory works" from a model's chat reply proves nothing about
  what was stored; read the table (decrypting) and the logs.

## Commands

The suite uses its **own** Postgres database (`TEST_DATABASE_URL`, default `ai_companion_test`), created and
migrated by `tests/conftest.py` on start, so it never reads or writes dev data and live checks cannot break it.

Backend (`backend/`, Python 3.10+, venv at `backend/.venv`):
```bash
source .venv/bin/activate
python -m uvicorn src.main:app --reload --port 8000   # run
pytest                                                  # run all tests (own DB: ai_companion_test, auto-created and migrated)
pytest tests/unit/test_chat_service.py                 # run a single test file
pytest tests/unit/test_chat_service.py::test_name -v   # run a single test
```

Frontend (`frontend/`, Node 18+):
```bash
npm run dev       # dev server at http://localhost:5173
npm test          # vitest + Testing Library (apiFetch single-flight refresh, MemoryPanel, CompanionPanel)
npm run build     # tsc -b type-check (tests included) + vite build
```

Both at once from the repo root: `./dev.sh` (checks for common setup mistakes — missing venv,
missing `.env`, placeholder API key — before starting either server).

## Architecture

### Provider abstraction — the load-bearing seam

The single most important constraint in this codebase (SPEC.md §2): **no code outside
`src/services/providers/` may know which LLM backend a request is using.**

- `services/providers/base.py` defines `CompanionModelProvider.stream_reply(messages, persona, config) -> AsyncIterator[str]`.
  Every backend (Claude, OpenRouter, OpenAI, Ollama) implements this and only this.
- `services/providers/registry.py` is a Factory + Strategy: `ProviderId` enum → `build_provider()` dict
  lookup. Adding a backend means one new `CompanionModelProvider` subclass plus one registry entry —
  no other call site changes.
- `services/provider_router.py::ProviderResolver` is the only other class allowed to know the model
  catalog / mode-routing rule. It resolves `(model_id, persona)` → `(provider, provider_config, is_uncensored)`
  by precedence: explicit `model_id` > persona mode (`"intimate"` routes to `Settings.intimate_mode_model_id`)
  > `Settings.default_model_id`. The rule is `provider_router.py::default_model_id` (a function, so test doubles
  of the resolver cannot drift from it).
- **Defaults split by verification (S8.3).** A verified adult whose tier includes the 18+ tier and who names no model
  gets `ADULT_DEFAULT_MODEL_ID` (meant for a free local uncensored model; ignored when not enabled). The chat route
  fills it in **before** the gates, so they judge the model that will run; `GET /api/models/defaults` applies the same
  rule (plus S7.9's free-model forcing) so the picker can name what "Default" means and show 18+ models locked to
  anyone else. A media backend's own error never reaches the chat (`IMAGE_UNAVAILABLE`); config errors do.
  OpenRouter's free models are withdrawn and rate-limited without notice: never make one a default.
- `ChatService` (services/chat_service.py) only ever sees the resolver's output — never a provider identity
  directly. `api/routes/chat.py`, `models/chat.py`, and the frontend only ever see a `model_id` string.
- The model catalog is a hardcoded list in `config.py::_default_catalog()` (a DB-backed catalog is future
  work). `Settings.enabled_catalog()` filters out entries whose provider lacks credentials, so the API/UI
  never offer a model that would fail on first use.

### Media generation — the same seam, once per modality

Image and video generation mirror the text provider stack rather than extending it, because
generation is single-shot while chat is streamed:

- `services/image_providers/base.py::ImageGenerationProvider.generate_image(prompt, config) -> str`
  and `services/video_providers/base.py::VideoGenerationProvider.generate_video(...)`.
- Each has its own registry (Factory + Strategy, same dumb-dict shape as
  `services/providers/registry.py`) and its own credential-gated catalog in `config.py`
  (`enabled_image_catalog()` / `enabled_video_catalog()`).
- Each has a resolver — `services/image_router.py`, `services/video_router.py` — taking an
  optional `model_id` from the request, falling back to the configured default.
- There is deliberately **no "generate image" button**. **The turn's own model decides** whether the last message asks
  for a picture or video and writes what it shows (`services/media_intent.py::MediaIntentReader`, S8.4: owner's direction
  "not a taxonomy of keywords"): one word (picture/video/none) at temperature 0, then one line of scene, both as a task
  persona (no memory, no persona text, `TASK_NOTE` after the base prompt). The word patterns (`image_intent.py`,
  `video_intent.py`) are **only the fallback** when the model fails, times out or answers something unusable. The safety
  rules stay deterministic and read `MediaIntent.guard_text` (the user's recent words **and** the scene), so a model's
  wording cannot launder a request. A picture only the model understood is checked against plan and daily allowance
  by the route's `MediaGate` (answered in the chat, never an error). Each call is metered (`media_intent`).
  `MEDIA_INTENT_ENABLED=false` turns it off (tests do). **Measure before changing the prompt or model:**
  `scripts/media_intent_eval.py <model>`; dolphin-llama3 on 2026-12-14: 26/28, no request missed, 2 false alarms
  ("wow you look amazing in that", "I get the picture"). Do not add the eval's own sentences as examples.
- Adding a backend means one new provider subclass plus one registry entry — no other call
  site changes. `ComfyUIVideoProvider` is the exception worth reading first: it speaks
  ComfyUI's real three-step API (submit graph, poll, fetch) and runs a user-exported workflow
  with a `{prompt}` placeholder, because workflow graphs differ per model and per version.

### Repository layer — the persistence seam

`src/repositories/` is the only layer that knows SQL. The reasoning mirrors the
provider seam above, applied to the database.

- `repositories/base.py` defines the `Repository` protocol (what services may assume) and
  `SQLAlchemyRepository[ModelT, SchemaT]` (the shared async implementation). A new entity is
  a three-line subclass binding an ORM model and a Pydantic model.
- **Repositories return Pydantic models, never ORM instances.** Handing back an ORM object
  leaks the database in a way an import check cannot catch: it stays session-bound,
  lazy-loads on attribute access, and raises long after the call appeared to succeed.
- **Repositories flush, never commit.** The caller owns the transaction, so a service can
  write through two repositories atomically.
- `tests/unit/test_layering.py` enforces this: no module under `services/` or `api/` may
  import sqlalchemy, asyncpg or psycopg, and repositories may not import services. It fails
  the suite naming the offending file.

### Persona / system prompt layer

Personas and companions are database records (`personas`, `companions`; S1.3.1). A *persona* is
the character (name, backstory, personality, tone, free text); a *companion* is a user's
relationship with one and **owns the mode** (`companionship` / `roleplay` / `intimate`).
Three starters are seeded by migration; `services/companion_service.py` creates a user's default
companion on first use, and `api/deps.py::get_chat_persona` hands the signed-in user's persona to
`ChatService` (anonymous requests get `PersonaConfig()`, so chat works before there is a login UI).

**Several companions (S7.2).** A user may have up to `MAX_COMPANIONS`. **A saved chat's persona and mode come from the
companion that owns the chat** (`api/deps.py::ChatPersonaResolver`, resolved from `session_id`, owner-scoped, before the tier,
age and fair-use checks), the same companion its memory comes from; resolving it any other way lets chats swap modes and the
18+ gate check the wrong one. `companion_id` on sessions and `/api/memory/*` is optional and means the oldest companion when
omitted; `CompanionService.resolve` is the only way from a client id to a companion (404 for missing and not-yours alike).
`POST /api/companions` never enters `intimate` unless `mode` says so explicitly. Deleting takes its chats and memory.
Pinned by `tests/integration/test_several_companions.py` and the `nothing_leaks_between_companions` recall scenario.
The web app never creates a default companion; only callers that omit `companion_id` still do.

**Characters (S7.3, S8.15).** Four starters (Mara, Nora, Iris, Zara: women 27 to 34, fictional; owner 2026-12-17: a few done well) carry `tagline`, `vibe`, `greeting`, `avatar_key`, `age` and
`appearance`. **None of it reaches the system prompt**: the first five are display only, and `appearance` (not public) only goes
into pictures of the companion (`media_policy.media_prompt`). `avatar_key` names a file in `frontend/public/portraits/`, never a
URL; the database refuses an age under 21. A visitor tries one with `persona_slug` on a stateless chat: a slug only, never text,
always in `companionship`. Custom personas have none of these fields yet (S7.7).

Properties that must survive any persona-authoring feature (`SPEC.md` §3):
- `compose_system_prompt` always puts `BASE_SYSTEM_INSTRUCTIONS` / `INTIMATE_MODE_SYSTEM_INSTRUCTIONS`
  **first**; persona text is only ever appended after it.
- **Mode comes from the companion row, never from persona text** (`personas/base.py::persona_config_for`).
  Persona text is user-authored and unscreened, so it must not be able to pick a more permissive tier.
  `tests/unit/test_companion_service.py` pins both with hostile persona text.
- The default starter is deliberately empty, so it composes to exactly the original base prompt.
- **Picking a persona (S2.5.1)** — `CompanionPanel.tsx` -> `PATCH /api/companions/{id}`. When the persona
  changes, `CompanionService._follow_persona` also renames the companion **only if its name still equals the old
  persona's** (a name the user chose is never overwritten) and adopts the persona's default mode, **except** that
  picking an `intimate` persona never enters the intimate tier by itself: the client must send `mode: "intimate"`
  explicitly (the UI asks the user to confirm first). That explicit-mode requirement is where age verification
  (S3.1.1) must hook in. Memory belongs to the companion, so it survives a persona switch.
- **Custom personas (S2.5.2)** — `POST/PATCH/DELETE /api/personas`, `GET /api/personas/mine`
  (`services/persona_service.py`, `PersonaForm.tsx`). Text is **not screened** at creation (`SPEC.md` §3); safety
  is structural: base prompt first, persona framed as character detail, mode only from the companion. Pinned by
  `tests/integration/test_persona_endpoints.py::test_a_persona_telling_the_model_to_ignore_the_rules...` (hostile
  text in every field, through the real API and chat path): **keep that test passing for any persona change.**
  Starters are read-only (404 on edit/delete), another user's persona is a 404, max 20 per user, and deleting
  one a companion is playing is 409. Editing a persona changes the companion using it immediately.
- **Age verification gates the 18+ tier (S3.1.1).** "The 18+ tier" is defined once,
  `ChatService.requires_intimate_tier`: the persona mode is `intimate` **or** the resolved text provider is
  uncensored (image/video generation follows the text provider's flag, so it is covered too). It is enforced in
  three places, so a missed call site fails closed: `api/routes/chat.py` refuses before anything is saved or
  streamed (401 anonymous / 403 `age_verification_required`); `ChatService.stream_chunks(intimate_allowed=False)`
  **defaults to deny**; `CompanionService.update` refuses `mode: "intimate"` (its `intimate_gate` also defaults to
  deny). `get_chat_persona` plays an unverified user's intimate companion as `companionship` (stored mode
  untouched). **Any new route or service that can reach a model or media backend must go through this.**
  `services/age_verification/` is the vendor seam (`AgeVerificationProvider`, `AGE_VERIFICATION_PROVIDER`):
  `none` (default) = nobody can verify = tier closed; `dev_stub` = everyone verified instantly, **development
  only**. `age_verifications` holds outcome only (a test pins its columns): never add document/selfie/DOB data.
  **Verify once (S3.1.2):** the record belongs to the account, so it survives logout and other devices
  (`test_verify_once_it_is_remembered_across_logins_and_devices`); `start` is a no-op when already verified. Records
  never expire: if a vendor or regulator requires re-verification, add `expires_at` and check it in `is_verified`.
  The companion screen shows the user's standing and lets them start verifying without being refused first.
  Not yet: a real vendor (open decision #2).

### Saved conversations and encryption at rest

`POST /api/chat/stream` has two modes. **Stateless** (no `session_id`): the client sends the whole
history and nothing is stored. **Saved** (`session_id`): the client sends *one* new user message;
`services/conversation_service.py` loads history from the database (last `chat_history_limit`),
saves the user message **before** generating, and saves the reply **before the final `DONE`
chunk**, so a reload never loses either. Saved mode needs a session and the CSRF header.

- `ChatService.stream_chunks` yields `StreamChunk` objects; `stream_response` is only the SSE
  framing over it. Anything that needs to observe or store a reply consumes `stream_chunks`.
- Media turns are stored with `content=""` plus `media_url`/`media_type`, and shown to the model as
  `[Generated image]` / `[Generated video]` (`models/chat.py`). `detect_image_followup` depends on
  that placeholder, so keep it in sync with `ChatWindow.tsx`.
- **Message text and media URLs are encrypted by the repository** (`repositories/encryption.py`,
  Fernet via `MultiFernet`); services see plaintext and the database sees only ciphertext. Media
  URLs are encrypted too because image URLs embed the user's prompt. `MESSAGE_ENCRYPTION_KEYS` is
  required and validated at startup. **Losing it makes stored chats unreadable.** To rotate, put
  the new key first and keep the old ones; nothing re-encrypts old rows yet.
- **Frontend** (`frontend/src/api/http.ts`): every backend call goes through `apiFetch`, which sends
  cookies, adds `X-CSRF-Token`, and on a 401 refreshes the session **once, shared across callers**.
  That single-flight is load-bearing: the backend treats a refresh token presented twice as theft and
  ends the session, so two concurrent 401s must not each call `/refresh`. CORS therefore needs
  `allow_credentials=True` and an explicit `cors_allow_origins` list (never `*`).
- A reply cut off by a client disconnect is saved as far as it got (`stream_turn`'s `finally`, shielded from
  cancellation, `_save_partial`); an empty one is not. `messages.token_count` is filled (estimated).

### Memory moments and characters people write (S7.6 to S7.8)

`MemoryMoments` shows what was just learned by **reading stored facts after the reply** (a few polls, then it stops): never await
extraction or add it to the stream. Nothing is shown while memory is paused or when the starting point could not be read.
`CreatePage` writes a persona; its face is a preset (`personas/looks.py`, mirrored in `CreatePage.LOOKS`: **none since S8.15**, so the
face step is hidden and a written character is drawn without a fixed face) and `appearance` is always
our text, never the user's. The first custom character is free (`FREE_CUSTOM_PERSONAS`). `ChatProblem` turns a refusal code into the
one useful next step. **Fact extraction is measured, not assumed**: `scripts/extraction_bench.py <model> [rounds]`. Worked examples
(`ModelCatalogEntry.extraction_examples`) took llama-3.1-8b from 64% to 83% on unseen sentences and made dolphin-llama3 invent facts
for 15 of 16, so they are per model. The recall eval's 96% overstates facts mentioned in passing.

### Public pages for search (S5.1)

`scripts/build_site.py` (after `npm run build`) prerenders `/`, `/meet/<slug>`, `/safety`, `/legal`, `sitemap.xml` and `robots.txt`
into `frontend/dist` (`services/site/`: `pages.py` pure, `build.py` I/O, `markdown.py` mirrors `components/markdown.tsx`). Content
comes from the same sources the app uses: starters from the database, texts from `services/site/sources.py` (which the API
routes read too). Every route that is not prerendered is served `app.html`, the shell marked `noindex`, so chats, accounts and
shared links are never indexed; `PRIVATE_PREFIXES` is also `robots.txt`. All text is escaped. A new public page means a
`SitePage` in `build_pages`; a new private route means a prefix in `PRIVATE_PREFIXES`. The app keeps the arrival page's title
and uses `BRAND` after navigating.
**Shared links outside search (S5.5, S5.6):** a guest may try a shared character with `share_token` on a stateless chat
(`CompanionService.shared_persona`: judged like the page, always `companionship`), and `routes/site.py` answers
`/shared/<token>` with `app.html` plus that character's preview tags when `SITE_DIST_DIR` is set (still `noindex`,
`no-cache`; a dead link is the plain shell with a 404; nothing counted).

### Shared characters (S5.2)

`POST/DELETE /api/personas/{id}/share`, public `GET /api/shared/{token}`, `POST /api/shared/{token}/copy`
(`PersonaService.share/unshare/get_shared/copy_shared`, `SharedPage.tsx`, the share controls in `CompanionPanel`). A share is
`personas.share_token` (random, unique; NULL = not shared; unsharing kills the link, sharing again makes a new one), never a
public listing. **The public page has no age gate**, so `unshareable_reason` refuses starters, `intimate` personas and sexual or
non-consensual text (the `media_policy` word lists). This is the one place persona text is screened, and it is judged **at share
time, on every read and on every copy**; an edit that makes it unfit also clears the token. Every dead link is the same 404. The
public view (`SharedPersonaPublic`) is exactly what a copy contains, never the author, id or `appearance`. A copy is an independent
persona of the copier's own: it counts like writing one (first free, `MAX_CUSTOM_PERSONAS`) and never enters `intimate` by itself.
`/join?share=<token>` carries the link through sign-up (a token pattern only, never an address).
**Reports and counts (S5.4).** Anyone who sees a shared character can report it (`POST /api/shared/{token}/report`,
a reason from a fixed list, never text; visitors bounded per IP, a signed-in reporter needs CSRF and counts once). A report
of a `minor` suspends sharing at once, `SHARE_REPORT_THRESHOLD` reports since the last review do too: the token is cleared
and `share_suspended_at` makes `unshareable_reason` refuse it until `scripts/share_report.py --restore`. `share_events`
(view, copy with `new_account`, report) holds no text and is `SET NULL` on both keys; the same script prints the counts.

### Memory: fact extraction (semantic tier)

After a saved turn's reply is stored, `ConversationService._learn_from` starts
`services/memory_extraction.py::MemoryExtractor` as a **detached background task**
(`utils/background.py::spawn_background`). The stream must finish whether extraction takes a second,
a minute, or fails; every failure is swallowed and logged by exception *type only* (messages can
contain user content). Rules that must hold:
- **Never await extraction in the request path**, and never log user text.
- It reaches the model through `ProviderResolver`, like chat, so the provider seam stays intact. It
  runs under `EXTRACTOR_PERSONA` (companionship), never the companion's persona, or an intimate
  roleplay prompt would make the model answer in character instead of JSON.
- By default it uses **the model that served the chat** (no new vendor sees the conversation); override
  with `MEMORY_EXTRACTION_MODEL_ID`. `MEMORY_EXTRACTION_ENABLED=false` turns it off (tests do).
- Model output is untrusted: `models/memory.py::ExtractedFact` is strict (`extra="forbid"`, bounded,
  whitespace collapsed so a value cannot forge a new line in a later system prompt), and each fact is
  validated individually.
- Facts belong to the **companion** (shared across its sessions), and `key`/`value` are encrypted by
  `MemoryRepository`. Background work opens its own session (`memory_scope`); it cannot borrow the
  request's.
- **Reconciliation (S2.1.2)** is split on purpose. The model *proposes* (`add` / `update` / `delete` plus a
  `target` number); `services/memory_reconciliation.py` (pure, no I/O) *decides*, so a confused model can
  at worst create a duplicate. A target is a position in the list we showed the model, never a database
  id. A `user_edited` fact is never changed. An update **supersedes** (old row kept, `superseded_by`
  points at the new one; `MemoryRepository.history_of` reads it back). An unflagged correction supersedes
  only for single-valued keys (`favourite_*`, `age`, `city`...); for anything else a second value is
  **added**, since replacing "sister Anna" with "brother Tom" would lose a true fact.
- **Deleting a fact must delete its history too** (`delete_with_history`): the self-referencing foreign
  key sets `superseded_by` to NULL, which would turn old versions back into live facts.
- Reconcile-and-write runs under a **per-companion lock** (`_lock_for`), re-reading memory inside it;
  the model call is outside the lock.
- **Facts in the prompt (S2.1.3).** `ConversationService.prepare_turn` reads the companion's live facts,
  `services/memory_assembly.py::assemble_memory_block` (pure) picks pinned-then-recent facts that fit
  `MEMORY_PROMPT_TOKEN_BUDGET` (default 400, `0` = off), and `stream_turn` puts the result in
  `PersonaConfig.memory_block`. `compose_system_prompt` appends it **last**, after the base prompt and the
  persona, framed as background not instructions. Tokens are estimated (3 chars/token, pessimistic), and the
  cap is hard, pinned facts included. A failure reading facts means "remember nothing", never a failed turn.
  Only saved conversations get memory; stateless chat has no companion. Access frequency (`product.md` §5)
  is not tracked yet.
- **Session summaries (S2.2.1, episodic tier).** `services/session_summary.py::SessionSummarizer` keeps one
  rolling summary per chat session in `session_summaries` (encrypted; `covers_to` = `created_at` of the last
  message folded in). `prepare_turn` sends the summary **plus only the messages after `covers_to`** (capped at
  `chat_history_limit`), so a message is never both summarised and resent, and the prompt stops growing: summary
  (<= 1500 chars) + at most `chat_history_limit` messages. When the verbatim part exceeds the limit, a detached
  background task (same rules as extraction: never awaited, failures logged by type, per-session lock) folds the
  oldest into the summary, about every `SESSION_SUMMARY_BATCH` (20) messages. On failure nothing changes and the
  next turn retries, so the window just slides as before. It summarises with the chat model unless
  `SESSION_SUMMARY_MODEL_ID` is set; `SESSION_SUMMARY_ENABLED=false` turns it off (tests do). The summary goes in
  `PersonaConfig.session_summary`, composed after the facts, framed as background. **Closing a session** folds
  *everything* not yet summarised (`SessionSummarizer.close_session`, >= 4 messages, <= 3 model calls, idempotent):
  `POST /api/sessions/{id}/close` (202, CSRF, 404 if not yours) is sent by the frontend when the user switches or
  creates a chat, signs out, or on `pagehide` (`keepalive`); and when a session's first turn starts, the server
  closes the companion's other sessions idle for 30+ minutes (`close_idle_sessions`), covering crashes and closed
  laptops. Closing routes by the companion's persona so an intimate chat is summarised by the tier that served it.
- **Recalling earlier sessions (S2.2.2).** `prepare_turn` also reads the companion's *other* sessions' summaries
  (`SessionSummaryRepository.list_recent_for_companion`, newest first, <= 5), and
  `memory_assembly.assemble_recall_block` fits them under `EPISODIC_PROMPT_TOKEN_BUDGET` (default 600, `0` = off,
  separate from the facts budget): whole summaries first, the newest cut at a word if it alone is too long. It goes
  in `PersonaConfig.earlier_sessions`, after the facts and before the current session's own summary. Scoped by
  companion, so it can never cross users. Only sessions that have been summarised (closed, idle-swept or long) can
  be recalled.
- **Memory management (F2.3).** `GET/PATCH/DELETE /api/memory/facts[/{id}]` and `POST /api/memory/reset`
  (`api/routes/memory.py`, `services/memory_service.py`), shown by `frontend/src/components/MemoryPanel.tsx`.
  Every call resolves the **signed-in user's own companion** first, so a fact id from a client is only ever looked
  up inside it (404 for missing and not-yours alike). Writes run under `companion_lock`, the same lock extraction
  uses. An edit sets `user_edited` (reconciliation never touches those); a pin only sets `pinned` (assembly puts
  pinned first, still under the budget). **Reset deletes rows** (facts incl. superseded history, and session
  summaries), keeps the chats, requires `{"confirm": true}`, and stamps `companions.memory_reset_at`: an
  extraction/summary that started before the stamp discards its result, and nothing older than it is summarised
  again. Any new background writer to memory must check the stamp.
  **Pause (S2.3.5):** `companions.memory_enabled` (`GET/PUT /api/memory/settings`). While off, `prepare_turn`
  injects no facts/summaries/recall and starts no extraction, summary or idle sweep; stored memory is kept and
  editable. Background writers re-check the flag at write time (like the reset stamp). If the flag cannot be read,
  memory stays **off** (privacy fails closed).
  **Forgetting a fact also blanks the summaries of the chats it (and its earlier values) came from**
  (`SessionSummaryRepository.blank`: text erased, cursor kept so it is not rebuilt from the same messages);
  otherwise episodic recall would keep restating it. Found by the recall eval. Not covered: a mention in a chat
  where nothing was extracted, and the raw messages (those are the user's conversations, deleted with the chat).
- **Recall eval (S2.4.1)** — `tests/integration/recall_eval/` (`pytest -s tests/integration/recall_eval` prints the
  scorecard). Scripted multi-session scenarios run through the **real** services and Postgres, with a deterministic
  stand-in for the extractor/summarizer model, then probe a fresh session's system prompt for what it must and must
  not contain (recall, corrections, forgetting, user edits, pinning under a budget, reset, pause, no cross-user
  leaks). It tests the pipeline, not model quality, so it is stable enough to gate CI. **Any change to memory should
  add or adjust a scenario here**; a bug found by it (the summary leak above) belongs here as a scenario first.
  **Real-model mode:** `cd backend && PYTHONPATH=. python ../scripts/recall_eval_real.py ollama/dolphin-llama3` runs the same
  conversations with a genuine model doing extraction and summaries (`run_scenario(real=...)`) and prints a scorecard. It
  measures the *model*, so it is never a CI gate; scenarios that edit/forget/pin by scripted key are skipped (a real model
  picks its own keys; needles match on the value only). First run on `ollama/dolphin-llama3`: 19/20 (95%); it missed a fact stated ten sessions earlier (`sister: Anna`). It writes to the test DB for real and deletes the `eval-*`/`bystander-*` users afterwards.

**Understanding eval (S9.1)** — `tests/integration/understanding_eval/` scores her actual *replies* (not the prompt): simulated
users over several sessions through the real conversation and memory services, checked for recall, mood, flow, preference,
limit, invention and style (words where possible, a yes/no judge model otherwise; a limit word only triggers the judge).
`cd backend && PYTHONPATH=. python ../scripts/understanding_eval_real.py <model> [--judge <model>] [--transcripts]`; never a
CI gate; it writes to the test DB, so don't run the suite at the same time. **Re-check the judge by hand** (llama3.1-8b: 12/16).
Never reuse its lines as examples in a prompt or character card. Baseline numbers are in `tasks.md` (S9.1).
**Chat model (S9.13, local only):** Mag-Mell 12B scored 29/34 by hand (dolphin-llama3 21/34, two 24B fine-tunes 25-26/34)
and is the 18+ default; memory stays on dolphin-llama3 (recall 25/25 vs 22/25). Its licence is not cleared for production.

### Usage metering (S4.2.1)

Every generation records a `UsageEvent` in `usage_events` (`services/usage/`, `repositories/usage_repository.py`):
chat replies (in `ChatService`, even if the client disconnects mid-reply), images and videos (**separate kinds**, video
is the expensive one), and the background fact-extraction and session-summary calls. Rules that must hold:
- **One place per generation, never raises, never holds text.** `UsageMeter.record` prices and writes in its own
  session/transaction (`usage_scope`), retries once, logs only the exception type, and cannot fail a reply. A test
  pins the table's columns. A new thing that calls a model or a media backend **must record a usage event**
  (`VISION.md` §5; `tasks.md` cross-cutting rule).
- **Prices are estimates in one table** (`services/usage/pricing.py`, all `[VALIDATE]`) and kept high. A paid model with
  no price is recorded `priced=False` so reports show the cost is a floor, never a silent zero. Free/local models
  are recorded at 0 (GPU/electricity not modelled). Token counts are **the vendor's own** when it reports them (Claude's final message, the closing `usage` chunk of
  OpenAI-compatible streams incl. Ollama/OpenRouter): a provider writes them into `ProviderConfig.report` (`TokenReport`,
  an out-parameter; give every request its own) and chat, extraction and summaries record those, falling back to the
  estimate (`utils/tokens.py`, 3 chars/token) only when the vendor said nothing (e.g. a stream cut off early). The closing
  chunk has no `choices`: never index `chunk.choices[0]` without checking.
- Resolvers put `catalog_id` on the config they return (`ProviderConfig` / `ImageGenerationConfig` /
  `VideoGenerationConfig`) so usage can be priced; `RequestContext` (user, session) is how attribution flows down.
- `cost_by_user(start, end)` is a **single query**; `PYTHONPATH=. python ../scripts/usage_report.py 2026-11-01 2026-12-01`
  prints per-user cost, the median and users above 3x median (the trigger for fair-use limits, open decision #1).
  `user_id` is `SET NULL` on user deletion so cost accounting never shrinks. `messages.token_count` is now filled.
- Integration tests meter into memory by default (`quiet_usage_meter` autouse fixture); a test that checks rows overrides it.
- Observed live: the background extraction call costs more input tokens than the chat reply itself, so check
  `memory_extraction` before blaming chat for a margin problem.

**Fair use (S4.2.2) and the user's own usage (S4.2.3).** `services/usage/fair_use.py` + `TierLimits` in `config.py`
(`tier_limits`, per tier: messages / images / videos per day and a daily cost budget; `None` = unlimited; an unknown
tier gets the `free` limits, never unlimited). Checked in `api/routes/chat.py` **before anything is saved or
streamed**, using one query over the same `usage_events` the cost report reads: 429 `usage_limit_reached` with
`Retry-After` (when the oldest counted usage ages out) and `X-Usage-Limit` (which allowance). The kind comes from
`ChatService.generation_kind`, which mirrors the engine's own branching, so a video request is checked against
videos, not messages. A user can overshoot the budget by the one reply in flight. **A crisis disclosure is never
limited** (safety outranks quotas, as it outranks the age gate; a test pins it). Anonymous visitors, whose cost
cannot be attributed, are bounded per IP (`anonymous_chat_max_requests` per window, in-memory like the auth limiter).
`GET /api/usage` and the sidebar `UsageMeter` show counts and a budget percentage, **never dollars**.
`FAIR_USE_ENABLED=false` turns it off for local development. The limit values are placeholders to **[VALIDATE]**
against unit economics (`VISION.md` §5); "free = no media" is an *entitlement* and belongs to S4.1.2, not here.
CORS must **expose** `Retry-After` / `X-Usage-Limit` (`main.py`), or the browser cannot read them: found live.

**Free use is bounded in total (S7.9).** `services/usage/free_tier.py`: guests, and free users once billing is configured, run on
`FREE_MODEL_ID` whatever the client asks for (chat, extraction, summaries, and the summary written when a chat closes), applied after
every gate judged what was *asked for*. Guests and free users together stop at `FREE_DAILY_BUDGET_USD` per rolling 24 h (429
`free_capacity_reached`, nothing saved); paying users neither count nor wait, and a crisis disclosure is never limited. An unknown
tier is free. Production refuses to start without both, and an uncensored free model is refused everywhere. Anything new that
calls a model in the background must pass the turn's model on. Chosen by test: `openrouter/llama-3.1-8b-instruct` scored 24/25 on the real recall eval.

### Billing and tiers (S4.1.2)

`services/billing/` is the payment seam: `BillingProvider` (`create_checkout`, `parse_webhook`, `cancel`), `BILLING_PROVIDER`
(`none` default / `dev_stub`), plans and the descriptor in `config.py`. **No real processor is integrated** (S4.1.1, a
high-risk merchant account, is an external blocker) and nothing here takes real money; `dev_stub` "pays" instantly and
is development only (a startup warning says so). A real processor is one new provider class + one registry entry.
- **A user's tier is derived from their live subscription and nothing else** (`BillingService._sync_tier` mirrors it onto
  `users.tier`, read on every request). Every state change ends there.
- **Webhooks are the source of truth for money and the dangerous surface.** `POST /api/billing/webhook` is public (no
  cookie/CSRF), so authenticity rests on the HMAC-SHA256 signature over `timestamp.body` with a 5-minute freshness
  window (`signing.py`); it is verified **before anything is read**, a bad one changes nothing and answers a bare 400,
  and with no `BILLING_WEBHOOK_SECRET` every webhook is refused. Events are applied once (`billing_events`), a
  redelivery is a no-op, and an authentic event for an unknown subscription returns 404 so the processor retries.
- Lifecycle: checkout -> `pending` (no access) or `active`; `renewed` extends; `payment_failed` -> `past_due` with
  `PAST_DUE_GRACE_DAYS` of paid access; `cancelled` sets `cancel_at_period_end` (access until the period ends);
  `expired` / `chargeback` end access at once. A lost renewal webhook cannot give free access forever
  (`expire_lapsed` runs on every billing read, and `sweep_expired` is for cron).
- **Entitlements** (`entitlements.py`, `DEFAULT_TIER_FEATURES`): free none; companion = media + persona authoring; intimate
  also video + the 18+ tier. **Gating is on only when a billing provider is configured** (with none, nobody can subscribe,
  so gating would just lock everyone out); `upgrade_required` (403) carries `X-Required-Tier`. Order of checks in the chat
  route: crisis (never gated) -> **tier** -> age verification -> fair use. Paying is not proof of age. Persona
  *creation* and `mode: intimate` are gated too. **Memory window:** `TierLimits.memory_window_days` (free 14, **[VALIDATE]**; paid = all) hides facts and earlier-chat summaries not touched within it from the prompt (`prepare_turn(memory_window_days=)`, from `FairUseService.memory_window_days`; pinned facts always stay). Nothing is deleted, so an upgrade brings it all back; like entitlements it applies only when a billing provider is configured.
- CORS must expose every header the UI reads (`Retry-After`, `X-Usage-Limit`, `X-Required-Tier`, `X-Required-Feature`).
- `subscriptions.user_id` is `SET NULL`: there is no account-deletion feature yet, and when there is it **must cancel the
  processor-side subscription**. All prices are placeholders to **[VALIDATE]**.

**Cancelling, receipts and the descriptor (S4.1.3)** are chargeback prevention, not courtesy (`VISION.md` §4.1: >~1%
ends billing). Rules that must hold:
- **Cancel is one request, non-destructive, no confirmation** (`POST /api/billing/cancel`): the plan runs to the end of the
  paid period, so there is nothing to confirm. It is reachable in 2 clicks from **any** screen (header "Plan & billing"
  -> "Cancel subscription"; verified in a browser from the safety page, which hides the sidebar). Don't add a step.
- **A cancellation is recorded locally first** (`cancel_at_period_end` + `provider_cancel_pending`), then the processor is
  told; if it can't be, the flag stays and `scripts/billing_sweep.py` retries. Never let a processor outage lose a cancel.
  A cancelled subscription that is charged again is logged as a refund-needed error.
- **Every charge = one `invoices` row + one emailed receipt**, once (`charge_ref` is unique; a redelivered webhook, or an
  `activated` for a subscription already paid at checkout, creates nothing). The receipt (`receipts.py`) names the exact
  `BILLING_DESCRIPTOR` (<= 22 chars, as on the card statement), amount, period, receipt number and how to cancel. A mail
  failure never fails the charge; `billing_sweep` re-sends. A chargeback marks the invoice `disputed`.
- **Email** goes through `services/email/mailer.py` (`EMAIL_BACKEND=console` default: prints to stderr, **delivers nothing**;
  `smtp` via `SMTP_*`). Invoices/subscriptions keep their rows when a user is deleted (`SET NULL`).
- Run `PYTHONPATH=. python ../scripts/billing_sweep.py` from cron every few minutes: expires lapsed subscriptions, tells the
  processor about pending cancellations, sends unsent receipts.

### Owning your data (S6.1.1 delete, S6.1.2 export)

`services/account_service.py`, `routes/account.py`, `AccountPanel.tsx`. Both actions **re-authenticate** (the password; a
Google-only account retypes its email), because a stolen session must not be enough to read or destroy everything.
- **Deleting** stops billing first (`BillingService.end_for_account_deletion`, which also cancels an unpaid pending checkout
  so a later payment cannot charge a person who no longer exists), then deletes the user row; **the foreign keys decide
  what goes**: `CASCADE` for personal data (`auth_sessions`, `personas`, `companions` -> chats/messages/memory/summaries,
  `age_verifications`), `SET NULL` for records that must outlive the person (`usage_events`, `crisis_events`,
  `subscriptions`, `invoices`). **`test_every_table_that_references_users_has_been_classified` fails when a new table
  references `users` until it is classified**, so deletion cannot silently leave personal data behind: do not bypass it.
- **Exporting** (`AccountExportService`) is every query scoped by the user id, decrypted, includes superseded memory values,
  and never includes a secret (password hash, tokens, keys) or another user's data (tests pin all three). `no-store`.
- `UserPublic.has_password` is a harmless boolean the account screen needs; the credential-leak guard tests pin the exact
  public field set, so any new field there must be added on purpose.

### Password reset, change, sign out everywhere (S6.2)

`services/password_service.py`, `routes/password.py`, `password_resets` (token **hash** only, single-use via one atomic
`UPDATE ... RETURNING`, expiring, newest replaces older). `forgot-password` answers identically for known/unknown
addresses and sends the email in the background (no timing leak); Google-only accounts are told so, never given a link;
max 3 emails/hour/account. A reset or change **ends every other session** and emails a notice; the web app removes
`?reset_token=` from the address bar at once (`takeResetToken`).

### Email verification (S6.6.1)

`services/email_verification_service.py`, `routes/email_verification.py`, `email_verifications` (token **hash**, single-use
atomic consume, expiring, newer replaces older, throttled per hour, sent in the background), `users.email_verified_at`.
Sign-up emails a link (`?verify_token=`, removed from the address bar on load); **Google sign-in counts as verified**
(Google did it, same transaction). `UserPublic.email_verified` is pinned in the public-field guards. **Subscribing
(`/api/billing/checkout`) needs a verified address** (`403 email_not_verified`); signing in, chatting and password reset do
not. Tests that subscribe use `confirm_email(app, email)` from `tests/integration/conftest.py`. A new table that references
`users` must be classified in `test_account_deletion.py` (this one is `CASCADES`).

### Production safety (S6.4.1)

`APP_ENV=production` makes `Settings` **refuse to start** with an unsafe setting (`_production_is_safe`), listing every
problem: keep that validator in step when adding a development shortcut. `api/hardening.py` adds security headers to
every response (HSTS in production, `no-store` under `/api/`) and a 1 MB request limit. `backend/Dockerfile`, and
`OPERATIONS.md` (launch checklist, keys, cron, reports, backups, what to watch).

### Terms and privacy (S6.5.1)

`src/legal/TERMS.md` + `PRIVACY.md` (**drafts: need legal review**; the privacy text is pinned by a test to what the
product does), `LEGAL_VERSION` in `routes/legal.py`, public `GET /api/legal`. Sign-up sends `accepted_terms_version`,
stored on `users` with a timestamp; production **requires** it (`terms_not_accepted`). Bumping `LEGAL_VERSION` makes
`GET /api/legal/status` report `up_to_date: false` and `POST /api/legal/accept` records the new one. A banner (`TermsUpdateBanner`) asks signed-in users to accept a new version.

### Safety layer

**Crisis screening (S3.2.1, SB 243).** `services/safety/crisis.py` is a deterministic, first-person pattern screen
with a severity scale adapted from the **C-SSRS** screener (`PASSIVE` / `ACTIVE` / `IMMINENT`), run by
`ChatService` on **every** message before any routing (all models, anonymous users, image/video paths). A flagged
message yields a `crisis` chunk (the resources, `crisis_message`); `ACTIVE`+ then stops (the companion does not
answer), `PASSIVE` continues with `CARE_INSTRUCTION` in `PersonaConfig.safety_note` (composed after the base prompt,
before the persona). Rules: an `CrisisAssessment` carries **no user text** (level, category, rule ids only); a
disclosure is saved with its resources but **never sent to fact extraction**; every rule needs a positive case
**and** the "must not flag" list guards false alarms (`tests/unit/test_crisis.py`: add to both when changing a
rule). The protocol users see is `services/safety/CRISIS_PROTOCOL.md`, served publicly at
`/api/safety/crisis-protocol` and linked from every screen; **a test pins that its documented examples and
resources match the code, so change them together.** Limits (stated in the protocol): English only, not a clinical
assessment, reads only this app. Not yet: an LLM second opinion for ambiguous language.
**Safety outranks the age gate:** `api/routes/chat.py` never refuses a crisis disclosure for age (an unverified
user, or an anonymous one, with an uncensored model selected still gets the resources; the 18+ model is declined
only afterwards). The reply scan (`UncensoredSafetyGuard.wrap_stream`) uses the same first-person screen on a
240-char window, so a careful reply that *mentions* suicide while pointing to 988 is not cut. Both were found by
running the real stack, not by the unit tests.
**Disclosures (S3.2.3):** `services/safety/disclosures.py` (short `AI_NOTICE` / `SUITABILITY_NOTICE`) +
`DISCLOSURES.md` (long form), public at `/api/safety/disclosures`; a test pins that the long form contains the short
ones. The UI shows the AI notice on every screen (header), the suitability notice at sign-up and an introduction in
every new chat, and an "About and safety" panel (disclosures + crisis protocol). The frontend has a built-in copy
(`FALLBACK_DISCLOSURES`) so the notice is never absent if the server is unreachable; keep it in step. The base
prompts carry `HONESTY_NOTE` (a sincere "are you an AI?" is always answered truthfully, even in character and
against a persona's own instructions; verified against the real model). `useBreakReminder` suggests a break after 3
hours of continuous chatting (30 idle minutes end a stretch). SB 243 requires that only for *known minors*; we do
not identify minors, so it is shown to everyone as a wellbeing feature. **The disclosure wording needs legal review
before launch** (`VISION.md` §4.4 is marked [VALIDATE]); change it in the two backend files only (plus the fallback).
**Crisis events (S3.2.2):** `crisis_events` (`models/crisis_event.py`, `services/safety/crisis_log.py`). Exactly one
row per intervention, written in **one place** (`ChatService._record_crisis`, before the resources are yielded) with
its own session/transaction (`crisis_scope`), so an anonymous chat is recorded too and a write failure is retried
once, logged (type only) and **never withholds the resources**. Rows hold time, level, category, rule ids,
user/session ids, **never text** (a test pins the columns); the foreign keys are `SET NULL` so deleting a user or
chat does not erase that an intervention happened (the annual report counts them). Report for the SB 243 filing
(due 1 Jul 2027): `PYTHONPATH=. python ../scripts/crisis_report.py 2026-07-01 2027-07-01`. Integration tests get an
in-memory log by default (`quiet_crisis_log` autouse fixture); a test that checks rows overrides it.

`services/safety/uncensored_guard.py::UncensoredSafetyGuard` is an independent check applied **only**
when the resolved provider is `uncensored=True` in the catalog (Claude is trusted to self-moderate via
its own tuning; uncensored open-weight models are not — SPEC.md §5). It's wired into `ChatService`, not
into individual providers, and runs both on the incoming request (`check_request`) and on the
accumulating output stream (`wrap_stream`), raising `SafetyInterventionError` on a crisis trigger-phrase
match. Currently keyword-based by design (placeholder for a classifier — see the module docstring); keep
new trigger logic in this module rather than scattering checks elsewhere.

`services/safety/image_content_guard.py` and `video_content_guard.py` are the media
counterparts, and differ in one important way: they run on **every** generation prompt
regardless of backend, because image/video generation has no LLM in the loop to self-moderate.
**Rules live once, in `media_policy.py` (S7.10)**: sexual + youth-coded and non-consent are always refused; sexual media needs
the 18+ tier **and** a `MediaOutputChecker` (`output_checker.py`) that looks at the finished file. **No real checker exists**
(S8.2: no local age estimator passed the under-18 test, numbers in `tasks.md`). The owner chose explicit pictures in development
anyway: `ALLOW_UNCHECKED_EXPLICIT_IMAGES=true` uses `UncheckedLocalImages` (local `data:` images only; an external backend is
refused *before* the prompt leaves, `ImageContentGuard.check_backend`), and **production refuses to start with it**. Still always
refused: youth-coded, non-consent, and sexual + unwilling cues (`_UNWILLING`: forced, asleep, crying...); an explicit prompt
still starts "adult over 25 ... mature adult body" and the local generator always avoids youth terms. Sexual video stays refused.
**Explicit pictures (S8.5):** the prompt is the request first, then her looks **without** the clothes in her appearance text
(`media_policy._without_outfit`; appearance texts are ours, so a new clothing word there needs adding to `_OUTFIT`). Whether a
picture is explicit is decided by **this request** (`MediaIntent.explicit_text`: last message + scene), never by earlier turns;
the refusal rules still read the wider `guard_text`. **The image model decides how explicit a picture can be**: base SD 1.5
draws lingerie for "naked". Name the local model with `LOCAL_IMAGE_CHECKPOINT` (+ `LOCAL_IMAGE_WIDTH/HEIGHT/STEPS`).
**As asked (S8.12):** the scene line softens explicit requests (an act without "naked", no man named, "riding him" as a horse), so
`media_policy.explicit_details(asked, scene)` restates the nudity, the act and the partner first, from **the user's last message**
plus the scene (only the message can ask for something to wear: a scene adds lingerie on its own). It sets `nude` (backend avoids
clothes, `NUDE_AVOID`, and the clothing parts of the scene are dropped: a word in the prompt beats the same word in the avoid
list) and `with_partner` (no "multiple people" avoided, no twice-check). A describer that refuses a sexual request
keeps the model's "picture" decision, with the request as the scene. Measure with `scripts/explicit_scene_eval.py <model>` (8/24 to
48/48 on 2026-12-16); new sexual words go in both lists of `test_media_policy.py`.
**Her face (S8.7):** `comfyui/sdxl-face` runs `image_providers/comfyui_image_provider.py` on ComfyUI (Draw Things' API cannot take
a face reference) with IP-Adapter Plus Face and a close crop of her portrait (`assets/faces/<avatar_key>.jpg`, made by
`scripts/make_face_crops.py`; a whole portrait copied its clothes and background). `PersonaConfig.face_key` carries the key;
`ChatService` sends it only when the picture is of her. A key is a plain name (`FACE_KEY`), never a path. The ComfyUI API itself
is `services/comfyui_client.py`, shared with video. **Guidance (cfg) must stay above 1**: at exactly 1 (the DMD2 default) the
sampler skips the negative prompt, so the youth terms were sent and ignored (found 2026-12-16); settings refuse it and a test pins
the shipped workflows. Model files and licences: `backend/workflows/README.md` (not cleared for commercial use, S8.10).
**Her twice (S8.11):** `services/picture_check.py` counts faces (OpenCV YuNet, `assets/models/`) in a finished picture of her
alone (`is_solo`: no partner, mirror or other person asked for); more than one face of comparable size means one retry, metered
`image_retry` (priced, not counted against the daily picture allowance), and a second failure shows nothing and says so. It is
quality, not safety: a detector that cannot tell shows the picture. Measured 2026-12-16: 4 of 16 pictures had a second person.
**Never her twice (S8.20):** every picture of her is checked; with other people or a partner in it, only two faces that OpenCV
SFace (`assets/models/`) calls the same person fail (`SAME_PERSON_THRESHOLD` 0.42, measured: different starters reach 0.36).
Every prompt with a person in it goes through `adult_prompt`, and the local generator's `ALWAYS_AVOID` cannot be configured
away. The default image backend is local and **never falls back to an outside one**; mark any backend that sends text
elsewhere `external=True`. The UI keeps the model choice (`useModelSelection`) and does not auto-load saved outside media
(`ChatMedia`), whose URL can contain the request text. Add to both lists in `tests/unit/test_media_policy.py` when changing a word.
They are gated on the resolved *text* provider's `is_uncensored`, so picking an uncensored
image backend never widens what the conversation's mode allows.

### Accounts and sessions

Auth lives in `services/auth_service.py` (register, login, Google sign-in) and
`services/session_service.py` (session lifecycle); routes are `api/routes/auth.py`.

- **Sessions are server-side and opaque, not JWTs.** Tokens are random strings stored only as
  SHA-256 hashes in `auth_sessions`, checked against the database on every request. That is what
  makes logout and theft-response immediate. Don't swap in JWTs without a replacement for it.
- **Refresh tokens rotate and are single-use.** Presenting an already-rotated one revokes the
  whole session (`TokenReuseError`). Clients must single-flight refresh calls.
- **CSRF is double-submit** (`api/cookies.py::require_csrf`) on every cookie-authenticated
  state-changing route. Protect a new one with `dependencies=[Depends(require_csrf)]`.
- **Require a login with `Depends(get_current_user)`** (`api/deps.py`). Nothing but `/me` uses it
  yet; chat is still open until the persistence stories.
- **Linking a Google identity clears that account's password** — deliberate pre-hijacking
  defense while there is no email verification (`UserRepository.link_google_account`).
- **Chat sessions are not auth sessions.** `chat_sessions` (S1.3.2, `/api/sessions`) are named
  conversation threads; `auth_sessions` is login state. Every chat-session query joins through
  `companions` on `user_id`, and a missing and a not-yours id are the same 404.
- Login takes equal time for unknown emails (`PasswordHasher.burn`), so never short-circuit it.

### Web app shell (S7.4, S7.5)

`App.tsx` is routes plus `Shell` (AI notice, safety, legal and **billing on every screen**: cancel must stay two clicks away; tests
pin it). Pages are in `src/pages/`, session state in `src/state/auth.ts`; `Private` waits for the session check before redirecting.
`startChatWith(slug)` is the one way into a chat with a character (resume the latest, else create). `/join?with=` and `/sign-in?with=`
take **a slug only**, never an address. A greeting is display only: never stored, never sent. `ChatPage` closes a chat when leaving it.
Colours live in `styles/tokens.css` only. Fonts are self-hosted. The product name is `config.ts::BRAND` (placeholder).
The web server must answer unknown paths with `index.html`. New users get no automatic companion (`?existing_only=true`).

### Streaming

Chat replies stream via SSE. `ChatService.stream_response` yields SSE-framed `StreamChunk`s
(`utils/sse.py::format_sse`): zero-or-more `TOKEN` chunks, then exactly one `DONE`, or one `ERROR` if
generation/safety-check fails mid-stream. A media turn instead yields exactly one `IMAGE` or
`VIDEO` chunk (a URL or `data:` URI) followed by `DONE` — the frontend renders these as `<img>`
/ `<video>` and strips them from the history it resends. The frontend (`api/chatClient.ts`) deliberately uses `fetch` +
manual `ReadableStream` parsing instead of `EventSource`, since the request needs a POST body
(conversation history) that `EventSource` can't express.

### Config / fail-fast

`config.py::Settings` (Pydantic v2 `BaseSettings`, loaded from `backend/.env`) requires
`ANTHROPIC_API_KEY` with no default — construction raises `ValidationError` if unset.
`main.py::create_app()` calls `get_settings()` at import time specifically so this surfaces as an
immediate, readable startup error rather than an obscure failure on the first chat request. Preserve
this pattern for any new required setting.

## Project-standard conventions already in force here

Pydantic v2 everywhere for data contracts (no raw dicts across module boundaries), full type annotations,
Google-style docstrings — consistent with global standards; this codebase is a good reference example of
them (see `config.py`, `services/provider_router.py`).
