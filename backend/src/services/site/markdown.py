"""The small Markdown subset our published texts use, rendered to HTML without a library.

Mirrors `frontend/src/components/markdown.tsx` so the prerendered page and the app show the same thing: `#` titles,
`##` headings, `- ` bullets, `|` tables, `**bold**` and `*italics*`, and one paragraph per line. Everything is escaped
before any markup is added, so no text can become HTML.
"""

import html
import re

_INLINE = re.compile(r"\*\*([^*]+)\*\*|\*([^*]+)\*")
_TABLE_RULE = re.compile(r"^\|[\s|:-]+\|?$")


def render_inline(text: str) -> str:
    """Escape a line and turn `**bold**` and `*italics*` into tags."""

    def tag(match: re.Match[str]) -> str:
        return f"<strong>{match.group(1)}</strong>" if match.group(1) else f"<em>{match.group(2)}</em>"

    return _INLINE.sub(tag, html.escape(text, quote=False))


def _cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.split("|")[1:-1]]


def markdown_to_html(markdown: str, *, title_level: int = 1) -> str:
    """Render our Markdown subset.

    Args:
        markdown: The source text.
        title_level: Heading level for `#` lines; `##` lines get the next level.

    Returns:
        HTML, every piece of text escaped.
    """
    blocks: list[str] = []
    lines = markdown.split("\n")
    i = 0
    while i < len(lines):
        line = lines[i]
        if not line.strip():
            i += 1
        elif line.startswith("## ") or line.startswith("# "):
            level = title_level + 1 if line.startswith("## ") else title_level
            blocks.append(f"<h{level}>{render_inline(line.split(' ', 1)[1])}</h{level}>")
            i += 1
        elif line.startswith("|"):
            rows: list[list[str]] = []
            while i < len(lines) and lines[i].startswith("|"):
                if not _TABLE_RULE.match(lines[i]):
                    rows.append(_cells(lines[i]))
                i += 1
            head = "".join(f"<th>{render_inline(c)}</th>" for c in rows[0])
            body = "".join("<tr>" + "".join(f"<td>{render_inline(c)}</td>" for c in row) + "</tr>" for row in rows[1:])
            blocks.append(f'<table class="protocol-table"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>')
        elif line.startswith("- "):
            items: list[str] = []
            while i < len(lines) and lines[i].startswith("- "):
                items.append(f"<li>{render_inline(lines[i][2:])}</li>")
                i += 1
            blocks.append(f"<ul>{''.join(items)}</ul>")
        else:
            blocks.append(f"<p>{render_inline(line)}</p>")
            i += 1
    return "\n".join(blocks)
