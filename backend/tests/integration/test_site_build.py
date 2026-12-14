"""Building the prerendered site from the real seeded starters (S5.1)."""

from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.repositories.companion_repository import PersonaRepository
from src.services.site.build import build_site
from src.services.site.pages import SiteBuildError

SHELL = '<!doctype html><html><head><title>Ember</title><script type="module" src="/assets/app.js"></script></head><body><div id="root"></div></body></html>'
BASE = "https://example.com"


@pytest.fixture
async def starters(db_session: AsyncSession) -> list[tuple[str, str]]:
    rows = (await db_session.execute(text("SELECT slug, avatar_key FROM personas WHERE user_id IS NULL AND avatar_key <> '' ORDER BY name"))).all()
    if not rows:
        pytest.skip("starter personas missing: run `alembic upgrade head`")
    return [(slug, key) for slug, key in rows]


def fresh_dist(root: Path, avatar_keys: list[str]) -> Path:
    (root / "portraits").mkdir(parents=True)
    (root / "index.html").write_text(SHELL, encoding="utf-8")
    for key in avatar_keys:
        (root / "portraits" / f"{key}.jpg").write_bytes(b"jpg")
    return root


async def test_the_site_is_built_from_the_starters_people_can_meet(db_session: AsyncSession, starters, tmp_path: Path) -> None:
    dist = fresh_dist(tmp_path / "dist", [key for _, key in starters])
    pages = await build_site(dist, PersonaRepository(db_session), BASE)

    assert [p.path for p in pages] == ["/", *(f"/meet/{slug}" for slug, _ in starters), "/safety", "/legal"]
    for slug, _ in starters:
        html = (dist / "meet" / slug / "index.html").read_text(encoding="utf-8")
        assert f'<link rel="canonical" href="{BASE}/meet/{slug}">' in html and '<script type="module" src="/assets/app.js">' in html
    home = (dist / "index.html").read_text(encoding="utf-8")
    assert all(f'href="/meet/{slug}"' in home for slug, _ in starters)
    assert "988" in (dist / "safety" / "index.html").read_text(encoding="utf-8")
    assert 'content="noindex"' in (dist / "app.html").read_text(encoding="utf-8")
    assert (dist / "sitemap.xml").read_text(encoding="utf-8").count("<loc>") == len(pages)
    assert "Sitemap: https://example.com/sitemap.xml" in (dist / "robots.txt").read_text(encoding="utf-8")

    with pytest.raises(SiteBuildError, match="npm run build"):
        await build_site(dist, PersonaRepository(db_session), BASE)  # index.html is a filled page now, not the shell


async def test_a_missing_portrait_or_build_stops_the_site_build(db_session: AsyncSession, starters, tmp_path: Path) -> None:
    with pytest.raises(SiteBuildError, match="npm run build"):
        await build_site(tmp_path / "nothing", PersonaRepository(db_session), BASE)
    dist = fresh_dist(tmp_path / "dist", [key for _, key in starters][1:])
    with pytest.raises(SiteBuildError, match=starters[0][0]):
        await build_site(dist, PersonaRepository(db_session), BASE)
    assert not (dist / "app.html").exists(), "nothing is written when the build cannot be complete"
