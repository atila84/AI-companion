"""Link previews for shared characters (S5.6).

A shared link pasted into Discord, Reddit or a messenger is unfurled from the HTML tags of the page, and the app's
page is the same empty shell for every link. When `SITE_DIST_DIR` is set and the web server sends `/shared/` here,
this answers with `app.html` (still `noindex`) carrying that character's title, description and portrait. A dead link
gets the plain shell with a 404, so the app shows "not found" and nothing tells a dead link from one that never was.
Nothing is counted: the app counts the view when a person opens the page.
"""

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import HTMLResponse

from src.api.deps import get_persona_service
from src.config import Settings, get_settings
from src.services.persona_service import PersonaNotFoundError, PersonaService
from src.services.site.pages import APP_SHELL, shared_preview

router = APIRouter(tags=["site"])

_NO_CACHE = {"Cache-Control": "no-cache"}  # unsharing must take effect on the next unfurl


@router.get("/shared/{token}", response_class=HTMLResponse, include_in_schema=False)
@router.get("/shared/{token}/try", response_class=HTMLResponse, include_in_schema=False)
async def shared_link(
    token: str, settings: Settings = Depends(get_settings), service: PersonaService = Depends(get_persona_service)
) -> HTMLResponse:
    """The app, with a shared character's preview tags when the link works."""
    if settings.site_dist_dir is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not Found")
    shell = (Path(settings.site_dist_dir) / APP_SHELL).read_text(encoding="utf-8")  # missing = misconfigured: fail loudly
    try:
        character = await service.get_shared(token)
    except PersonaNotFoundError:
        return HTMLResponse(shell, status_code=status.HTTP_404_NOT_FOUND, headers=_NO_CACHE)
    about = " ".join(t for t in (character.backstory, character.personality) if t)
    url = f"{settings.frontend_base_url.rstrip('/')}/shared/{token}"
    page = shared_preview(shell, character.name, about, character.avatar_key, url, settings.frontend_base_url)
    return HTMLResponse(page, headers=_NO_CACHE)
