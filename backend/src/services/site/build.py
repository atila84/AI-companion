"""Write the prerendered public pages into a built frontend (S5.1). Run through `scripts/build_site.py`."""

from pathlib import Path

from src.repositories.companion_repository import PersonaRepository
from src.services.safety.disclosures import AI_NOTICE, SUITABILITY_NOTICE
from src.services.site.pages import (
    APP_SHELL,
    SiteBuildError,
    SiteCharacter,
    SitePage,
    SiteTexts,
    app_shell,
    brand_of,
    build_pages,
    output_path,
    render_page,
    robots_txt,
    sitemap_xml,
)
from src.services.site.sources import CRISIS_PROTOCOL_FILE, DISCLOSURES_FILE, PRIVACY_FILE, TERMS_FILE


def published_texts() -> SiteTexts:
    """The published texts, read from the same files and constants the API serves."""
    return SiteTexts(
        ai_notice=AI_NOTICE,
        suitability_notice=SUITABILITY_NOTICE,
        disclosures_markdown=DISCLOSURES_FILE.read_text(encoding="utf-8"),
        crisis_protocol_markdown=CRISIS_PROTOCOL_FILE.read_text(encoding="utf-8"),
        terms_markdown=TERMS_FILE.read_text(encoding="utf-8"),
        privacy_markdown=PRIVACY_FILE.read_text(encoding="utf-8"),
    )


async def public_characters(personas: PersonaRepository) -> list[SiteCharacter]:
    """The starters with a face, as the gallery lists them."""
    return [
        SiteCharacter(
            slug=p.slug, name=p.name, age=p.age, tagline=p.tagline, backstory=p.backstory,
            personality=p.personality, greeting=p.greeting, avatar_key=p.avatar_key,
        )
        for p in await personas.list_starters()
        if p.slug and p.avatar_key
    ]


async def build_site(dist: Path, personas: PersonaRepository, base_url: str) -> list[SitePage]:
    """Prerender every public page into `dist`, plus `app.html`, `sitemap.xml` and `robots.txt`.

    Args:
        dist: The output of `npm run build`; its `index.html` must be the untouched app shell.
        personas: Where the starters are read from.
        base_url: Where the site is served, for canonical and preview URLs.

    Returns:
        The pages written.

    Raises:
        SiteBuildError: `dist` is not a fresh build, or a character's portrait is missing.
    """
    template_file = dist / "index.html"
    if not template_file.is_file():
        raise SiteBuildError(f"{template_file} not found: run `npm run build` in frontend/ first.")
    template = template_file.read_text(encoding="utf-8")
    brand = brand_of(template)  # refuses a template this script already filled in
    characters = await public_characters(personas)
    missing = [c.slug for c in characters if not (dist / "portraits" / f"{c.avatar_key}.jpg").is_file()]
    if missing:
        raise SiteBuildError(f"Portraits missing from {dist / 'portraits'} for: {', '.join(missing)}")

    pages = build_pages(brand, characters, published_texts())
    (dist / APP_SHELL).write_text(app_shell(template), encoding="utf-8")
    for page in pages:
        target = dist / output_path(page.path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(render_page(template, page, base_url), encoding="utf-8")
    (dist / "sitemap.xml").write_text(sitemap_xml(pages, base_url), encoding="utf-8")
    (dist / "robots.txt").write_text(robots_txt(base_url), encoding="utf-8")
    return pages
