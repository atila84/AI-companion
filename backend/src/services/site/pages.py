"""Build the prerendered public pages (S5.1). Pure: no files, no database; `scripts/build_site.py` does the I/O.

The app is a single-page app, so the HTML a server sends is an empty `<div id="root">`. Search engines and link
previews read that HTML, so each public page is written out with its own content and tags inside the same shell; the
app replaces the content when it loads (`createRoot` renders over it). Every other route gets `app.html`, the shell
marked `noindex`, so a chat, an account page or a shared link is never indexed.
"""

import html
import re
from typing import Final
from xml.sax.saxutils import escape as xml_escape

from pydantic import BaseModel, Field

from src.services.site.markdown import markdown_to_html

#: The fallback page for every route that is not prerendered; marked `noindex`.
APP_SHELL: Final[str] = "app.html"
_ROOT: Final[str] = '<div id="root"></div>'
_TITLE = re.compile(r"<title>([^<]*)</title>")
_DESCRIPTION_MAX: Final[int] = 160
#: Never crawled: signed-in pages, chats, guest chats, shared links (private by design) and the API.
PRIVATE_PREFIXES: Final[tuple[str, ...]] = (
    "/api/", "/chat", "/chats", "/companion/", "/memory/", "/account", "/billing", "/you", "/create", "/try/", "/shared/",
    "/sign-in", "/join",
)


class SiteBuildError(Exception):
    """Raised when the site cannot be built correctly; the message says what to fix."""


class SiteCharacter(BaseModel):
    """A starter as the public pages show it. Never `appearance` or anything that reaches a prompt."""

    slug: str = Field(pattern=r"^[a-z0-9-]+$", description="Stable key; the page is `/meet/<slug>`.")
    name: str
    age: int | None = Field(default=None, ge=21)
    tagline: str = ""
    backstory: str = ""
    personality: str = ""
    greeting: str = ""
    avatar_key: str = Field(pattern=r"^[a-z]+$", description="Names `portraits/<key>.jpg`; only characters with a face.")


class SiteTexts(BaseModel):
    """The published texts, from the same files and constants the API serves."""

    ai_notice: str
    suitability_notice: str
    disclosures_markdown: str
    crisis_protocol_markdown: str
    terms_markdown: str
    privacy_markdown: str


class SitePage(BaseModel):
    """One prerendered page."""

    path: str = Field(pattern=r"^/[a-z0-9/-]*$", description="The URL path, e.g. `/meet/mara`.")
    title: str
    description: str = Field(max_length=_DESCRIPTION_MAX)
    image: str | None = Field(default=None, description="A path under the site for link previews.")
    body_html: str


def brand_of(template: str) -> str:
    """The product name, taken from the built app's `<title>` so it is defined once (`frontend/index.html`).

    Raises:
        SiteBuildError: The template is not the untouched app shell.
    """
    match = _TITLE.search(template)
    if template.count(_ROOT) != 1 or match is None or not match.group(1).strip():
        raise SiteBuildError(
            "The template is not the app shell from `npm run build` (it needs one empty <div id=\"root\"></div> and a "
            "<title>). Rebuild the frontend before building the site."
        )
    return match.group(1).strip()


def _short(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= _DESCRIPTION_MAX else text[: _DESCRIPTION_MAX - 1].rsplit(" ", 1)[0] + "…"


def _e(text: str) -> str:
    return html.escape(text, quote=True)


def _frame(texts: SiteTexts, content: str) -> str:
    """What every page carries: the AI notice first, and the way to safety and legal pages."""
    return (
        f'<div class="site-static"><p class="notice">{_e(texts.ai_notice)} '
        '<a href="/safety">About and safety</a> · <a href="/legal">Terms &amp; Privacy</a></p>'
        f'<main class="page">{content}</main></div>'
    )


def _portrait(character: SiteCharacter, alt: bool) -> str:
    label = f"Portrait of {character.name}" if alt else ""
    return f'<img src="/portraits/{character.avatar_key}.jpg" alt="{_e(label)}" width="320" height="400" loading="lazy">'


def build_pages(brand: str, characters: list[SiteCharacter], texts: SiteTexts) -> list[SitePage]:
    """Every public page: home, one per character, safety and legal.

    Args:
        brand: The product name.
        characters: The starters with a face, in the order they should be listed.
        texts: The published texts.
    """
    cards = "".join(
        f'<li><a href="/meet/{c.slug}">{_portrait(c, alt=False)}<strong>{_e(c.name)}</strong>'
        f'{f", {c.age}" if c.age else ""}<span> {_e(c.tagline)}</span></a></li>'
        for c in characters
    )
    home = SitePage(
        path="/",
        title=f"{brand}: AI companions who remember you",
        description=_short(
            "Talk to fictional AI characters any time. They remember what matters to you, and you can see, edit or "
            "delete everything they remember. Free to start."
        ),
        image=f"/portraits/{characters[0].avatar_key}.jpg" if characters else None,
        body_html=_frame(
            texts,
            f"<h1>{_e(brand)}: AI companions who remember you</h1>"
            "<p>Fictional characters to talk to whenever you like. They remember what matters to you, and you can see, "
            "edit or delete everything they remember. Free to start, no card needed.</p>"
            f'<h2>Meet someone</h2><ul class="site-characters">{cards}</ul>'
            f"<p>{_e(texts.suitability_notice)}</p>",
        ),
    )
    people = [
        SitePage(
            path=f"/meet/{c.slug}",
            title=f"{c.name}: {c.tagline} | {brand}" if c.tagline else f"{c.name} | {brand}",
            description=_short(f"{c.tagline} {c.backstory}".strip() or f"Talk to {c.name}, an AI character on {brand}."),
            image=f"/portraits/{c.avatar_key}.jpg",
            body_html=_frame(
                texts,
                f'<p><a href="/">All characters</a></p><div class="profile">{_portrait(c, alt=True)}<div class="stack">'
                f"<h1>{_e(c.name)}</h1>"
                f'<p class="muted">{f"{c.age}. " if c.age else ""}A fictional character, played by an AI.</p>'
                + "".join(f"<p>{_e(t)}</p>" for t in (c.tagline, c.backstory, c.personality) if t)
                + (f'<p class="quote">“{_e(c.greeting)}”</p>' if c.greeting else "")
                + f'<p><a class="button button--primary" href="/try/{c.slug}">Talk to {_e(c.name)}</a></p></div></div>',
            ),
        )
        for c in characters
    ]
    safety = SitePage(
        path="/safety",
        title=f"About {brand} and how we keep people safe",
        description=_short(
            "What to expect from an AI companion, who it is for, and our published crisis support protocol: what happens "
            "if you tell it you are thinking about suicide or self-harm."
        ),
        body_html=_frame(
            texts,
            markdown_to_html(texts.disclosures_markdown) + markdown_to_html(texts.crisis_protocol_markdown, title_level=2),
        ),
    )
    legal = SitePage(
        path="/legal",
        title=f"Terms of Service and Privacy Policy | {brand}",
        description=_short(f"The terms for using {brand}, and what we store, why, and how you control it."),
        body_html=_frame(
            texts, markdown_to_html(texts.terms_markdown) + markdown_to_html(texts.privacy_markdown, title_level=2)
        ),
    )
    return [home, *people, safety, legal]


def render_page(template: str, page: SitePage, base_url: str) -> str:
    """Put one page into the app shell: its title, description, canonical URL, preview tags and content.

    Args:
        template: The untouched shell from `npm run build`.
        page: The page.
        base_url: Where the site is served, e.g. `https://example.com` (no trailing slash needed).

    Raises:
        SiteBuildError: The template is not the untouched shell.
    """
    out = _with_tags(template, page.title, page.description, page.image, base_url.rstrip("/") + page.path, base_url)
    return out.replace(_ROOT, f'<div id="root">{page.body_html}</div>', 1)


def _with_tags(template: str, title: str, description: str, image: str | None, url: str, base_url: str) -> str:
    """The shell with a page's title, description, canonical URL and preview tags."""
    brand = brand_of(template)
    tags = [
        f'<meta name="description" content="{_e(description)}">',
        f'<link rel="canonical" href="{_e(url)}">',
        f'<meta property="og:site_name" content="{_e(brand)}">',
        f'<meta property="og:type" content="website">',
        f'<meta property="og:title" content="{_e(title)}">',
        f'<meta property="og:description" content="{_e(description)}">',
        f'<meta property="og:url" content="{_e(url)}">',
    ]
    if image:
        tags += [
            f'<meta property="og:image" content="{_e(base_url.rstrip("/") + image)}">',
            '<meta name="twitter:card" content="summary_large_image">',
        ]
    else:
        tags.append('<meta name="twitter:card" content="summary">')
    out = _TITLE.sub(lambda _: f"<title>{_e(title)}</title>", template, count=1)
    return out.replace("</head>", "    " + "\n    ".join(tags) + "\n  </head>", 1)


def shared_preview(shell: str, name: str, about: str, avatar_key: str, url: str, base_url: str) -> str:
    """The app shell (`app.html`, still `noindex`) with one shared character's preview tags (S5.6).

    A link pasted into a chat app is unfurled from these tags; the page itself stays out of search. The content is
    left to the app, which shows the character (or "not found") as usual.

    Args:
        shell: `app.html`.
        name: The character's name.
        about: What to say about them.
        avatar_key: Their face, or "" for none.
        url: The link itself.
        base_url: Where the site is served.

    Raises:
        SiteBuildError: `shell` is not the app shell.
    """
    brand = brand_of(shell)
    image = f"/portraits/{avatar_key}.jpg" if re.fullmatch(r"[a-z]+", avatar_key) else None
    description = _short(about) or f"A character someone wrote on {brand}. Meet them and make them yours."
    return _with_tags(shell, f"{name} | {brand}", description, image, url, base_url)


def app_shell(template: str) -> str:
    """The fallback for every route that is not prerendered: the shell, marked `noindex`.

    Raises:
        SiteBuildError: The template is not the untouched shell.
    """
    brand_of(template)
    return template.replace("</head>", '    <meta name="robots" content="noindex">\n  </head>', 1)


def output_path(path: str) -> str:
    """Where a page's file goes inside `dist`: `/` is `index.html`, `/meet/mara` is `meet/mara/index.html`."""
    return "index.html" if path == "/" else f"{path.strip('/')}/index.html"


def sitemap_xml(pages: list[SitePage], base_url: str) -> str:
    """A sitemap of the prerendered pages, and nothing else."""
    urls = "".join(f"<url><loc>{xml_escape(base_url.rstrip('/') + p.path)}</loc></url>" for p in pages)
    return f'<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>\n'


def robots_txt(base_url: str) -> str:
    """Crawl the public pages, never the private ones, and find them through the sitemap."""
    lines = ["User-agent: *", *(f"Disallow: {prefix}" for prefix in PRIVATE_PREFIXES), "", f"Sitemap: {base_url.rstrip('/')}/sitemap.xml"]
    return "\n".join(lines) + "\n"
