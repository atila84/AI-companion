"""The prerendered public pages (S5.1): content and tags before any JavaScript, nothing private indexed."""

import re

import pytest

from src.services.safety.disclosures import AI_NOTICE
from src.services.site.build import published_texts
from src.services.site.markdown import markdown_to_html
from src.services.site.pages import (
    PRIVATE_PREFIXES,
    SiteBuildError,
    SiteCharacter,
    app_shell,
    brand_of,
    build_pages,
    output_path,
    render_page,
    robots_txt,
    sitemap_xml,
)
from src.services.site.sources import CRISIS_PROTOCOL_FILE

BASE = "https://example.com"
TEMPLATE = """<!doctype html>
<html lang="en">
  <head>
    <meta charset="UTF-8" />
    <title>Ember</title>
    <script type="module" crossorigin src="/assets/index-abc123.js"></script>
  </head>
  <body>
    <div id="root"></div>
  </body>
</html>
"""
MARA = SiteCharacter(slug="mara", name="Mara", age=31, tagline="Night-shift radio host.", backstory="Plays records.",
                     personality="Curious.", greeting="You're up late too.", avatar_key="mara")


def pages(*characters: SiteCharacter):
    return build_pages("Ember", list(characters) or [MARA], published_texts())


def page(path: str, *characters: SiteCharacter):
    return next(p for p in pages(*characters) if p.path == path)


# --- markdown ---------------------------------------------------------------------------


def test_markdown_renders_the_subset_our_texts_use() -> None:
    out = markdown_to_html("# Title\n\nA **bold** and *quiet* line.\n\n## Part\n\n- one\n- two\n\n| a | b |\n|---|---|\n| 1 | *x* |\n")
    assert out == (
        "<h1>Title</h1>\n<p>A <strong>bold</strong> and <em>quiet</em> line.</p>\n<h2>Part</h2>\n"
        "<ul><li>one</li><li>two</li></ul>\n"
        '<table class="protocol-table"><thead><tr><th>a</th><th>b</th></tr></thead><tbody><tr><td>1</td><td><em>x</em></td></tr></tbody></table>'
    )


def test_markdown_never_lets_text_become_html() -> None:
    out = markdown_to_html('<script>alert(1)</script> & **<b>x</b>**\n- <img src=x onerror=alert(1)>')
    assert "<script>" not in out and "<img" not in out and "<b>" not in out
    assert "&lt;script&gt;" in out and "&amp;" in out


# --- pages --------------------------------------------------------------------------------


def test_every_public_page_is_built_and_nothing_private() -> None:
    paths = [p.path for p in pages(MARA, MARA.model_copy(update={"slug": "nora", "name": "Nora", "avatar_key": "nora"}))]
    assert paths == ["/", "/meet/mara", "/meet/nora", "/safety", "/legal"]
    assert not any(path.startswith(prefix) for path in paths for prefix in PRIVATE_PREFIXES)


def test_a_character_page_has_its_own_content_and_tags_before_any_javascript() -> None:
    """AC (S5.1)."""
    html = render_page(TEMPLATE, page("/meet/mara"), BASE)
    assert "<title>Mara: Night-shift radio host. | Ember</title>" in html
    assert '<link rel="canonical" href="https://example.com/meet/mara">' in html
    assert '<meta property="og:image" content="https://example.com/portraits/mara.jpg">' in html
    assert '<meta name="description" content="Night-shift radio host. Plays records.">' in html
    root = html.split('<div id="root">', 1)[1]
    assert "<h1>Mara</h1>" in root and "You&#x27;re up late too." in root and 'href="/try/mara"' in root
    assert '<script type="module" crossorigin src="/assets/index-abc123.js"></script>' in html, "the app still loads"
    assert "noindex" not in html


def test_every_page_carries_the_ai_notice_and_the_way_to_safety() -> None:
    for p in pages():
        assert AI_NOTICE in p.body_html and 'href="/safety"' in p.body_html, p.path


def test_character_text_is_escaped_everywhere() -> None:
    evil = MARA.model_copy(update={"name": '"><script>alert(1)</script>', "tagline": "<img src=x>", "greeting": "</p><script>"})
    for p in pages(evil):
        html = render_page(TEMPLATE, p, BASE)
        assert html.count("<script") == 1, p.path  # only the app's own bundle
        assert "<img src=x>" not in html


def test_long_descriptions_are_cut_at_a_word() -> None:
    long = MARA.model_copy(update={"tagline": "", "backstory": "word " * 100})
    description = page("/meet/mara", long).description
    assert len(description) <= 160 and description.endswith("word…")


def test_the_crisis_protocol_page_gives_the_resources_from_the_same_file() -> None:
    """AC (S5.1): the published protocol is the one the app serves, resources included."""
    html = page("/safety").body_html
    resources = [line[2:] for line in CRISIS_PROTOCOL_FILE.read_text(encoding="utf-8").splitlines() if line.startswith("- ")]
    assert resources and "988" in html
    for line in resources:
        assert markdown_to_html(f"- {line}").removeprefix("<ul><li>").removesuffix("</li></ul>") in html, line


# --- shell, sitemap, robots ----------------------------------------------------------------


def test_the_fallback_shell_is_noindex_and_a_filled_template_is_refused() -> None:
    """AC (S5.1): every page that is not prerendered is `noindex`."""
    assert '<meta name="robots" content="noindex">' in app_shell(TEMPLATE)
    assert brand_of(TEMPLATE) == "Ember"
    with pytest.raises(SiteBuildError, match="npm run build"):
        brand_of(render_page(TEMPLATE, page("/"), BASE))
    with pytest.raises(SiteBuildError):
        app_shell("<html><title>Ember</title><body></body></html>")


def test_the_sitemap_lists_exactly_the_public_pages_and_robots_keeps_crawlers_out_of_the_rest() -> None:
    """AC (S5.1): no private route is in the sitemap."""
    built = pages()
    locs = re.findall(r"<loc>([^<]+)</loc>", sitemap_xml(built, BASE + "/"))
    assert locs == [f"{BASE}{p.path}" for p in built]
    robots = robots_txt(BASE)
    for prefix in ("/api/", "/chat", "/shared/", "/account", "/try/"):
        assert f"Disallow: {prefix}\n" in robots
    assert robots.endswith(f"Sitemap: {BASE}/sitemap.xml\n")
    assert "Disallow: /meet" not in robots and "Disallow: /safety" not in robots


@pytest.mark.parametrize(("path", "file"), [("/", "index.html"), ("/meet/mara", "meet/mara/index.html"), ("/safety", "safety/index.html")])
def test_pages_are_written_where_a_web_server_finds_them(path: str, file: str) -> None:
    assert output_path(path) == file


def test_each_page_has_exactly_one_main_heading() -> None:
    for p in pages():
        assert p.body_html.count("<h1>") == 1, p.path
