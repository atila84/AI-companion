#!/usr/bin/env python3
"""Prerender the public pages into the built frontend (S5.1). Run after every `npm run build`.

Usage, from `backend/` with the virtualenv active (reads the starters from DATABASE_URL):

    PYTHONPATH=. python ../scripts/build_site.py [path/to/frontend/dist]

Writes `index.html` (home), `meet/<slug>/index.html`, `safety/index.html`, `legal/index.html`, `app.html` (the
`noindex` fallback for every other route), `sitemap.xml` and `robots.txt`. URLs use FRONTEND_BASE_URL. It refuses a
`dist` it has already filled in: build the frontend again first. See OPERATIONS.md for the web server rule.
"""

import asyncio
import sys
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession

from src.config import get_settings
from src.db import build_engine
from src.repositories.companion_repository import PersonaRepository
from src.services.site.build import build_site
from src.services.site.pages import SiteBuildError

_DEFAULT_DIST = Path(__file__).resolve().parent.parent / "frontend" / "dist"


async def main(dist: Path) -> None:
    """Build the site and say what was written."""
    settings = get_settings()
    engine = build_engine(settings)
    try:
        async with AsyncSession(engine) as session:
            pages = await build_site(dist, PersonaRepository(session), settings.frontend_base_url)
    finally:
        await engine.dispose()
    print(f"Prerendered {len(pages)} pages into {dist} for {settings.frontend_base_url}:")
    for page in pages:
        print(f"  {page.path}")


if __name__ == "__main__":
    if len(sys.argv) > 2:
        sys.exit(__doc__)
    try:
        asyncio.run(main(Path(sys.argv[1]) if len(sys.argv) == 2 else _DEFAULT_DIST))
    except SiteBuildError as exc:
        sys.exit(f"build_site: {exc}")
