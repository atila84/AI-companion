"""Application configuration.

Settings are loaded from environment variables / a local `.env` file. Construction
deliberately fails fast (a `pydantic.ValidationError`) when `ANTHROPIC_API_KEY` is
unset, rather than allowing the app to start and fail obscurely on the first chat
request — see `src/main.py` for how this is surfaced as a clear startup error.
"""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from src.services.image_providers.registry import ImageProviderId
from src.services.providers.exceptions import ProviderConfigError
from src.services.providers.registry import ProviderId
from src.services.video_providers.registry import VideoProviderId


class ModelCatalogEntry(BaseModel):
    """One selectable (provider, model) pair exposed to clients.

    Attributes:
        id: Stable identifier the client sends as `ChatRequest.model_id`
            (e.g. `"openrouter/dolphin-mixtral-8x22b"`).
        provider_id: Which provider factory handles this entry.
        model: Backend-specific model string passed through to the SDK call.
        display_name: Shown in the frontend model picker.
        cost_tier: Whether calling this model costs money.
        uncensored: Whether this model has no built-in content filtering.
            Drives the independent safety-layer wrap in `ChatService`.
        extraction_examples: Whether fact extraction on this model works better with worked examples. **Measure before
            setting it** (`scripts/extraction_bench.py`): they help some small models and make others invent facts.
        enabled: Allows disabling a catalog entry without deleting it.
    """

    id: str
    provider_id: ProviderId
    model: str
    display_name: str
    cost_tier: Literal["free", "paid"]
    uncensored: bool = False
    extraction_examples: bool = False
    enabled: bool = True


def _default_catalog() -> list[ModelCatalogEntry]:
    """The initial hardcoded model catalog.

    A DB-backed, admin-editable catalog is future work — this increment
    ships a fixed list covering each requested category (paid, free,
    uncensored) via OpenRouter, plus the existing Claude entry.
    """
    return [
        ModelCatalogEntry(
            id="claude/claude-opus-5",
            provider_id=ProviderId.CLAUDE,
            model="claude-opus-5",
            display_name="Claude Opus 5",
            cost_tier="paid",
        ),
        ModelCatalogEntry(
            id="openrouter/llama-3.1-8b-instruct",
            provider_id=ProviderId.OPENROUTER,
            model="meta-llama/llama-3.1-8b-instruct",
            display_name="Llama 3.1 8B (via OpenRouter)",
            extraction_examples=True,
            cost_tier="paid",
        ),
        # OpenRouter's free models come and go (gemma-2-9b and deepseek-chat-v3.1 free were withdrawn: 404 on
        # 2026-12-14) and are rate-limited upstream, so they are labelled as such and never a default (S8.3).
        ModelCatalogEntry(
            id="openrouter/gemma-4-31b-free",
            provider_id=ProviderId.OPENROUTER,
            model="google/gemma-4-31b-it:free",
            display_name="Gemma 4 31B (free, often busy)",
            cost_tier="free",
        ),
        ModelCatalogEntry(
            id="openrouter/glm-5.3-free",
            provider_id=ProviderId.OPENROUTER,
            model="z-ai/glm-5.3:free",
            display_name="GLM 5.3 (free, often busy)",
            cost_tier="free",
        ),
        ModelCatalogEntry(
            id="openrouter/gpt-4.1",
            provider_id=ProviderId.OPENROUTER,
            model="openai/gpt-4.1",
            display_name="GPT-4.1 (via OpenRouter)",
            cost_tier="paid",
        ),
        ModelCatalogEntry(
            id="openrouter/gemini-2.5-pro",
            provider_id=ProviderId.OPENROUTER,
            model="google/gemini-2.5-pro",
            display_name="Gemini 2.5 Pro (via OpenRouter)",
            cost_tier="paid",
        ),
        ModelCatalogEntry(
            id="openrouter/grok-4",
            provider_id=ProviderId.OPENROUTER,
            model="x-ai/grok-4",
            display_name="Grok 4 (via OpenRouter)",
            cost_tier="paid",
        ),
        ModelCatalogEntry(
            id="openrouter/dolphin-mixtral-8x22b",
            provider_id=ProviderId.OPENROUTER,
            model="cognitivecomputations/dolphin-mixtral-8x22b",
            display_name="Dolphin Mixtral 8x22B (uncensored)",
            cost_tier="paid",
            uncensored=True,
        ),
        ModelCatalogEntry(
            id="openrouter/lumimaid-70b",
            provider_id=ProviderId.OPENROUTER,
            model="neversleep/llama-3.1-lumimaid-70b",
            display_name="Lumimaid 70B v0.2 (uncensored)",
            cost_tier="paid",
            uncensored=True,
        ),
        ModelCatalogEntry(
            id="openai/gpt-4.1",
            provider_id=ProviderId.OPENAI,
            model="gpt-4.1",
            display_name="GPT-4.1 (direct)",
            cost_tier="paid",
        ),
        # A free default for everyone who is not a verified adult (S8.3): local, so it is never busy or withdrawn.
        ModelCatalogEntry(
            id="ollama/llama3.1-8b",
            provider_id=ProviderId.OLLAMA,
            model="llama3.1:8b",
            display_name="Llama 3.1 8B (local)",
            extraction_examples=True,  # measured 2026-12-14: recall 34/48 without, 41/48 with; invented 1/32 both
            cost_tier="free",
        ),
        ModelCatalogEntry(
            id="ollama/dolphin-mixtral",
            provider_id=ProviderId.OLLAMA,
            model="dolphin-mixtral",
            display_name="Dolphin Mixtral (local, uncensored)",
            cost_tier="free",
            uncensored=True,
        ),
        ModelCatalogEntry(
            id="ollama/dolphin-llama3",
            provider_id=ProviderId.OLLAMA,
            model="dolphin-llama3",
            display_name="Dolphin Llama 3 (local, uncensored)",
            cost_tier="free",
            uncensored=True,
        ),
        # S9.13: roleplay fine-tunes that fit a 24 GB Mac (Q4_K_M), measured on the understanding eval. Licences of
        # Mag-Mell and Cydonia are not stated on their cards: clear them before any of them is a production default.
        ModelCatalogEntry(
            id="ollama/mag-mell-12b",
            provider_id=ProviderId.OLLAMA,
            model="hf.co/bartowski/MN-12B-Mag-Mell-R1-GGUF:Q4_K_M",
            display_name="Mag-Mell 12B (local, uncensored)",
            cost_tier="free",
            uncensored=True,
            extraction_examples=True,  # measured 2026-12-29: recall 38/48 without, 47/48 with; invented 8/32 vs 3/32
        ),
        ModelCatalogEntry(
            id="ollama/cydonia-24b",
            provider_id=ProviderId.OLLAMA,
            model="hf.co/bartowski/TheDrummer_Cydonia-24B-v4.3-GGUF:Q4_K_M",
            display_name="Cydonia 24B (local, uncensored)",
            cost_tier="free",
            uncensored=True,
        ),
        ModelCatalogEntry(
            id="ollama/personality-engine-24b",
            provider_id=ProviderId.OLLAMA,
            model="hf.co/bartowski/PocketDoc_Dans-PersonalityEngine-V1.3.0-24b-GGUF:Q4_K_M",
            display_name="PersonalityEngine 24B (local, uncensored)",
            cost_tier="free",
            uncensored=True,
        ),
    ]


def split_keys(value: SecretStr) -> list[str]:
    """Split a comma-separated key list, ignoring blanks and whitespace."""
    return [part.strip() for part in value.get_secret_value().split(",") if part.strip()]


class ImageCatalogEntry(BaseModel):
    """One selectable (provider, model) pair for image generation.

    Same shape as `ModelCatalogEntry`, for the image-generation catalog
    consumed by `services/image_router.py::ImageProviderResolver`.

    Attributes:
        id: Stable identifier, e.g. `"pollinations/flux"`.
        provider_id: Which image provider factory handles this entry.
        model: Backend-specific model string passed through to the SDK call.
        display_name: Human-readable label (not yet surfaced in any UI).
        cost_tier: Whether calling this model costs money.
        uncensored: Whether this backend applies no built-in content filtering.
        external: Whether the request text leaves this machine for someone else's server, so the UI can say so.
        enabled: Allows disabling a catalog entry without deleting it.
    """

    id: str
    provider_id: ImageProviderId
    model: str
    display_name: str
    cost_tier: Literal["free", "paid"]
    uncensored: bool = False
    external: bool = False
    enabled: bool = True


def _default_image_catalog() -> list[ImageCatalogEntry]:
    """The initial hardcoded image-generation catalog.

    Covers each requested tier: a free/uncensored hosted backend that needs
    no setup (Pollinations.ai), a free/uncensored local backend (Automatic1111),
    and a paid/filtered backend (OpenAI).
    """
    return [
        ImageCatalogEntry(
            id="pollinations/flux",
            provider_id=ImageProviderId.POLLINATIONS,
            model="flux",
            external=True,
            display_name="Pollinations Flux (free, uncensored)",
            cost_tier="free",
            uncensored=True,
        ),
        ImageCatalogEntry(
            id="pollinations/turbo",
            provider_id=ImageProviderId.POLLINATIONS,
            model="turbo",
            external=True,
            display_name="Pollinations Turbo (free, uncensored)",
            cost_tier="free",
            uncensored=True,
        ),
        ImageCatalogEntry(
            id="automatic1111/sdxl",
            provider_id=ImageProviderId.AUTOMATIC1111,
            model="sdxl",
            display_name="Stable Diffusion (local, uncensored)",
            cost_tier="free",
            uncensored=True,
        ),
        ImageCatalogEntry(
            id="comfyui/sdxl-face",
            provider_id=ImageProviderId.COMFYUI,
            model="sdxl-lustify",
            display_name="Stable Diffusion with her face (local, uncensored)",
            cost_tier="free",
            uncensored=True,
        ),
        ImageCatalogEntry(
            id="openai/dall-e-3",
            provider_id=ImageProviderId.OPENAI,
            model="dall-e-3",
            external=True,
            display_name="DALL-E 3 (via OpenAI)",
            cost_tier="paid",
        ),
    ]


class VideoCatalogEntry(BaseModel):
    """One selectable (provider, model) pair for video generation.

    Same shape as `ModelCatalogEntry`, for the video-generation catalog
    consumed by `services/video_router.py::VideoProviderResolver`.

    Attributes:
        id: Stable identifier, e.g. `"comfyui/ltx-video"`.
        provider_id: Which video provider factory handles this entry.
        model: Backend-specific model string passed through to the SDK call.
        display_name: Human-readable label (not yet surfaced in any UI).
        cost_tier: Whether calling this model costs money.
        uncensored: Whether this backend applies no built-in content filtering.
        enabled: Allows disabling a catalog entry without deleting it.
    """

    id: str
    provider_id: VideoProviderId
    model: str
    display_name: str
    cost_tier: Literal["free", "paid"]
    uncensored: bool = False
    enabled: bool = True


def _default_video_catalog() -> list[VideoCatalogEntry]:
    """The initial hardcoded video-generation catalog.

    Covers a free/uncensored local backend (a self-hosted ComfyUI server) and
    a paid/filtered backend (OpenAI's Sora). There is no free *hosted* video
    tier to point at: every Pollinations video model is paid-only, and
    Hugging Face retired its free serverless inference API.

    For ComfyUI entries, `model` names the exported workflow file stem under
    `Settings.comfyui_workflow_dir` rather than a model the provider loads
    itself — the workflow decides the model (see
    `services/video_providers/comfyui_provider.py`). LTX-Video is the default
    because it is the open video model with a workable Apple-Silicon path;
    Wan 2.2 has no stable Metal support and is reported to corrupt output on
    M4 specifically (ComfyUI issue #15793).
    """
    return [
        VideoCatalogEntry(
            id="comfyui/ltx-video",
            provider_id=VideoProviderId.COMFYUI,
            model="ltx-video",
            display_name="LTX-Video (local, uncensored)",
            cost_tier="free",
            uncensored=True,
        ),
        VideoCatalogEntry(
            id="openai/sora-2",
            provider_id=VideoProviderId.OPENAI,
            model="sora-2",
            display_name="Sora 2 (via OpenAI)",
            cost_tier="paid",
        ),
    ]


class TierLimits(BaseModel):
    """What one subscription tier may use per rolling window (fair use, S4.2.2). `None` means unlimited.

    Attributes:
        messages_per_day: Chat replies.
        images_per_day: Generated images.
        videos_per_day: Generated video clips (the expensive kind, so it has its own limit).
        cost_budget_usd_per_day: Estimated generation cost (`services/usage/pricing.py`), all kinds
            including the background memory and summary calls. Checked *before* a generation, so a user
            can overshoot by the one reply in flight.
        memory_window_days: How far back the companion remembers on this tier (`None` = everything).
    """

    messages_per_day: int | None = Field(default=None, ge=0)
    images_per_day: int | None = Field(default=None, ge=0)
    videos_per_day: int | None = Field(default=None, ge=0)
    cost_budget_usd_per_day: float | None = Field(default=None, ge=0)
    memory_window_days: int | None = Field(
        default=None, ge=1,
        description="Only memory (facts, earlier chats) touched within this many days is recalled; older is kept "
        "but not used, and comes back on upgrade. `None` = all of it. Pinned facts are always recalled.",
    )


class Plan(BaseModel):
    """One paid plan (`VISION.md` §8). **Prices are placeholders to [VALIDATE]** against willingness to pay.

    Attributes:
        name: Shown to users.
        price_cents: Per period, in the smallest currency unit.
        currency: ISO 4217 code.
        period_days: Billing period length.
    """

    name: str
    price_cents: int = Field(gt=0)
    currency: str = "USD"
    period_days: int = Field(default=30, gt=0)


def _default_plans() -> dict[str, Plan]:
    """The two paid tiers. The tier name is the plan id; `free` is simply no subscription."""
    return {
        "companion": Plan(name="Companion", price_cents=900),
        "intimate": Plan(name="Intimate", price_cents=1900),
    }


#: What each tier unlocks (`VISION.md` §8). A feature a tier lacks is refused with `upgrade_required`.
#: Not enforced: "persistent memory beyond a short window" for free (needs expiry of facts; deferred).
DEFAULT_TIER_FEATURES: dict[str, frozenset[str]] = {
    "free": frozenset(),
    "companion": frozenset({"media", "persona_authoring"}),
    "intimate": frozenset({"media", "video", "persona_authoring", "uncensored"}),
}


def _default_tier_limits() -> dict[str, TierLimits]:
    """Placeholder fair-use limits per tier. **[VALIDATE]** against real unit economics (`VISION.md` §5:
    margin inverts at ~6x median usage) and the pricing table before launch."""
    return {
        "free": TierLimits(
            messages_per_day=200, images_per_day=10, videos_per_day=2, cost_budget_usd_per_day=0.50, memory_window_days=14
        ),
        "companion": TierLimits(images_per_day=50, videos_per_day=5, cost_budget_usd_per_day=3.00),
        "intimate": TierLimits(images_per_day=100, videos_per_day=10, cost_budget_usd_per_day=6.00),
    }


class Settings(BaseSettings):
    """Runtime configuration for the AI Companion backend.

    Attributes:
        anthropic_api_key: Anthropic API key. Required — there is no default,
            so construction fails if it is not set.
        claude_model: Claude model ID used by `ClaudeProvider`. Kept as
            config (not hardcoded in the provider) so it can be changed
            without a code change.
        openrouter_api_key: OpenRouter API key. `None` disables every
            catalog entry with `provider_id == ProviderId.OPENROUTER`.
        openai_api_key: OpenAI API key. `None` disables every catalog entry
            with `provider_id == ProviderId.OPENAI`.
        ollama_base_url: Base URL of a local/remote Ollama server's
            OpenAI-compatible API. No API key is required for Ollama, but
            `None` (the default) disables the Ollama catalog entries — like
            `automatic1111_base_url`, a local Ollama server isn't assumed to
            be running.
        default_model_id: `ModelCatalogEntry.id` used when a request omits
            `model_id` and no persona-mode routing rule applies.
        intimate_mode_model_id: `ModelCatalogEntry.id` routed to when
            `PersonaConfig.mode == "intimate"` and the request omits an
            explicit `model_id`.
        adult_default_model_id: `ModelCatalogEntry.id` a verified adult gets when the request omits `model_id`, the
            companion is not intimate and their tier includes the 18+ tier (S8.3). `None` = the same default as
            everyone. Meant for a free local uncensored model; ignored when it is not enabled.
        model_catalog: The full set of selectable (provider, model) pairs.
        local_image_negative_prompt: What local Stable Diffusion images should avoid (sent as `negative_prompt`).
            The default keeps a base model from adding captions and watermarks. Empty sends none.
        automatic1111_base_url: Base URL of a local Automatic1111/ComfyUI
            Stable Diffusion WebUI server. `None` (the default) disables the
            `automatic1111` image catalog entry — unlike `ollama_base_url`,
            a local SD server isn't assumed to be running.
        default_image_model_id: `ImageCatalogEntry.id` used for every
            auto-detected image-generation turn (see `services/image_intent.py`
            and `ChatService`). Defaults to the Pollinations entry, which
            needs no credentials, so image generation works out of the box.
        image_model_catalog: The full set of selectable image-generation
            (provider, model) pairs.
        comfyui_base_url: Base URL of a local ComfyUI server running an
            open-weight video model. `None` (the default) disables the
            `comfyui` video catalog entry — like `automatic1111_base_url`, a
            local server isn't assumed to be running.
        comfyui_workflow_dir: Directory holding workflow graphs exported from
            ComfyUI (Workflow -> Export (API)). A ComfyUI catalog entry's
            `model` names the file stem within it.
        comfyui_timeout_seconds: Overall budget for one video generation.
            Generous by default because local video generation takes minutes.
        default_video_model_id: `VideoCatalogEntry.id` used for every
            auto-detected video-generation turn (see `services/video_intent.py`
            and `ChatService`).
        video_model_catalog: The full set of selectable video-generation
            (provider, model) pairs.
        database_url: Postgres connection URL. Required — there is no default,
            so construction fails if it is unset, exactly like
            `anthropic_api_key`. Must use the `postgresql+asyncpg://` driver;
            a sync URL is rejected at startup rather than failing on the first
            query.
        database_pool_size: Connections kept open in the pool.
        database_max_overflow: Extra connections allowed above `pool_size`
            under load, closed again when returned.
        database_pool_timeout_seconds: How long to wait for a free connection
            before raising, rather than hanging the request indefinitely.
        auth_rate_limit_max_requests: Requests one client may make to an auth
            endpoint per window. Low by default: these are credential-stuffing
            targets.
        auth_rate_limit_window_seconds: Length of the auth rate-limit window.
        google_client_id: OAuth client id from Google Cloud Console. With
            `google_client_secret`, enables Google sign-in; unset (the default)
            makes the Google routes return 503 rather than fail obscurely.
        google_client_secret: OAuth client secret.
        google_redirect_uri: Callback URL registered with Google; must match
            exactly.
        app_env: `development` (default) or `production`. Production **refuses to start** with an unsafe setting (see
            `_production_is_safe`): insecure cookies, a development stub for billing or age verification, console
            email, non-HTTPS origins, or billing without a webhook secret.
        auth_cookie_secure: Set the `Secure` flag on auth cookies. Leave
            `False` for local http, and set `True` in any deployed environment.
        access_token_ttl_minutes: Lifetime of an access token. Short, because
            it is the credential sent with every request.
        refresh_token_ttl_days: Lifetime of a refresh token, which is also how
            long a user stays signed in without activity.
        message_encryption_keys: Fernet key(s) that encrypt stored chat content
            (SPEC.md §7), comma-separated, newest first. Required, with no
            default: a missing key must stop startup rather than silently store
            plaintext. To rotate, put a new key first and keep the old ones.
            Keep it out of the database and out of git.
        chat_history_limit: How many recent messages of a saved session are
            sent to the model as context. Bounds cost per turn until memory
            summarization (Epic 2) exists.
        memory_extraction_enabled: Learn facts about the user from saved
            conversations (S2.1.1). Turn off to stop sending exchanges to a
            model for extraction.
        memory_extraction_model_id: `ModelCatalogEntry.id` that extracts facts.
            `None` (the default) uses the model that just served the chat turn,
            so no new vendor sees the conversation and intimate text stays with
            the provider that already had it. Set a cheaper model to cut the
            per-turn cost (one extra short call; `product.md` §9 decision 4).
        memory_extraction_timeout_seconds: Give up on one extraction after
            this long. It runs in the background, so this bounds resources, not latency.
        memory_prompt_token_budget: Most (estimated) tokens of remembered facts
            put into the system prompt per turn (S2.1.3). A hard cost cap:
            `0` stops facts reaching the prompt without stopping extraction.
        episodic_prompt_token_budget: Most (estimated) tokens of earlier-session
            summaries put into the system prompt per turn (S2.2.2). A hard cost
            cap, separate from the facts budget; `0` turns recall off.
        age_verification_provider: Which age-verification vendor gates the 18+
            tier (S3.1.1). `none` (the default) fails closed: nobody can verify, so
            nobody reaches intimate mode or an uncensored model. `dev_stub` marks
            everyone verified instantly and exists only for local development.
            Real vendors are added in `services/age_verification/providers.py`.
        billing_provider: Which payment provider takes subscriptions (S4.1.2). `none` (the default) means billing
            is not set up: nobody can subscribe, and **paid-tier features are not gated** (so local development
            and an unlaunched app keep working). Any other value turns tier gating on. `dev_stub` activates
            instantly with no real payment: development only. Real processors are added in
            `services/billing/providers.py`.
        billing_webhook_secret: Shared secret that signs provider webhooks (HMAC-SHA256). A webhook without a
            valid signature is rejected; with no secret configured, every webhook is rejected.
        billing_descriptor: What appears on the customer's card statement and receipts. Must be recognisable:
            an unrecognised charge becomes a chargeback (`VISION.md` §4.1).
        plans: Paid plans by id (`companion`, `intimate`).
        frontend_base_url: Where the web app is served; links in emails (password reset) point here.
        site_dist_dir: The built web app (`frontend/dist` after `scripts/build_site.py`). When set, the backend answers
            `/shared/<token>` with the app and that character's preview tags, for link previews (S5.6); route that
            path to the backend. `None` (default) turns it off.
        email_verification_ttl_hours: How long an address-verification link works.
        email_verification_max_per_hour: Verification emails one account may be sent per hour.
        password_reset_ttl_minutes: How long a reset link works.
        password_reset_max_per_hour: Reset emails one account may be sent per hour (a mailbox must not be flooded).
        email_backend: How email (receipts) is sent. `console` (default) only writes to the log: nothing is delivered.
            `smtp` sends through `smtp_*`.
        smtp_host: SMTP server, for `email_backend=smtp`.
        smtp_port: SMTP port (587 for STARTTLS).
        smtp_username: SMTP login, if the server needs one.
        smtp_password: SMTP password.
        smtp_starttls: Upgrade the connection with STARTTLS.
        email_from: The From address on every email. Must be one the SMTP provider is allowed to send as.
        past_due_grace_days: How long a failed renewal keeps paid access before the subscription lapses.
        free_model_id: The text model guests and free users run on, chat and background work alike, whatever the
            client asks for. Must be in the catalog and not uncensored. `None` (development only) enforces nothing.
        free_daily_budget_usd: What guests and free users may cost together in any 24 hours. **[VALIDATE]**
        fair_use_enabled: Enforce per-tier usage limits (S4.2.2). Turn off only for local development.
        tier_limits: Per-tier limits (`TierLimits`). A user whose tier is not listed gets the `free` limits.
        fair_use_window_hours: Length of the rolling window the limits apply to.
        anonymous_chat_max_requests: Chat requests one anonymous client (by IP) may make per window. Anonymous
            chat uses the default model and cannot be attributed to a user, so it needs its own ceiling.
        anonymous_chat_window_seconds: Length of that window.
        session_summary_enabled: Summarize the older part of long saved
            conversations (S2.2.1) so the prompt stays the same size however
            long a session runs. Turn off to stop sending them for summarizing.
        session_summary_model_id: `ModelCatalogEntry.id` that summarizes.
            `None` uses the model that served the chat turn.
        session_summary_batch: Roughly how many messages each summary update
            absorbs; larger means fewer model calls but a longer stretch of
            verbatim history.
        cors_allow_origins: Origins allowed to call this API from a browser.
            Defaults to the local Vite dev server.
    """

    anthropic_api_key: str
    claude_model: str = "claude-opus-5"

    openrouter_api_key: str | None = None
    openai_api_key: str | None = None
    ollama_base_url: str | None = None

    default_model_id: str = "claude/claude-opus-5"
    intimate_mode_model_id: str = "openrouter/dolphin-mixtral-8x22b"
    adult_default_model_id: str | None = None
    #: **Development only** (S8.2): explicit images for verified adults without a checker of the finished picture.
    allow_unchecked_explicit_images: bool = False
    #: S8.4: the turn's model decides whether a message asks for a picture or video, and writes what it shows.
    #: `False` uses the word patterns only (tests do, so the suite never calls a model for it).
    media_intent_enabled: bool = True
    model_catalog: list[ModelCatalogEntry] = Field(default_factory=_default_catalog)

    automatic1111_base_url: str | None = None
    local_image_negative_prompt: str = (
        "text, caption, watermark, logo, signature, blurry, low quality, deformed, extra fingers, bad anatomy"
    )
    #: S8.5: the local server's model file (Draw Things: the name it shows), size and steps. `None` = the server's own.
    #: Whether pictures can be explicit at all is decided by this model: a base model draws lingerie for "naked".
    local_image_checkpoint: str | None = None
    local_image_width: int | None = None
    local_image_height: int | None = None
    local_image_steps: int | None = None
    #: S8.6: a speed add-on and the sampler/guidance it needs (DMD2: "LCM", 1, 4 steps). `None` = the server's own.
    local_image_lora: str | None = None
    local_image_lora_weight: float = 1.0
    local_image_sampler: str | None = None
    #: Above 1, or the negative prompt (youth terms included) is ignored: see `LocalImageOptions.guidance_scale`.
    local_image_guidance_scale: float | None = Field(default=None, gt=1)
    default_image_model_id: str = "automatic1111/sdxl"
    image_model_catalog: list[ImageCatalogEntry] = Field(default_factory=_default_image_catalog)

    comfyui_base_url: str | None = None
    comfyui_workflow_dir: Path = Path("workflows")
    comfyui_timeout_seconds: int = Field(default=900, gt=0)
    #: S8.7: one picture on ComfyUI (measured ~25-30 s with DMD2 on an M-series Mac).
    comfyui_image_timeout_seconds: int = Field(default=180, gt=0)
    #: S8.7: face crops of the shipped portraits, `<avatar_key>.jpg` (`scripts/make_face_crops.py`).
    companion_faces_dir: Path = Path("assets/faces")
    #: S8.11: count faces in a finished picture of her alone and make it again once if she appears twice.
    picture_check_enabled: bool = True
    #: OpenCV's YuNet face detector (MIT, from opencv/opencv_zoo, sha256 8f2383e4...52fa4).
    face_detector_model: Path = Path("assets/models/face_detection_yunet_2023mar.onnx")
    face_detector_min_score: float = Field(default=0.8, gt=0, lt=1)
    #: S8.20: compares the faces in a picture of her, so she is never shown twice even among other people.
    face_recognizer_model: Path = Path("assets/models/face_recognition_sface_2021dec.onnx")
    same_person_threshold: float = Field(default=0.42, gt=0, lt=1)  # measured: picture_check.py
    default_video_model_id: str = "comfyui/ltx-video"
    video_model_catalog: list[VideoCatalogEntry] = Field(default_factory=_default_video_catalog)

    database_url: str
    database_pool_size: int = Field(default=5, gt=0)
    database_max_overflow: int = Field(default=10, ge=0)
    database_pool_timeout_seconds: int = Field(default=30, gt=0)

    auth_rate_limit_max_requests: int = Field(default=5, gt=0)
    auth_rate_limit_window_seconds: int = Field(default=60, gt=0)

    google_client_id: str | None = None
    google_client_secret: SecretStr | None = None
    google_redirect_uri: str = "http://localhost:8000/api/auth/google/callback"
    app_env: Literal["development", "production"] = "development"
    auth_cookie_secure: bool = False
    access_token_ttl_minutes: int = Field(default=15, gt=0)
    refresh_token_ttl_days: int = Field(default=30, gt=0)

    message_encryption_keys: SecretStr
    chat_history_limit: int = Field(default=50, gt=0, le=200)
    memory_extraction_enabled: bool = True
    memory_extraction_model_id: str | None = None
    memory_extraction_timeout_seconds: int = Field(default=30, gt=0)
    memory_prompt_token_budget: int = Field(default=400, ge=0, le=4000)
    episodic_prompt_token_budget: int = Field(default=600, ge=0, le=4000)
    billing_provider: Literal["none", "dev_stub"] = "none"
    billing_webhook_secret: SecretStr | None = None
    billing_descriptor: str = Field(default="AICOMPANION*MEMBERSHIP", min_length=3, max_length=22)
    plans: dict[str, Plan] = Field(default_factory=_default_plans)
    past_due_grace_days: int = Field(default=3, ge=0, le=30)
    frontend_base_url: str = "http://localhost:5173"
    site_dist_dir: str | None = None
    email_verification_ttl_hours: int = Field(default=48, gt=0, le=720)
    email_verification_max_per_hour: int = Field(default=3, gt=0, le=20)
    password_reset_ttl_minutes: int = Field(default=60, gt=0, le=1440)
    password_reset_max_per_hour: int = Field(default=3, gt=0, le=20)
    email_backend: Literal["console", "smtp"] = "console"
    smtp_host: str = "localhost"
    smtp_port: int = Field(default=587, gt=0, le=65535)
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    smtp_starttls: bool = True
    email_from: str = "AI Companion <receipts@localhost>"
    fair_use_enabled: bool = True
    free_model_id: str | None = None
    free_daily_budget_usd: float | None = Field(default=10.0, ge=0)
    tier_limits: dict[str, TierLimits] = Field(default_factory=_default_tier_limits)
    fair_use_window_hours: int = Field(default=24, gt=0, le=168)
    anonymous_chat_max_requests: int = Field(default=20, gt=0)
    anonymous_chat_window_seconds: int = Field(default=3600, gt=0)
    age_verification_provider: Literal["none", "dev_stub"] = "none"
    session_summary_enabled: bool = True
    session_summary_model_id: str | None = None
    session_summary_batch: int = Field(default=20, ge=1, le=200)

    cors_allow_origins: list[str] = ["http://localhost:5173"]

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")

    @model_validator(mode="after")
    def _free_model_is_usable(self) -> "Settings":
        """Free chat must never be the way into an uncensored model, nor point at one that does not exist."""
        if self.free_model_id is not None:
            entry = next((e for e in self.model_catalog if e.id == self.free_model_id), None)
            if entry is None:
                raise ValueError(f"FREE_MODEL_ID {self.free_model_id!r} is not in the model catalog")
            if entry.uncensored:
                raise ValueError(f"FREE_MODEL_ID {self.free_model_id!r} is uncensored; free chat must not be")
        return self

    @model_validator(mode="after")
    def _production_is_safe(self) -> "Settings":
        """Fail fast: a production server must not start with a development shortcut still switched on."""
        if self.app_env != "production":
            return self
        problems = []
        if not self.auth_cookie_secure:
            problems.append("AUTH_COOKIE_SECURE must be true (cookies must only travel over HTTPS)")
        if self.age_verification_provider == "dev_stub":
            problems.append("AGE_VERIFICATION_PROVIDER=dev_stub approves everyone: it is not age verification")
        if self.allow_unchecked_explicit_images:
            problems.append("ALLOW_UNCHECKED_EXPLICIT_IMAGES shows explicit images nobody has checked for apparent age")
        if self.billing_provider == "dev_stub":
            problems.append("BILLING_PROVIDER=dev_stub gives away paid plans")
        if self.billing_provider != "none" and (self.billing_webhook_secret is None or not self.billing_webhook_secret.get_secret_value()):
            problems.append("BILLING_WEBHOOK_SECRET is required once billing is on (webhooks must be signed)")
        if self.email_backend == "console":
            problems.append("EMAIL_BACKEND=console delivers nothing: receipts and password resets would silently vanish")
        if self.free_model_id is None:
            problems.append("FREE_MODEL_ID is required: without it every visitor runs on the default model")
        if self.free_daily_budget_usd is None or not self.fair_use_enabled:
            problems.append("FREE_DAILY_BUDGET_USD and FAIR_USE_ENABLED must be on: they bound what free use can cost")
        insecure = [o for o in [*self.cors_allow_origins, self.frontend_base_url] if not o.startswith("https://")]
        if insecure:
            problems.append(f"origins must be https:// in production (got {insecure})")
        if problems:
            raise ValueError("Unsafe production configuration:\n- " + "\n- ".join(problems))
        return self

    @field_validator("message_encryption_keys")
    @classmethod
    def _require_valid_fernet_keys(cls, value: SecretStr) -> SecretStr:
        """Reject an unusable encryption key at startup, not on the first message.

        Args:
            value: The configured comma-separated keys.

        Returns:
            The keys unchanged.

        Raises:
            ValueError: No keys, or one is not a valid Fernet key.
        """
        # Imported here: config is imported everywhere and must stay light.
        from src.repositories.encryption import FernetCipher

        FernetCipher(split_keys(value))
        return value

    @field_validator("database_url")
    @classmethod
    def _require_async_driver(cls, value: str) -> str:
        """Reject a database URL the async engine cannot use.

        A `postgresql://` URL is the easy mistake — it is what every tool
        prints — and it fails deep inside the driver on the first query. Catch
        it at construction, where the message can say what to do.

        Args:
            value: The configured URL.

        Returns:
            The URL unchanged.

        Raises:
            ValueError: The URL is empty or not a `postgresql+asyncpg://` URL.
        """
        if not value.strip():
            raise ValueError("DATABASE_URL is empty")
        if value.startswith("postgresql+asyncpg://"):
            return value
        if value.startswith(("postgresql://", "postgres://")):
            raise ValueError(
                "DATABASE_URL must use the async driver: change the scheme to "
                "'postgresql+asyncpg://' (got "
                f"'{value.split('://', 1)[0]}://')"
            )
        raise ValueError(
            "DATABASE_URL must be a Postgres URL starting with 'postgresql+asyncpg://' "
            f"(got '{value[:30]}')"
        )

    def _has_credentials(self, provider_id: ProviderId) -> bool:
        """Whether the given provider has what it needs to be called."""
        if provider_id == ProviderId.CLAUDE:
            return bool(self.anthropic_api_key)
        if provider_id == ProviderId.OPENROUTER:
            return bool(self.openrouter_api_key)
        if provider_id == ProviderId.OPENAI:
            return bool(self.openai_api_key)
        if provider_id == ProviderId.OLLAMA:
            return bool(self.ollama_base_url)
        return False

    def enabled_catalog(self) -> list[ModelCatalogEntry]:
        """Catalog entries that are both `enabled` and actually callable.

        Filters out entries whose provider has no configured credentials, so
        the API/frontend never offer a model that would fail on first use.
        """
        return [
            entry
            for entry in self.model_catalog
            if entry.enabled and self._has_credentials(entry.provider_id)
        ]

    def catalog_entry(self, model_id: str) -> ModelCatalogEntry:
        """Look up an enabled catalog entry by id.

        Args:
            model_id: A `ModelCatalogEntry.id`.

        Returns:
            The matching entry.

        Raises:
            ProviderConfigError: No enabled entry has this id.
        """
        for entry in self.enabled_catalog():
            if entry.id == model_id:
                return entry
        raise ProviderConfigError(f"Unknown or disabled model_id: {model_id!r}")

    def _has_image_credentials(self, provider_id: ImageProviderId) -> bool:
        """Whether the given image provider has what it needs to be called."""
        if provider_id == ImageProviderId.POLLINATIONS:
            return True
        if provider_id == ImageProviderId.AUTOMATIC1111:
            return bool(self.automatic1111_base_url)
        if provider_id == ImageProviderId.OPENAI:
            return bool(self.openai_api_key)
        if provider_id == ImageProviderId.COMFYUI:
            return bool(self.comfyui_base_url)
        return False

    def enabled_image_catalog(self) -> list[ImageCatalogEntry]:
        """Image catalog entries that are both `enabled` and actually callable."""
        return [
            entry
            for entry in self.image_model_catalog
            if entry.enabled and self._has_image_credentials(entry.provider_id)
        ]

    def image_catalog_entry(self, model_id: str) -> ImageCatalogEntry:
        """Look up an enabled image catalog entry by id.

        Args:
            model_id: An `ImageCatalogEntry.id`.

        Returns:
            The matching entry.

        Raises:
            ProviderConfigError: No enabled entry has this id.
        """
        for entry in self.enabled_image_catalog():
            if entry.id == model_id:
                return entry
        raise ProviderConfigError(f"Unknown or disabled image model_id: {model_id!r}")

    def _has_video_credentials(self, provider_id: VideoProviderId) -> bool:
        """Whether the given video provider has what it needs to be called."""
        if provider_id == VideoProviderId.COMFYUI:
            return bool(self.comfyui_base_url)
        if provider_id == VideoProviderId.OPENAI:
            return bool(self.openai_api_key)
        return False

    def enabled_video_catalog(self) -> list[VideoCatalogEntry]:
        """Video catalog entries that are both `enabled` and actually callable."""
        return [
            entry
            for entry in self.video_model_catalog
            if entry.enabled and self._has_video_credentials(entry.provider_id)
        ]

    def video_catalog_entry(self, model_id: str) -> VideoCatalogEntry:
        """Look up an enabled video catalog entry by id.

        Args:
            model_id: A `VideoCatalogEntry.id`.

        Returns:
            The matching entry.

        Raises:
            ProviderConfigError: No enabled entry has this id.
        """
        for entry in self.enabled_video_catalog():
            if entry.id == model_id:
                return entry
        raise ProviderConfigError(f"Unknown or disabled video model_id: {model_id!r}")


@lru_cache
def get_settings() -> Settings:
    """Return the process-wide `Settings` instance, constructed once and cached."""
    return Settings()
