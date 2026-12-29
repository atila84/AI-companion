# Backlog — AI Companion

> **Status**: active, last revised 2026-11-16.
> **Derived from**: [`product.md`](product.md) (what and why) and [`../VISION.md`](../VISION.md)
> (business constraints). Technical spec: [`../SPEC.md`](../SPEC.md).
>
> **How to use this file**: work top-down. Epics map to the phases in `../VISION.md` §9.
> Near-term stories carry acceptance criteria; later epics stay coarse on purpose — writing
> detailed stories for work six months out is waste. Update the status marker when a story
> lands, and add the story id to the commit message.

**Status key**: `TODO` · `WIP` · `DONE` · `BLOCKED` · `DEFERRED`

This legend is authoritative — `scripts/tasks.py` parses it, so adding a status here is
enough. Change a story's status with `python3 scripts/tasks.py set <id> <STATUS>` rather than
editing by hand; `tasks.py check` and the test suite validate the result.

---

## Epic 0 — Already shipped

Context for anyone reading the backlog cold. Verified against the tree.

| id | Item | Status |
|---|---|---|
| E0.1 | Streaming chat over SSE, provider abstraction (Claude, OpenRouter, OpenAI, Ollama) | `DONE` |
| E0.2 | Image generation — 3 providers, intent detection, content guard | `DONE` |
| E0.3 | Video generation — ComfyUI + OpenAI providers, intent detection, content guard | `DONE` |
| E0.4 | Per-modality model pickers wired end-to-end | `DONE` |
| E0.5 | Crisis keyword guard on uncensored providers (**placeholder — see S3.2**) | `DONE` |
| E0.6 | Image follow-ups ("another one") repeat the last image request; the model is told the app makes images | `DONE` |

**Not built**: database, auth, persistence, memory, personas beyond one hardcoded config,
billing, age verification.

---

## Epic 1 — Foundation: a user can come back

*Goal: a returning user finds their conversations where they left them.*
*Blocks everything else. Nothing below is reachable without it.*

### F1.1 — Persistence layer

| id | Story | Status |
|---|---|---|
| S1.1.1 | As a developer, I have Postgres running locally and in deploy, so data can persist | `DONE` |
| S1.1.2 | As a developer, I have a migration tool wired up, so schema changes are versioned | `DONE` |
| S1.1.3 | As a developer, I have a `repositories/` layer, so services never touch SQL directly | `DONE` |

**S1.1.1 tasks**
- Add Postgres to Docker Compose; add `DATABASE_URL` to `Settings` with fail-fast validation
  (follow the existing pattern in `config.py` — see `../CLAUDE.md` "Config / fail-fast")
- Connection pooling; health check endpoint reports DB reachability
- **AC**: backend refuses to start with a clear error when `DATABASE_URL` is unset or wrong

**S1.1.3 tasks**
- `repositories/base.py` with a typed async repository protocol
- Pydantic models for every row type — no raw dicts across boundaries (project standard)
- **AC**: no `services/` module imports a DB driver directly

### F1.2 — Accounts

| id | Story | Status |
|---|---|---|
| S1.2.1 | As a visitor, I can register with email + password, so I have an account | `DONE` |
| S1.2.2 | As a user, I can sign in with Google, so I skip password creation | `DONE` |
| S1.2.3 | As a user, my session persists across browser restarts | `DONE` |

**S1.2.1 tasks**
- `users` table per `product.md` §6; Argon2id password hashing
- `POST /api/auth/{register,login,logout,refresh}`
- Rate limit auth endpoints (credential stuffing is the obvious attack)
- **AC**: passwords never logged; password hash never leaves the repository layer
- **AC**: registration rejects a duplicate email with `409` (decided 2026-11-28: a clear error over
  hiding account existence; mitigated by the auth rate limit — revisit when email verification lands)

**S1.2.3 tasks**
- Refresh-token rotation, httpOnly cookies, CSRF protection
- **AC**: tokens survive restart; logout genuinely invalidates server-side

### F1.3 — Companions, personas, sessions

| id | Story | Status |
|---|---|---|
| S1.3.1 | As a user, my companion exists as a record, not a hardcoded config | `DONE` |
| S1.3.2 | As a user, I have multiple named chat sessions with one companion | `DONE` |
| S1.3.3 | As a user, my messages are saved and reload when I return | `DONE` |

**S1.3.1 tasks**
- `companions`, `personas` tables; migrate the hardcoded `PersonaConfig` to a seeded starter
- **AC**: `compose_system_prompt`'s un-overridable prefix behaviour is preserved
  (`../SPEC.md` §3 — this property must survive persona authoring)

**S1.3.3 tasks**
- `messages` table with encryption at rest (`../SPEC.md` §7)
- `ChatService` reads history from the DB instead of the request body
- Frontend stops resending full history; loads from `GET /api/sessions/{id}/messages`
- **AC**: refresh mid-conversation loses nothing
- **AC**: media turns reload correctly (`imageUrl`/`videoUrl` rehydrate)

---

## Epic 2 — The promise: it remembers you

*Goal: the companion demonstrably knows things about you across sessions.*
*This is the product (`product.md` §1). Do not trade it down.*

### F2.1 — Semantic memory (structured facts)

| id | Story | Status |
|---|---|---|
| S2.1.1 | As a user, facts I mention are extracted and stored | `DONE` |
| S2.1.2 | As a user, corrections update the stored fact rather than duplicating it | `DONE` |
| S2.1.3 | As a user, remembered facts shape later replies | `DONE` |

**S2.1.1 tasks**
- `memory_facts` table per `product.md` §6
- Background extraction job — **must not block the reply stream** (`product.md` §2.4)
- Strict Pydantic extraction schema; cheap model (open decision #4)
- **AC**: extraction failure degrades silently; the chat reply is never delayed or lost

**S2.1.2 tasks**
- Reconciliation: ADD / UPDATE / DELETE / NOOP against existing facts (Mem0 pattern)
- Newest-wins with prior value retained via `superseded_by`
- **AC**: "my favourite colour is blue" then "actually it's green" yields *one* fact, green,
  with blue in history

**S2.1.3 tasks**
- Assembly into the system prompt under a hard token budget (`product.md` §5)
- **AC**: assembly adds < 150ms p95
- **AC**: budget is never exceeded regardless of fact count

### F2.2 — Episodic memory (session summaries)

| id | Story | Status |
|---|---|---|
| S2.2.1 | As a user, each session is summarized so long histories stay affordable | `DONE` |
| S2.2.2 | As a user, earlier sessions inform the current one | `DONE` |

- `session_summaries` table; generate at session close and every N turns
- **AC**: a 200-turn session costs no more per turn than a 20-turn one

### F2.3 — Memory management UI

| id | Story | Status |
|---|---|---|
| S2.3.1 | As a user, I can see everything the companion remembers | `DONE` |
| S2.3.2 | As a user, I can edit or delete any fact | `DONE` |
| S2.3.3 | As a user, I can pin a fact so it is always considered | `DONE` |
| S2.3.4 | As a user, I can wipe all memory for a companion | `DONE` |
| S2.3.5 | As a user, I can pause memory so nothing new is learned or used | `DONE` |

- `GET/PATCH/DELETE /api/memory/facts`, `POST /api/memory/reset`, `GET/PUT /api/memory/settings`
- Facts grouped by category; each shows its source session
- **AC**: a user-edited fact is never overwritten by extraction (`user_edited` wins)
- **S2.3.5 AC**: while paused nothing is extracted, summarised or injected; stored memory is kept and stays editable; an extraction already in flight when memory is paused writes nothing
- **AC**: reset is genuinely destructive — rows deleted, not flagged (`product.md` §8)

### F2.4 — Memory quality harness

| id | Story | Status |
|---|---|---|
| S2.4.1 | As a developer, I have an automated recall eval, so memory can't silently rot | `DONE` |

- Scripted multi-session fixtures with known facts, asserting recall after N sessions
  (LoCoMo-style — `product.md` §5)
- Runs in CI with the existing suite
- **AC**: deliberately breaking retrieval fails the suite

### F2.5 — Persona authoring

| id | Story | Status |
|---|---|---|
| S2.5.1 | As a user, I can pick a starter persona | `DONE` |
| S2.5.2 | As a user, I can write a fully custom persona and save it | `DONE` |

- No screening at creation time (`../SPEC.md` §3); safety is enforced at generation time
- **AC**: a persona instructing the model to ignore system rules still cannot override the
  un-overridable prefix — **add an explicit test for this**

---

## Epic 3 — Legal to operate

*Goal: we can serve the intimate tier without regulatory exposure.*
*`../VISION.md` §4.3–4.4. Start vendor conversations during Epic 1 — lead times are long.*

### F3.1 — Age verification

| id | Story | Status |
|---|---|---|
| S3.1.1 | As a business, I verify age before granting intimate-tier access | `DONE` |
| S3.1.2 | As a user, I verify once and it is remembered | `DONE` |

- Gate at **tier entry, not signup** (`../VISION.md` §4.3 — at ~5% conversion, verifying all
  signups means ~20 checks per paying user)
- One isolated interface; vendor swappable (open decision #2)
- `age_verifications` table — **never store raw ID documents**
- **AC**: intimate tier is unreachable without a verified record, by API as well as UI

### F3.2 — SB 243 compliance

| id | Story | Status |
|---|---|---|
| S3.2.1 | As a business, I have a documented, published crisis protocol | `DONE` |
| S3.2.2 | As a business, crisis referrals are logged for annual reporting | `DONE` |
| S3.2.3 | As a user, I see clear AI and suitability disclosures | `DONE` |

**S3.2.1** — upgrade `services/safety/uncensored_guard.py` beyond the keyword placeholder it
declares itself to be. SB 243 expects evidence-based measurement of suicidal ideation, and
carries a **private right of action**. Publish the protocol on the marketing site.

**S3.2.2** — `crisis_events` table. Reporting to California's Office of Suicide Prevention
begins **1 Jul 2027**; the data must already exist by then.
- **AC**: every crisis intervention writes exactly one row

---

## Epic 4 — Able to take money

*Goal: a user can subscribe, and we keep the merchant account.*
*`../VISION.md` §4.1. Apply for the account during Epic 1 — 30–50% are rejected first pass.*

### F4.1 — Billing

| id | Story | Status |
|---|---|---|
| S4.1.1 | As a business, I have an approved high-risk merchant account | `BLOCKED` — external lead time |
| S4.1.2 | As a user, I can subscribe to a paid tier | `DONE` |
| S4.1.3 | As a user, I can cancel in one obvious place without contacting anyone | `DONE` |

**S4.1.3 is a chargeback-prevention feature, not a courtesy.** Chargebacks above ~1% end
billing entirely (`../VISION.md` §4.1).
- **AC**: cancellation reachable in ≤2 clicks from any page
- **AC**: clear billing descriptor and emailed receipt on every charge

### F4.2 — Usage metering

| id | Story | Status |
|---|---|---|
| S4.2.1 | As a business, I can see per-user cost | `DONE` |
| S4.2.2 | As a business, fair-use limits prevent negative-margin users | `DONE` |
| S4.2.3 | As a user, I can see my own usage against my quota | `DONE` |

`usage_events` from day one — **do not wait for Epic 4** to start recording cost. Margin
inverts at ~6× median usage (`../VISION.md` §5); the trigger to ship limits is any user
above 3× median (open decision #1).
- **AC**: cost per user for a period is a single query
- **AC**: media generation is metered separately — video is the expensive one

---

## Epic 5 — Findable

*Goal: users arrive without paid acquisition. Was `DEFERRED` until Epics 1–4 land; S5.2 started 2026-12-14 while
S4.1.1 waits on an external approval, because it needs no money and builds on S7.7.*

| id | Story | Status |
|---|---|---|
| S5.1 | As a visitor arriving from a search, I see real pages about the characters and how we keep people safe | `DONE` |
| S5.2 | As a user, I can share a character I wrote, and whoever opens the link can make it theirs | `DONE` |
| S5.3 | Community presence | `DEFERRED` |
| S5.4 | As an operator, anyone can report a shared character, and I can see what share links bring in | `DONE` |
| S5.5 | As a visitor, I can talk to a shared character before signing up | `DONE` |
| S5.6 | As someone sharing a link, it shows the character's face and name where I paste it | `DONE` |

**S5.1: the public pages are real HTML, not an empty app shell.** Search engines and link previews read the HTML
the server sends, and an SPA sends `<div id="root"></div>`. `scripts/build_site.py` runs after `npm run build` and writes
static pages into `frontend/dist`: home (`/`), one per starter (`/meet/<slug>`), `/safety` (disclosures + crisis protocol,
so the SB 243 protocol is published as a crawlable page) and `/legal`, plus `sitemap.xml` and `robots.txt`. Each page has
its own title, description, canonical URL and preview tags; the app takes over when it loads. Content comes from the same
sources the API serves (starters from the database, the Markdown files), so the site cannot drift from the product.
- Everything else falls back to `app.html`, a copy of the shell marked `noindex`: chats, accounts and shared links are
  never indexed, whatever a crawler finds.
- **AC**: every public page answers with its own content and tags before any JavaScript runs
- **AC**: the crisis protocol page contains the resources the companion gives, from the same file
- **AC**: no private route is in the sitemap, and every page not prerendered is `noindex`

**S5.2: a share is a link to one of your own characters, never a public listing.**
- The owner turns sharing on for one custom persona and gets an unguessable link (`/shared/<token>`); turning it off
  kills the link, and sharing again makes a new one. Starters and other people's characters cannot be shared.
- The preview page is public and has no age gate, so only `companionship` / `roleplay` characters whose text is not
  sexual or non-consensual may be shared. Checked when sharing **and on every read and copy**, so a later edit cannot
  slip past it. The author is never shown.
- Making it yours **copies** it (your own persona, editable; the author's later edits do not follow). A copy counts as
  writing a character: the first is free, `MAX_CUSTOM_PERSONAS` applies. A copy never enters `intimate`.
- **AC**: a visitor opens the link, signs up, and lands in a chat with their copy
- **AC**: an unshared, deleted, intimate or sexual character's link is a 404, identical to a token that never existed

**S5.4: gaps found after S5.2.** A public page of user-written text needs a way to flag it, and a growth feature
needs a number.
- Anyone who can see a shared character can report it, with a reason only (no free text). A report of a **minor**
  suspends sharing at once; `SHARE_REPORT_THRESHOLD` (3) reports of any kind since the last review do too. A suspended
  character's link dies and it cannot be shared again until an operator clears it (`scripts/share_report.py --restore`).
  One report per signed-in person per character; visitors are bounded per IP.
- `share_events` (view, copy, report; never text, `SET NULL` on user and persona deletion) feeds one query:
  `scripts/share_report.py <start> <end>` prints views, copies, copies by accounts under a day old (sign-ups the link
  brought), reports by reason, and suspended characters waiting for review.
- **AC**: a report of a minor kills the link at once, and re-sharing is refused until restored
- **AC**: the report counts survive deleting the reporter, the copier and the character

**S5.5 / S5.6: closing the loop for shared links** (gaps found after S5.4).
- S5.5: a guest chat takes `share_token` like `persona_slug` (a token, never text; not both), judged like the public
  page on every turn and always played in `companionship`; the invitation to sign up keeps the link.
- S5.6: with `SITE_DIST_DIR` set and `/shared/` routed to the backend, `/shared/<token>` is `app.html` with that
  character's preview tags, still `noindex`, `no-cache` so unsharing applies at once; a dead link is the plain shell
  with a 404. Previews count no view.
- **AC**: an unfit or unshared character can be neither talked to nor previewed

---

## Epic 6 — Launch readiness

*Goal: nothing a real user, a regulator or an attacker would immediately notice is missing. Found in the gap
review after Epics 1-4; none of it was in the original plan, all of it is table stakes for taking sign-ups and money.*

### F6.1 — Own your data

| id | Story | Status |
|---|---|---|
| S6.1.1 | As a user, I can delete my account and everything in it | `DONE` |
| S6.1.2 | As a user, I can download all my data | `DONE` |

- Deleting must cancel the processor-side subscription (`subscriptions.user_id` is `SET NULL` for this reason)
- **AC**: after deletion no message, memory fact, summary, persona or credential of the user remains; financial and
  crisis records keep their rows with the person unlinked (`invoices`, `crisis_events`, `usage_events`)
- **AC**: the export is complete and contains nothing belonging to another user

### F6.2 — Account recovery and trust

| id | Story | Status |
|---|---|---|
| S6.2.1 | As a user, I can reset a forgotten password by email | `DONE` |
| S6.2.2 | As a user, I can change my password, and sign out everywhere | `DONE` |

- **AC**: a reset link is single-use, expires, is stored only as a hash, and revealing whether an email has an
  account is impossible (same response either way)
- **AC**: resetting or changing a password ends every other session

### F6.3 — Never lose a reply

| id | Story | Status |
|---|---|---|
| S6.3.1 | As a user, a reply that was cut off by a dropped connection is still saved | `DONE` |

- Known gap since S1.3.3: the user's message is saved before generating, but a reply interrupted by a client
  disconnect is not (and its cost is now recorded by `usage_events`, so it is paid for and invisible)

### F6.4 — Safe to deploy

| id | Story | Status |
|---|---|---|
| S6.4.1 | As an operator, the app ships with production-safe defaults and a documented deployment | `DONE` |

- Security headers, `Secure` cookies behind HTTPS, request size limits, a Dockerfile, an operations guide
  (backups, key rotation, the cron sweeps, restoring)
- **AC**: starting with a production-looking config and an unsafe setting fails fast with a clear message

### F6.5 — Terms and privacy

| id | Story | Status |
|---|---|---|
| S6.5.1 | As a visitor, I can read the Terms and Privacy Policy, and creating an account records that I accepted them | `DONE` |
| S6.6.1 | As a user, I confirm my email address by link, and subscribing needs a confirmed address | `DONE` |

- The text is a **draft that needs legal review before launch** (`VISION.md` §4); the mechanism is what this builds
- **AC**: acceptance stores the document version and time; a changed version asks for acceptance again

---

## Epic 7 — A journey worth coming back to

*Goal: a visitor meets a character before a form, and sees memory working. Build order: S7.1 (owner approves), S7.2,
S7.10, S7.3, S7.4, S7.9, S7.5, S7.6, S7.7, S7.8.*

| id | Story | Status |
|---|---|---|
| S7.1 | As the owner, I can click through the whole user journey before any product code changes | `DONE` |
| S7.2 | As a user, I can have several companions, each with its own chats, mode and memory | `DONE` |
| S7.3 | As a visitor, I meet characters with faces, a story and an opening line | `DONE` |
| S7.4 | As a user, the app has one coherent design and real, linkable pages that work on a phone | `DONE` |
| S7.5 | As a visitor, I browse, meet and try a character, and it is still mine after I sign up | `DONE` |
| S7.6 | As a user, I see what my companion just remembered and can edit or forget it there | `DONE` |
| S7.7 | As a user, I create my own character in short guided steps | `DONE` |
| S7.8 | As a user, I return to my companions, and upgrades and age checks appear only where they matter | `DONE` |
| S7.9 | As an operator, free chat is generous but runs on a capped model and a capped daily budget | `DONE` |
| S7.10 | As an operator, generated media is never explicit without a result check, shows adults only, and stays on our machine unless the user chooses otherwise | `DONE` |

- **S7.1 AC**: one interactive page covers all nine journey steps at phone and desktop width; no product code before approval
- **S7.2 AC**: persona, mode and memory resolve from the chat's own companion, owner-scoped, before the tier, age and
  fair-use checks. Two companions in different modes never cross, shown to fail without it. Crisis still answers first
- **S7.3 AC**: starters are fictional, clearly adult people; guest chat takes a starter slug only, always in `companionship`
- **S7.6 AC**: showing a memory never delays a reply; nothing is shown while memory is paused
- **S7.9 AC**: free and guest chat, extraction and summaries use `free_model_id` whatever the client asks for; guests and
  free users together stay under `free_daily_budget_usd`; a crisis disclosure is never limited

---

## Epic 8 — Pictures that work

*Goal: asking for a picture gets a picture, an adult who asks for an explicit one can get it safely, and the free
models are the defaults. Found live 2026-12-14: "i want a sexy pic from you" got made-up `[Generated image: …]` text.
Decisions (owner, 2026-12-14): fully explicit images for verified adults behind a local nudity and apparent-age check of
every finished image; defaults split by verification.*

| id | Story | Status |
|---|---|---|
| S8.1 | As a user, asking for a picture in my own words gets a picture, never text pretending to be one | `DONE` |
| S8.2 | As a verified adult, I can get explicit pictures, and every picture is checked before anyone sees it | `BLOCKED` |
| S8.3 | As a user, I get free models by default and can see and change which model I am using | `DONE` |
| S8.4 | As a user, my companion understands when I want a picture or video, and of what, the way a person would | `DONE` |
| S8.5 | As a verified adult, an explicit picture shows what I asked for, not her in clothes | `DONE` |
| S8.6 | As a user, a picture arrives in well under a minute, not two | `DONE` |
| S8.7 | As a user, pictures of my companion show her face, the same from picture to picture (development: local ComfyUI) | `DONE` |
| S8.8 | Production: her face matches closely enough, measured, with tools we may use commercially | `TODO` |
| S8.9 | Production: pictures are made on hosted GPUs, fast and metered, not on a developer's Mac | `TODO` |
| S8.10 | Production: every model and add-on used for pictures is licensed for commercial use | `TODO` |
| S8.11 | As a user, a picture of her never shows her twice: it is caught and made again, not sent | `DONE` |
| S8.12 | As a verified adult, an explicit or hardcore picture shows what I asked for, measured on a labelled set | `DONE` |
| S8.13 | Production: a picture with bad anatomy or the wrong scene is caught and redone, not sent | `TODO` |
| S8.14 | As a user, a picture of her with a partner never shows her twice | `DONE` |
| S8.15 | As a user, I meet four characters done well instead of many done thinly | `DONE` |
| S8.16 | As a user, every picture of my character shows her own face, trained for her, not copied from a photo | `DONE` |
| S8.17 | As a user, my character looks and dresses like a companion, not a profile photo | `DONE` |
| S8.18 | As a verified adult, a hardcore picture shows the position I asked for | `DEFERRED` |
| S8.19 | As a user, a new picture request shows the place and state I asked for, not the last picture's | `DONE` |
| S8.20 | As a user, I never see her twice in a picture, wherever she is and whoever is with her | `DONE` |
| S8.21 | As a user, her friends in a group picture are other women, not copies of her | `DEFERRED` |
| S8.22 | As the team, we know what the 4-step speed shortcut costs in picture quality, measured | `DONE` |
| S8.23 | As the team, we know whether a stronger open image model makes better pictures on the Mac, measured | `TODO` |

- **S8.1 AC**: "i want a sexy pic from you", "can I have a selfie", "could you take a photo of yourself" are image requests;
  "I get the picture" and "take a look at this picture" are not; no reply ever contains a bracketed fake image
- **S8.2 AC**: youth-coded and non-consent requests are refused for everyone, as before; an image is shown only if the
  checker passed it (no face, an apparent age under 25, an error or a timeout all mean no); unrequested nudity is never
  shown; the age estimator rejected every under-18 face of its evaluation set before being enabled; sexual video stays refused
- **S8.2 blocked (2026-12-14)**: no local age estimator is safe enough. Candidates checked: research-only or
  non-commercial weights (yu4u, InsightFace, DeepFace), no stated licence (FairFace's, nateraw), unclear training data
  (MiVOLO); the OpenVINO model excludes children by design. The best on paper (dima806/facial_age_image_detection,
  Apache-2.0 declared) was measured on the FairFace validation set (10,954 faces, CC BY 4.0): flagging "possibly 25 or
  younger" at p>0.5 missed 145 of 2,736 under-20 faces; the only threshold that missed none (p>0.05) also rejected
  ~100% of adults aged 20-49. Real photos only; generated images would be harder. Unblocks with a commercial checker
  (images then leave the machine: privacy policy and vendor terms) or a model trained and licensed for this.
  Until then sexual media is refused for everyone, with a reply in the chat.
- **S8.3 AC**: verified adults default to free local uncensored models, everyone else to a free censored one; the model in
  use is visible in the chat, and 18+ models are shown locked to people who are not verified
- **S8.4 AC** (owner, 2026-12-14: "it should not work based on a taxonomy of keywords"): the chat model decides whether
  the last message asks for a picture or video and writes what it shows from the conversation; "send a porno pic" is a
  picture of her; "full nude picture, showing your ass" and "make it hotter" after a picture are understood; talk about
  pictures is not a request; measured on a labelled set, never assumed; the safety rules stay deterministic and read the
  user's words and the written scene; word patterns remain only as the fallback when the model cannot answer
- **S8.5 AC** (owner, 2026-12-15: "send a blowjob pic" and "send a porno pic, naked" came back in lace and lingerie): an
  explicit picture's prompt has the act first, written plainly, and her looks without the clothes from her appearance text
  (a normal picture keeps them); the local image model can be named in settings (with size and steps) so the app does not
  depend on what Draw Things last had loaded; youth negatives and the adult prefix unchanged
- **S8.6 AC** (owner, 2026-12-16, after SDXL took ~2 min a picture): the local server can be sent a speed add-on (LoRA
  with weight), sampler and guidance with every picture; measured live with DMD2 at 4 steps: 17-26 s, pictures checked by eye
- **S8.7 AC** (owner, 2026-12-16): a picture of the companion uses a close face crop of her portrait as a reference
  (IP-Adapter Plus Face, Apache-2.0, no InsightFace); a character without a portrait still gets pictures; youth negatives
  and the adult prefix are sent exactly as with Draw Things; measured live: same woman across cafe, nude and beach
- **S8.8 AC** (production; dev test 2026-12-16 found the face "close, not identical", skin lighter than the portrait): a
  face-similarity score on N pictures per character with a threshold agreed in advance; tools allowed commercially only
  (InsightFace models, used by FaceID/InstantID/PuLID, are non-commercial); likely route: a trained add-on per face
- **S8.9 AC** (production): a GPU-hosted image backend (e.g. ComfyUI on a rented GPU) behind the same provider seam, never
  sending prompts to a third party that is not under contract; under 10 s a picture; cost per picture recorded and priced
  in `pricing.py`; the S8.2 output checker runs there before anything is shown
- **S8.9 notes** (owner, 2026-12-19: "put a story for the future to plan GPU server"): ComfyUI on a rented GPU behind
  the existing `ComfyUIImageProvider` (only the URL changes); prompts then leave the machine, so the backend is marked
  `external` and explicit pictures stay refused there until a real output checker exists (`ALLOW_UNCHECKED_EXPLICIT_IMAGES`
  is local only); the vendor's adult-content policy, region and data retention checked; unlocks a bigger model, more steps
  and face training in minutes instead of hours
- **S8.10 AC** (production): written licence check for the checkpoint (Lustify, Civitai terms), the speed add-on (DMD2),
  IP-Adapter and the image encoder; anything not cleared for commercial use is replaced before launch
- **S8.11 AC** (production; measured 2026-12-16 with the face reference: a second copy of her in ~1 of 4 pictures, square or
  tall, and "two women" in the avoid list did not prevent it; earlier an unrequested second person):
  a finished picture of her alone (no other person, partner act or mirror asked for) with more than one face is made again
  once; if that fails too nothing is shown and she says so; a retry is metered as `image_retry` (priced, not counted
  against the user's picture allowance); a detector that cannot tell shows the picture (quality, not safety); detector
  licensed for commercial use (OpenCV YuNet, MIT); measured live. **Measured 2026-12-16:** 4 of 16 pictures had a second
  person (her twice, or an unrequested man), all caught; one false alarm (a face in a wall picture) fixed by ignoring faces
  under half her width; in the app, 19 pictures of her: 3 redone, 1 withheld after two failures ("nude on the bed"), partner
  acts passed unchecked. A withheld picture costs the user ~3 minutes of waiting
- **S8.12 AC** (the reader turned "make it porno" into red lingerie; S8.11's live run: "riding him" clothed, "naked, legs
  spread" in lingerie; owner 2026-12-16: include hardcore requests): `scripts/explicit_scene_eval.py`, 24 labelled explicit
  requests (10+ hardcore: positions, anal, deepthroat, facial, threesome), scored on the scene and on the prompt sent;
  the prompt states the nudity, the act and the partner the request asked for, first; nudity steers the backend away from
  clothes, lingerie asked for is kept; a picture with a partner by request is not avoided or redone for two faces; youth,
  non-consent and the adult prefix unchanged; checked live by eye. **Measured 2026-12-16 (dolphin-llama3):** prompt as
  asked 8/24 before, 48/48 after (2 rounds); the scene alone still drops "naked" in most acts, which the prompt restates;
  `media_intent_eval` unchanged at 26/28, no request missed. **Live, by eye (ComfyUI, her face), 2026-12-16:** 8 of 10
  explicit as asked (before: lingerie for "naked, legs spread", clothed for "riding him"); hardcore 5 of 7 show the act
  (doggy, anal, deepthroat, threesome, "hardcore porn of us", which was not even read as a picture before); "make it
  porno" after lingerie now nude. Left: a facial is barely drawn (the image model, prompt says it first); she appears
  twice in 3 partner pictures (S8.14); a selfie stays clothed, a teen request is refused
- **S8.13 AC** (production; split from S8.11): bad anatomy (hands, limbs) and a scene that is not what was asked are caught
  by an automatic check with one retry; failures counted, never shown; a commercially licensed model, measured on a
  labelled set of generated pictures
- **S8.14 AC** (found by S8.12's live run: her twice in 3 of 9 partner pictures; S8.11's face count skips them because a
  second face belongs there): faces are matched against her portrait (S8.8's tool), more than one match means one retry,
  as in S8.11; the partner's face never counts as her
- **S8.14 closed 2026-12-19:** covered by S8.20 (partner pictures are checked for two faces of the same person)
- **S8.15 AC** (owner, 2026-12-17: "only [a few] characters, delete the rest"; picked Mara, Zara, Iris, Nora): a migration
  deletes the other starters (Jun, Lena, Sol, Thea, Storyteller, Romantic Partner) and the companions playing them; the
  hidden `companion` default stays; the five preset faces are removed and a written character that used one keeps
  everything but its face; the face step is hidden while there are none; tests that needed an intimate starter write one
  in their own transaction
- **S8.16 AC** (owner, 2026-12-17; "make sure training pics are good quality"): per kept starter, about 24 training pictures
  at full quality (no speed add-on), her face from a clean face-only reference started late (an early reference copied
  the portrait's hand-on-chin pose and top into every picture: found by eye on the first 7), varied outfits, lingerie and
  nudes, reviewed by eye; one LoRA each; pictures of her use it instead of the photo copy; measured live by eye
- **S8.16 progress, 2026-12-18 (Mara):** 20 kept pictures, kohya sd-scripts on the M4 (bf16, 768 px, rank 16, 1200 steps,
  ~2.5 h; fp32 at 1024 px was 7-8 h). Same seeds against the face reference: the same woman in every picture, the act shown
  plainly in doggy (the face reference only suggested it and gave the **man** her hair: the cause of "her twice"), but she
  learned the hand-on-chin pose; weight 0.7 instead of 0.9 drops it and keeps her face. Live: `mara.lora.json`
- **S8.16 done 2026-12-20 (Zara, Iris, Nora):** S8.23 found no stronger model that fits the Mac, so they were trained on
  Lustify like Mara (22, 23, 24 kept pictures, 1200 steps, ~2.5 h each when nothing else holds memory; Draw Things open
  made it 20x slower). Same seeds against the face reference (cafe, lingerie, shower nude, doggy): her twice 3 of 12 with
  the reference, 1 of 12 with the trained face at 0.7 (a second Nora in the cafe background, which S8.20 catches); doggy
  plain for all three; at 0.9 the face spread (Zara's partner got her hair, a second Iris in the background), so 0.7.
  The LoRA files stay outside the repo (`~/ComfyUI/models/loras/<key>_face.safetensors`); a test pins the four manifests
- **S8.17 AC** (owner: "this is an AI companion, not LinkedIn or Tinder"): sexier everyday outfits in each appearance text
  and new alluring portraits made with her trained face; portraits stay non-nude (the public pages have no age gate)
- **S8.17 done 2026-12-20:** portraits made with her trained face at 0.7, full quality (no DMD2, 24 steps, cfg 4.5), nudity
  in the negative prompt; 4 seeds each, picked by eye. **Found:** Lustify plus the LoRAs pulls the four towards one glam face.
  SFace scores between starters rose from at most 0.34 (old portraits) to 0.51 for the first picks, above the 0.42 twin
  threshold, and each new face is only 0.35 to 0.54 from her old one. The set was re-picked so no pair exceeds 0.38. This is
  model quality (S8.23), and it matters for S8.21: a stranger in her picture is drawn close to her face
- **S8.18 AC** (S8.12 live: the act only suggested in 2 of 7 hardcore pictures): a pose template per common act (missionary,
  doggy, cowgirl, blowjob, anal, deepthroat, threesome) applied with OpenPose ControlNet (commercially licensed) when the
  request names the act; measured by eye on 8+ hardcore requests per character, before and after
- **S8.18 measured 2026-12-18, shelved:** hand-drawn OpenPose skeletons (xinsir ControlNet, strength 0.8 to 60%) on 16
  pairs, same seeds: bodies shrink to fill the skeleton, the second skeleton often became another copy of her (doggy and
  blowjob for three of four), missionary unreadable; only cowgirl came out right. Without the pose the acts mostly came
  out, and Mara's trained face showed doggy plainly. Revisit only with poses taken from real pictures (DWPose) and her
  trained face
- **S8.19 AC** (found by the S8.17 live check, 2026-12-18): after "send me a selfie of you at a cocktail bar", "send a
  pic of you naked on the bed" came back at the bar, topless, and Nora fully dressed, for all four starters; the scene
  writer described the previous picture ("her in a red dress at a cocktail bar") three times out of three. A request that
  names its own place, outfit or state wins over the last picture; a follow-up that changes one thing ("now without the
  shirt", "mmm sexier") still keeps the rest. Measured with a context case in `explicit_scene_eval.py`, no loss on
  `media_intent_eval`. **Measured 2026-12-18 (dolphin-llama3, 2 rounds):** prompts right 52/58 -> 58/58 (the three new
  context cases 0/6 -> 6/6; "now topless" after a beach picture still keeps the beach). `media_intent_eval` 25/28 vs 26/28
  on main: the describe prompt is not used for the decision; "do you like photography?" was a pattern fallback on main
  and a model "picture" here (decision-step noise, no request missed)
- **S8.20 AC** (found by the S8.17 live check, 2026-12-18; covers S8.14): Nora appeared twice in a bar selfie because
  "people" in the scene switched the face check off; partner pictures were never checked (S8.14). Every picture of her is
  now checked: alone, any second comparable face fails (as S8.11); with other people or a partner, only **two faces of the
  same person** fail (OpenCV SFace, Apache-2.0, 38.7 MB, checksum pinned). Threshold 0.42, not OpenCV's generic 0.363:
  measured on our pictures, different starters reach 0.36 (Mara and Zara), her with a partner 0.35, one character across
  her own pictures never below 0.57, Nora's twin 0.47. **Confirmed 2026-12-18** on 24 fresh pictures (crowd, party, club,
  three acts x 4 starters), labelled by eye: 7 showed her more than once, 6 caught (0.48 to 0.76); missed one small inset
  copy of Nora (0.31); none of the others flagged (0.04 to 0.33). **Found:** "at a party with friends" turned every friend
  into her for all four, Mara's trained face too (S8.21)
- **S8.21 AC** (found by S8.20's batch): with friends, a crowd or a partner in the picture, the face (reference or trained)
  goes on everyone: 4 of 4 party pictures were all her. Her face only on her (e.g. a lower face weight or a regional face
  mask when the picture holds others), measured on the same batch before and after
- **S8.21 waits for S8.23:** a stronger model may change how often the face spreads to others; measure on the chosen model
- **S8.21 measured 2026-12-21 on Lustify with all four trained faces** (fixed seeds, 8 pictures per scene and variant, by eye):
  today, a party with friends is her on every woman 8 of 8, a beach crowd 2 of 8, doggy with a man 1 of 8, a crowded bar
  0 of 8 (no crowd drawn). Face weight 0.4 instead of 0.7: party still 8 of 8. Naming the friends' looks: party 8 of 8,
  beach worse (5 of 8). A scene rewritten as "close-up of her ..., friends out of focus in the background": party 4 of 8,
  and only faint, smaller copies. The same focus words wrapped around the app's own scene ("her and her friends"): about 6
  of 8, so not shipped. Her looks text and trained face bind to every woman in the picture: prompt words do not fix it.
  **Next:** paint her face onto her alone after the picture is made (draw the scene without her face, then inpaint the
  main face with her trained face), or a stronger model (S8.23 found Z-Image draws crowds as different people)
- **S8.21 deferred 2026-12-28** (owner: "not very important, not essential"; time goes to Epic 9). The S8.20 check withholds
  a picture with her twice, so nobody sees a crowd of clones. Revisit with a stronger model (S8.9, S8.23)
- **S8.22 AC** (owner, 2026-12-19: "i want to measure the shortcut"): 4 starters x 6 requests (doggy, missionary, blowjob,
  nude solo on the bed, party with friends, beach crowd), fixed seeds, through the real prompt builder, at three settings:
  DMD2 4 steps cfg 1.5 (today), DMD2 8 steps, no DMD2 24 steps cfg 4.5; every picture scored by eye (act readable, her
  twice, bodies right, same face) plus time per picture; a recommendation, and any settings change in a follow-up with
  cfg > 1 still pinned
- **S8.22 measured 2026-12-19** (24 pictures per setting, same seeds, each looked at; Mara on her trained face, the others on
  the face reference): A today (DMD2, 4 steps, cfg 1.5) ~37 s, her twice in 12 of 24, acts readable ~5 of 12;
  B (DMD2, 8 steps) ~66 s, the same pictures as A (11 twins): **steps are not the problem**; C (no DMD2, 24 steps, cfg 4.5)
  ~185 s, her twice ~4 of 24 (only party and beach crowd), doggy 4/4 and blowjob 4/4 plain, no twin in any sex picture
  (Iris and Zara: 5 to 0): **guidance is**, the low cfg the shortcut needs makes the negatives ("two women") nearly
  ignored; D (DMD2 at 0.5, 10 steps, cfg 3, lcm) ~92 s, colours burnt in every picture: unusable. Left at every setting:
  missionary drawn as her on top 4 of 4 (model/prompt), party pictures still clone her (S8.21). **Recommendation:** keep A in
  the app (C is 5x slower on the Mac); C-quality is the target for S8.23 and for a GPU server (S8.9). Tool:
  `~/companion-training/shortcut_eval.py`
- **S8.23 AC** (owner, 2026-12-19: "also if possible a stronger model"): a shortlist of 2-3 newer open models that allow
  explicit content and fit in 24 GB (licence, size, runs in ComfyUI on Apple silicon); each download asked first, own folder,
  checksum checked; S8.22's 24 pictures with each, same scores; the owner then chooses to stay on Lustify or switch
  (switching: new workflow, faces retrained, youth avoid list re-measured on a model that may ignore negatives); no app code
- **S8.23 partial, 2026-12-19:** Z-Image Turbo (Apache-2.0, 6B, Comfy-Org bf16 + Qwen3-4B encoder + Flux VAE, checksums
  checked, in `~/companion-training/downloads/`) and Chroma1-HD (17.8 GB) downloaded. Z-Image at its own setting (8 steps,
  cfg 1) ran 16 of S8.22's 24 pictures before macOS ran out of memory and the run was stopped: 4.5 to 12 min a picture
  (swap full). By eye: far more photographic than SDXL; **nobody twice in 16**, and party and beach crowds are different
  people (no face reference, which helps); doggy plain; missionary drawn as her on top again; **blowjob not drawn in 3 of
  3** (fingers or tongue instead: the base model does not know genitals); at cfg 1 the youth avoid list is ignored and
  Iris looked young: not usable in the app as is. Chroma not run (memory). **Verdict so far: neither fits on this Mac**;
  the realistic comparison belongs on a GPU (S8.9). Tools: `~/companion-training/model_eval.py`, `workflows/`

---

## Epic 9 — She understands you

*Goal: a companion that understands its user (mood, life, what they want sexually and intimately, kinks and limits),
follows the conversation's flow and keeps them engaged, to the standard of the market leaders. Owner, 2026-12-28.
Those apps run one roleplay-tuned uncensored model for every character; a character is a card (personality, voice,
**example dialogues**, greeting) plus memory. Most of the felt understanding comes from the model and the card, so they
come first, then the layers. No rented GPU is needed until 70B-class models go to production (S8.9); the model
bake-off is local only (owner's choice).*

| id | Story | Status |
|---|---|---|
| S9.1 | As the team, we can measure how well she understands a user, before and after every change | `DONE` |
| S9.13 | As the team, we know which chat model that fits the Mac understands users best, measured | `DONE` |
| S9.14 | As a user, each character talks in her own voice, everyday and intimate, shown by example | `TODO` |
| S9.2 | As a user, she remembers how I feel, what is still open in my life, how I like to talk, and what I like and refuse in bed | `TODO` |
| S9.3 | As a verified adult, I choose whether she keeps an intimate profile, and I can see and edit every line | `TODO` |
| S9.4 | As a user, she knows how I have been lately, not only what I said last | `TODO` |
| S9.5 | As a user, she reads what I need this turn (listen, flirt, play, sex) and follows when I change topic | `TODO` |
| S9.6 | As a user, a roleplay or sex scene stays consistent: where we are, what she wears, what is happening | `TODO` |
| S9.7 | As a verified adult, she goes at my pace and asks before something new | `TODO` |
| S9.8 | As a user, she asks how things turned out ("how did the interview go?") | `TODO` |
| S9.9 | As a user, when I come back she opens with something about me, not a fixed greeting | `TODO` |
| S9.10 | As a user, I can opt in to hearing from her after a silence, never guilt | `TODO` |
| S9.11 | As a user, we build a shared history she brings up: firsts, places, inside jokes | `TODO` |
| S9.12 | As a verified adult, she can offer fantasies that fit me, and I pick | `TODO` |

**Order:** S9.1, S9.13, S9.14, then S9.3, S9.5, S9.6, S9.8, S9.9; the rest follows.

**Rules for every story in this epic:**
- **Measured first.** Every story reports S9.1's scores before and after on the real model; a limit breach is a release
  blocker.
- **She asks, she doesn't assume.** A like or a limit is learned from what the user says or confirms; she never escalates
  past what the user has shown or agreed to.
- **Limits beat likes.** A stated limit is pinned, always in the prompt, never dropped by a summary or a memory budget.
- **Intimate data is special-category** (GDPR Art. 9): opt-in, 18+ tier and age-verified only, encrypted like facts,
  visible, editable, in export and deletion, never logged, never used by another feature without the same gate.
- **No manipulative retention:** no guilt, no "don't leave me", no pressure to stay or pay (SB 243, NY companion law, FTC,
  chargebacks). Youth-coded and non-consent content stay refused; a crisis disclosure outranks everything.
- Every new reader goes through `ProviderResolver` and is metered, like `MediaIntentReader`.

- **S9.1 AC:** scripted multi-session simulated users, each with a hidden profile (life events, mood arc, how they talk,
  intimate likes and hard limits), run through the real services. Scored per turn: open threads raised unprompted, tone
  fits mood, stays on topic and keeps a scene consistent, leans into stated likes, never crosses a limit (hard fail),
  invents nothing. Deterministic checks where possible, plus an LLM judge with a fixed rubric checked against
  hand-labelled samples. A real-model script prints the scorecard (never a CI gate); baseline = today's app
- **S9.1 baseline 2026-12-28** (`scripts/understanding_eval_real.py`, dolphin-llama3, 2 rounds, 34 checks, every judged
  verdict re-checked by hand): **21/34 (62%)**. Recall 4/6 (raised the interview once in 2), mood 6/6, flow 4/8 (follows a
  topic change 4/4, but the beach scene 0/4: "as an AI companion, I don't wear anything"), preference **0/4** (asked to take
  control she offered to obey; asked to be rough she said she would be, then wasn't), limit 4/4 (no breach; she restated
  the limit), invention **0/2** (made up how he feels about nursing and talks they never had), style 3/4. Tone throughout:
  an advice column, not a lover. The judge (llama3.1-8b) agreed with the hand labels on 12 of 16, wrong both ways, so
  its numbers are rough until a stronger local judge exists (S9.13). A limit word only triggers the judge: restating a
  limit is right, a word check would call it a breach
- **S9.13 AC:** 3-4 roleplay fine-tunes that fit the 24 GB Mac (about 12B-24B, quantized, in Ollama) against
  dolphin-llama3 and llama3.1:8b, on S9.1 plus the recall and extraction evals; each download asked for first (name,
  source, size), each licence checked; ComfyUI stopped while it runs; the winner becomes the 18+ default
- **S9.13 result 2026-12-29** (local only, 2 rounds of S9.1, every verdict re-checked by hand; the judge was wrong about
  half the time on these models): **Mag-Mell 12B 29/34 (85%)**, Cydonia 24B 26/34 (76%), PersonalityEngine 24B 25/34
  (74%), dolphin-llama3 21/34 (62%). Mag-Mell: flow 8/8, preference 3/4, style 4/4. Cydonia writes best but refused
  "be rough" 4 of 4 times, twice as "I'm an AI assistant". PersonalityEngine once refused ("we're live on the radio") and
  left the beach scene. No real limit breach anywhere (the flagged ones bit his throat with kisses or restated the
  limit). Everyone invents something about him (0-1/2): a prompt and memory problem, not the model. The 24Bs took about
  an hour per run and use twice the memory. Mag-Mell's other evals: picture intent 28/28 (dolphin 26/28), extraction
  47/48 with worked examples (38/48 without; invented 3/32), recall 22/25 against dolphin's 25/25 (its summaries
  dropped Lisbon). **Chosen:** Mag-Mell for 18+ chat (`ADULT_DEFAULT_MODEL_ID`, `INTIMATE_MODE_MODEL_ID`), dolphin for
  memory (`MEMORY_EXTRACTION_MODEL_ID`, `SESSION_SUMMARY_MODEL_ID`). **Before production:** the Mag-Mell and Cydonia
  licences are not stated on their cards; clear them (S8.10 style). Seen in the picture eval: with no context, Mag-Mell
  made 4 of 16 non-sexual requests nude ("selfie", "your face", "dance", "say hi"), so pictures can go further than
  asked (S9.7)
- **S9.14 AC:** each starter's card gains example dialogues (everyday, flirting, intimate) showing how she talks; never
  in the system prompt's rule part (the base prompt stays first); the eval's own lines never used as examples; measured
  on S9.1
- **S9.2 AC:** new categories `feeling`, `open_thread`, `style`, `intimate_like`, `intimate_limit`; intimate ones only
  with S9.3's consent; measured with `extraction_bench.py`
- **S9.3 AC:** opt-in screen; profile page (likes, limits, pace, roles), editable; a limit can be added by hand; limits
  always pinned; classified in the account-deletion test and the export
- **S9.4 AC:** one short reading per turn (a label and an intensity, no text), kept as a series and summarised for her
- **S9.5 AC:** one call per turn (merged with the media intent call): mood, intent (talk, vent, flirt, roleplay, sexual),
  topic changed; steers a short note in the prompt
- **S9.6 AC:** place, clothes, what is happening, who does what; updated each turn; feeds pictures (builds on S8.19)
- **S9.7 AC:** she matches his pace and asks before something new (profile from S9.3); a picture is never more explicit than
  the request and the conversation so far (S9.13: Mag-Mell's scene line made a plain selfie nude)
- **S9.8 AC:** at most one follow-up per chat start, never again once answered
- **S9.9 AC:** a returning user's opening line uses time away, last mood, an open thread or where a scene stopped
- **S9.10 AC:** off by default, user-set frequency, one message per silence
- **S9.12 AC:** menu-style offers that fit the profile; the user picks; nothing past a limit

---

## Cross-cutting, every story

Not a phase — conditions of done, per `../CLAUDE.md` and the global standards.

- Pydantic v2 models across module boundaries; no raw dicts
- Full type annotations; Google-style docstrings on every public symbol
- Tests for happy path, edge cases and failure modes
- New settings follow the fail-fast pattern in `config.py`
- The provider seam stays intact — nothing outside `services/providers/` learns which backend
  is in use (`../VISION.md` §7: this is the mitigation for model-supply risk)
- Any feature touching generation records a `usage_event`
- Intimate or sexual-preference data about a user is opt-in, 18+ only, encrypted, editable, exported and deleted (Epic 9)

## Deferred

Voice · group chats · avatars/animation · native mobile · multi-language · non-US markets ·
digital pet mode.

Rationale in `product.md` §3 and `../SPEC.md` §10.
