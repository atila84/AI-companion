"""Model catalog API routes."""

from fastapi import APIRouter, Depends

from src.api.deps import (
    get_age_verification_service,
    get_entitlements,
    get_free_tier_policy,
    get_optional_user,
)
from src.config import ImageCatalogEntry, ModelCatalogEntry, Settings, VideoCatalogEntry, get_settings
from src.models.auth import UserPublic
from src.models.chat import ModelDefaults
from src.personas.base import PersonaConfig
from src.services.age_verification.service import AgeVerificationService
from src.services.billing.entitlements import Entitlements
from src.services.provider_router import default_model_id
from src.services.usage.free_tier import FreeTierPolicy
from src.services.ollama_inventory import filter_to_installed

router = APIRouter(prefix="/api/models", tags=["models"])


@router.get("")
async def list_models(settings: Settings = Depends(get_settings)) -> list[ModelCatalogEntry]:
    """List the models currently selectable via `ChatRequest.model_id`.

    Only returns catalog entries whose provider has configured credentials,
    and, for Ollama, whose model is actually installed — the frontend never
    offers a model that would fail on first use.

    Args:
        settings: Injected application settings.

    Returns:
        The enabled model catalog.
    """
    return await filter_to_installed(settings.enabled_catalog(), settings.ollama_base_url)


@router.get("/images")
async def list_image_models(settings: Settings = Depends(get_settings)) -> list[ImageCatalogEntry]:
    """List the models available for auto-detected image generation.

    Informational only — there is no per-request way to choose one of these
    yet (see `services/image_router.py::ImageProviderResolver`, which always
    resolves to `Settings.default_image_model_id`). Exposed so the frontend
    can show the user what's available.

    Args:
        settings: Injected application settings.

    Returns:
        The enabled image-generation catalog.
    """
    return settings.enabled_image_catalog()


@router.get("/videos")
async def list_video_models(settings: Settings = Depends(get_settings)) -> list[VideoCatalogEntry]:
    """List the models available for auto-detected video generation.

    Informational only — same caveat as `list_image_models`: there is no
    per-request way to choose one of these yet.

    Args:
        settings: Injected application settings.

    Returns:
        The enabled video-generation catalog.
    """
    return settings.enabled_video_catalog()


@router.get("/defaults")
async def model_defaults(
    settings: Settings = Depends(get_settings),
    user: UserPublic | None = Depends(get_optional_user),
    age: AgeVerificationService = Depends(get_age_verification_service),
    entitlements: Entitlements = Depends(get_entitlements),
    free_tier: FreeTierPolicy = Depends(get_free_tier_policy),
) -> ModelDefaults:
    """Say what "Default" means for this person (S8.3), with the same rules the chat route applies.

    Args:
        settings: The routing defaults (text, image, video).
        user: The signed-in user, if any.
        age: Answers whether the user is a verified adult.
        entitlements: Whether their tier includes the 18+ tier.
        free_tier: Free use may be moved to the free model (S7.9).

    Returns:
        The default text, image and video model, and whether 18+ models are open to them.
    """
    tier = user.tier if user else None
    adult = (
        user is not None
        and await age.is_verified(user.id)
        and entitlements.permits(user.tier, "uncensored")
    )
    text = default_model_id(settings, PersonaConfig(), adult=adult)
    return ModelDefaults(
        model_id=free_tier.model_for(tier, text) or text,
        image_model_id=settings.default_image_model_id,
        video_model_id=settings.default_video_model_id,
        adult=adult,
    )
