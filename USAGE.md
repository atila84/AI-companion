# Usage

How to set up and run the AI Companion app locally. See `SPEC.md` for the product design and
`.claude`-tracked plan history for what's built vs. deferred — the short version: this is a
walking-skeleton increment. One hardcoded persona, one provider (Claude), no mode switching, no
accounts, no database. Enough to send a message and get a real streamed reply.

## Prerequisites

- Python 3.10+
- Node 18+
- An Anthropic API key — create one at https://console.anthropic.com/settings/keys

## One-time setup

```bash
cd "AI companion/backend"
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
cp .env.example .env
# edit backend/.env and replace sk-ant-your-key-here with your real key

cd ../frontend
npm install
```

## Running it

**Option A — one command, one terminal:**

```bash
cd "AI companion"
./dev.sh
```

Starts both servers, prints their URLs, stops both on Ctrl+C. It also checks for the common
setup mistakes below before starting anything.

**Option B — manual, two terminals** (useful if you want to see each server's logs separately,
or restart one without the other):

```bash
# terminal 1 — backend
cd "AI companion/backend"
source .venv/bin/activate
python -m uvicorn src.main:app --reload --port 8000
```

```bash
# terminal 2 — frontend
cd "AI companion/frontend"
npm run dev
```

Either way: open **http://localhost:5173**, type a message, hit Send.

## Database

The backend requires Postgres and **refuses to start without a valid
`DATABASE_URL`** — a missing or malformed one is a configuration error, caught at
startup rather than on the first query.

### macOS (Homebrew) — the local setup

```bash
brew install postgresql@17
brew services start postgresql@17
createdb ai_companion
```

### With Docker instead

```bash
POSTGRES_PASSWORD=devpassword docker compose up -d db
```

Then use `postgresql+asyncpg://postgres:devpassword@localhost/ai_companion`.
`docker-compose.yml` is also the deployment topology (`SPEC.md` §2); it binds
Postgres to `127.0.0.1` so it is never reachable from the internet.

### Point the app at it

Add to `backend/.env`:

```
DATABASE_URL=postgresql+asyncpg://localhost/ai_companion
```

**The `+asyncpg` matters.** A plain `postgresql://` URL — what `psql` and most
tools print — cannot be used by the async engine, so it is rejected at startup
with a message telling you to change the scheme. Better than failing on the
first query under load.

Optional, with sensible defaults: `DATABASE_POOL_SIZE` (5),
`DATABASE_MAX_OVERFLOW` (10), `DATABASE_POOL_TIMEOUT_SECONDS` (30).

### Encryption key for chat history

Saved conversations are encrypted before they reach Postgres, and the backend
**will not start without a key**:

```bash
cd backend && source .venv/bin/activate
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Put the output in `backend/.env` as `MESSAGE_ENCRYPTION_KEYS=<key>`.

**Back this key up somewhere other than the database.** If it is lost, every
saved conversation becomes permanently unreadable. To rotate, list the new key
first and keep the old one(s), comma-separated (`MESSAGE_ENCRYPTION_KEYS=<new>,<old>`);
old messages stay readable, new ones use the new key.

### Using the 18+ features locally (intimate mode, uncensored models)

These need a verified adult, and **no real age-verification vendor is integrated yet**. By default the 18+ tier
is closed for everyone. For local development, opt in to the stub in `backend/.env`:

```
AGE_VERIFICATION_PROVIDER=dev_stub
```

Then open **Your companion** and choose the mode or persona; the app offers "Verify my age", and the stub
approves instantly. `dev_stub` is **not** age verification: never enable it on a deployed server.

### Check it

```bash
curl -s localhost:8000/health
```

`{"status":"ok","database":{"ok":true,"detail":null}}` and HTTP 200 when the
database is reachable; HTTP **503** with `"status":"degraded"` and the driver's
error in `detail` when it is not. The status code alone is enough for an uptime
check.

The app does **not** need restarting after the database comes back — pooled
connections are revalidated before use.

### Migrations

Schema changes are versioned with Alembic. Run from `backend/` with the venv active.

```bash
alembic upgrade head                          # apply everything (do this after a pull)
alembic revision --autogenerate -m "add users"  # generate from model changes
alembic downgrade -1                          # undo the last revision
alembic current                               # what's applied
alembic check                                 # do the models and the database agree?
```

The URL is **not** in `alembic.ini` — `migrations/env.py` reads it from `Settings`,
so there is one source of truth and no credentials in a checked-in file.

**Always read a generated migration before applying it.** Autogenerate is a
starting point: it misses renames (it sees a drop plus an add, which loses the
data) and cannot infer data backfills.

A new model is invisible to autogenerate until it both subclasses `Base` from
`src/db.py` *and* its module is imported in `migrations/env.py`.

## Running tests

```bash
cd "AI companion/backend"
source .venv/bin/activate
pytest
```

Frontend has no test suite yet (out of scope for this increment); `npm run build` type-checks it.

## Optional: local video generation (free)

Image generation uses your local generator (see Draw Things below) and never falls back to an outside service; Pollinations can be picked by hand and is marked external. **Video generation needs a local
ComfyUI server** — there is no free hosted video API (every Pollinations video model is
paid-only, and Hugging Face retired its free serverless inference tier). Until you set this
up, the Video picker in the UI stays greyed out; everything else works normally.

Generation is slow: expect **several minutes per clip** on Apple Silicon.

### 1. Install ComfyUI

```bash
git clone --depth 1 https://github.com/comfyanonymous/ComfyUI.git ~/ComfyUI
cd ~/ComfyUI
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

On Apple Silicon, torch uses Metal (MPS) automatically — no CUDA setup.

### 2. Download the models

LTX-Video 2B is the model to use on a Mac. Wan 2.2 and HunyuanVideo have no stable Metal
path (an M1 Max took ~82 min for a 2-second clip), and Wan is reported to produce silently
corrupted output on M4 specifically (ComfyUI issue #15793).

```bash
cd ~/ComfyUI
curl -L -o models/checkpoints/ltx-video-2b-v0.9.safetensors \
  "https://huggingface.co/Lightricks/LTX-Video/resolve/main/ltx-video-2b-v0.9.safetensors"
curl -L -o models/text_encoders/t5xxl_fp16.safetensors \
  "https://huggingface.co/comfyanonymous/flux_text_encoders/resolve/main/t5xxl_fp16.safetensors"
```

That's ~18GB. **Use the `fp16` text encoder, not `fp8`.** Metal cannot represent float8 at
all (`RuntimeError: Undefined type Float8_e4m3fn`), and fp16 is the combination actually
verified working here.

### 3. Generate once in the GUI first

```bash
cd ~/ComfyUI && .venv/bin/python main.py --cpu-vae
```

**`--cpu-vae` is required on Apple Silicon, not optional.** PyTorch's Metal backend has a
broken `conv3d` kernel: it silently returns all zeros instead of erroring. LTX's VideoVAE is
a 3D causal VAE built on conv3d, so without this flag every frame decodes to uniform grey
while ComfyUI cheerfully reports success. Verify it yourself:

```bash
~/ComfyUI/.venv/bin/python -c "
import torch
x=torch.randn(1,4,5,16,16); w=torch.randn(8,4,3,3,3)*0.1
print('cpu  std:', torch.nn.functional.conv3d(x,w,padding=1).std().item())
print('mps  std:', torch.nn.functional.conv3d(x.to('mps'),w.to('mps'),padding=1).std().item())
"
```

A non-zero CPU std and a 0.0 MPS std confirms the bug. Sampling still runs on the GPU; only
the VAE decode moves to CPU, costing roughly 30s per clip.

Open http://127.0.0.1:8188, then **Workflow -> Browse Templates -> Video**, and pick
**LTXV Text to Video**. Before running it:

- Leave the **CLIPLoader** node on `t5xxl_fp16.safetensors` (see the fp8 warning above).
- If it runs out of memory, lower **EmptyLTXVLatentVideo**'s width/height/length
  (768x512x97 is the default; 512x320x65 is a safer starting point).

**Do not skip this step.** If it cannot generate here, nothing in the app can help — this is
where you settle on dimensions that actually fit.

### 4. Export the workflow for the app

Once it generates successfully:

1. Set the **positive** `CLIPTextEncode` node's text to exactly `{prompt}` (the one with the
   long scene description, not the one listing "low quality, worst quality, ...").
2. **Workflow -> Export (API)** — not plain "Export", which saves the editor format that the
   `/prompt` endpoint rejects.
3. Save it as `backend/workflows/ltx-video.json`.

You do not need to touch the seed: the app randomises it on every request, so a repeated
prompt generates a new video rather than replaying ComfyUI's cached one.

### 5. Point the app at ComfyUI

Add to `backend/.env`:

```
COMFYUI_BASE_URL=http://127.0.0.1:8188
```

Restart the backend. The Video picker should now offer "LTX-Video (local, uncensored)".
Leave ComfyUI running whenever you want video generation.

## Troubleshooting

**`ERROR: [Errno 48] Address already in use`**
Something is already listening on that port — usually a dev server from an earlier session that
didn't get stopped. Find and stop it:
```bash
lsof -nP -iTCP:8000 -sTCP:LISTEN   # or :5173 for the frontend
kill <PID>
```

**`cd: no such file or directory: frontend`**
You ran `cd frontend` from inside `backend/` instead of the project root. `backend/` and
`frontend/` are siblings — `cd ..` first, or open a fresh terminal at the project root.

**Chat returns a 401 / "invalid x-api-key" error in the UI**
`backend/.env` still has the placeholder key, or an invalid one. Edit `backend/.env`, set a real
`ANTHROPIC_API_KEY`, then restart the backend (it only reads `.env` at startup, so `--reload`
picking up code changes won't pick up a `.env` edit — stop it with Ctrl+C and rerun).

**Server won't start at all, backend terminal shows a `ValidationError` about `anthropic_api_key`**
`backend/.env` is missing entirely, or missing that field. `cp backend/.env.example backend/.env`
and fill in your key. This is the app's fail-fast check — it refuses to start rather than fail
obscurely on the first chat request.
**Video picker is greyed out saying "none available — set COMFYUI_BASE_URL"**
Expected until you complete "Optional: local video generation" above. `COMFYUI_BASE_URL` is
unset, so the app hides a backend it knows would fail. Nothing is broken.

**Video request errors with "ComfyUI workflow not found at ..."**
You set `COMFYUI_BASE_URL` but never exported the workflow. Do step 4 above — the file must
land at `backend/workflows/ltx-video.json`.

**Video request errors with "has no {prompt} placeholder"**
You exported the workflow before editing the prompt node's text to `{prompt}`, so your prompt
would have been silently ignored. Fix the node, re-export.

**Video request errors with "ComfyUI rejected the workflow"**
Usually the editor format was exported instead of the API format. Re-export with
**Export (API)**. The error text quotes ComfyUI's own validation message, which names the
offending node.

**The same prompt keeps returning the identical video**
ComfyUI serves a cached result when the workflow graph is unchanged. The app randomises
`seed`/`noise_seed` inputs to prevent this, so if you still see it, your sampler names its
seed input something else — rename it or add it to `_SEED_INPUT_NAMES` in
`backend/src/services/video_providers/comfyui_provider.py`.

**The generated video is blank / uniform grey**
You started ComfyUI without `--cpu-vae`. Metal's `conv3d` returns all zeros, so the VAE
decodes nothing while ComfyUI still reports success — see step 3 above for the one-line
check. A suspiciously tiny output file (~14KB for a few seconds, versus ~100KB+ for real
content) is the tell: blank frames compress to almost nothing.

Note the sampler is *not* at fault here. If you dump the latent with a `SaveLatent` node it
will look healthy (no NaNs, std ≈ 0.9) — only the decode is broken.

**Video generation times out**
Default budget is 900s. Either lower the workflow's resolution/frame count, or raise
`COMFYUI_TIMEOUT_SECONDS` in `backend/.env`.

**Backend won't start: `DATABASE_URL must use the async driver`**
Your URL starts with `postgresql://` or `postgres://`. The async engine needs
`postgresql+asyncpg://`. Change the scheme in `backend/.env` and restart.

**Backend won't start: `Field required [type=missing]` for `database_url`**
`backend/.env` has no `DATABASE_URL` line. See "Database" above. `./dev.sh`
checks for this before starting anything.

**Backend won't start: `message_encryption_keys` missing or `Invalid message encryption key`**
`backend/.env` has no `MESSAGE_ENCRYPTION_KEYS`, or it isn't a Fernet key. See
"Encryption key for chat history" above. `./dev.sh` checks for this too.

**Reloading a chat fails with `Could not decrypt stored chat content`**
The key in `backend/.env` is not the one the messages were saved with (or it was
rotated out). Restore the original key; there is no way to recover the text without it.

**`/health` returns 503 with "Connection refused"**
Postgres isn't running. `brew services start postgresql@17`, or
`docker compose up -d db`. The app recovers on its own once it's back — no
restart needed.

**`/health` returns 503 with "database ... does not exist"**
Postgres is running but the database wasn't created: `createdb ai_companion`.

**`alembic` says "Target database is not up to date"**
Someone added a revision since you last ran it. `alembic upgrade head`.

**Autogenerate produced an empty migration when you changed a model**
The model's module isn't imported in `migrations/env.py`, so `Base.metadata`
never saw it. Import it there and regenerate.

**Autogenerate wants to drop and recreate a column you renamed**
Expected — it compares states and cannot see intent. Hand-edit the revision to
use `op.alter_column(..., new_column_name=...)`, or the data is lost.

## Getting emails to your inbox while developing

By default the app **prints** emails (confirmation links, password resets, receipts) in the backend terminal under
`=== EMAIL` and sends nothing; copy the link from there if you just need to continue. To receive real emails, use your
Gmail (SMTP is only the mail server's address and login):

1. Google account, Security: turn on 2-Step Verification.
2. Open https://myaccount.google.com/apppasswords, create an app password called "AI Companion", copy the 16 letters.
3. In `backend/.env`, uncomment the email block and fill in your Gmail address and the app password. Restart `./dev.sh`.
4. Create a test account: the email arrives within seconds (check spam). If it does not, the backend terminal shows
   `verification email not sent` with the reason.

Gmail is for local testing only. Real users need a sending service and your own domain (`OPERATIONS.md`).

## Local, uncensored images on a Mac (Draw Things)

Free, private, nothing leaves your machine. Tested on an M4 MacBook Air (about 18 s for a 512px image with SD 1.5).

1. Install **Draw Things** from the Mac App Store.
2. Download a model, e.g. SD 1.5 (`v1-5-pruned-emaonly.safetensors`, 4 GB) from Hugging Face
   (`stable-diffusion-v1-5/stable-diffusion-v1-5`), and import it in Draw Things (model dropdown, Manage, Import).
3. Draw Things, Settings, **Advanced**: switch **API Server** on, protocol **HTTP**, port **7860** (the gRPC option does not work with this app).
4. In `backend/.env`: `AUTOMATIC1111_BASE_URL=http://localhost:7860`, then restart `./dev.sh`.
5. In the app pick **Stable Diffusion (local, uncensored)** in the image-model list.

Draw Things must be open, with a model loaded, whenever you generate. The app's own prompt checks still apply.
