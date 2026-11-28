"""HTML (what the editor stores) to and from Markdown (what Amy reads and writes).

Amy's edits touch only the blocks they're about: a document is a list of top-level HTML
blocks (paragraphs, headings, lists, tables...), and an edit converts just the blocks it
changes. Everything else keeps its exact HTML, so formatting Markdown can't express (colors,
alignment, highlights) survives Amy's edits elsewhere in the document.

Sections are addressed by heading: a section is a heading block and the blocks after it, up
to the next heading of the same or a higher level.
"""

import re

from bs4 import BeautifulSoup, NavigableString, Tag
from markdown_it import MarkdownIt
from markdownify import MarkdownConverter

_md = MarkdownIt("commonmark", {"html": False, "linkify": False}).enable(["table", "strikethrough"])

HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}


class _Converter(MarkdownConverter):
    """Markdown the way people write it: # headings, - bullets, ``` code."""

    def convert_li(self, el, text, parent_tags):  # task lists: ☐ / ☑ as [ ] / [x]
        checked = el.get("data-checked")
        if el.get("data-type") == "taskItem" and checked is not None:
            box = "[x] " if checked == "true" else "[ ] "
            text = box + text.lstrip()
        return super().convert_li(el, text, parent_tags)


def _to_md(html: str) -> str:
    return _Converter(heading_style="ATX", bullets="-", code_language="", strip=["span"]).convert(
        html
    )


def to_html(markdown: str) -> str:
    """Markdown as editor HTML."""
    soup = BeautifulSoup(_md.render(markdown or ""), "html.parser")
    # Task lists: "- [ ] x" / "- [x] x" become the editor's task items.
    for ul in soup.find_all("ul"):
        items = ul.find_all("li", recursive=False)
        marks = [_task_mark(li) for li in items]
        if not items or any(m is None for m in marks):
            continue
        ul["data-type"] = "taskList"
        for li, mark in zip(items, marks, strict=True):
            li["data-type"], li["data-checked"] = "taskItem", "true" if mark else "false"
    # A paragraph that's only images becomes the images themselves (the editor's image
    # blocks), so they can be addressed and moved like any other block.
    for p in soup.find_all("p"):
        kids = [k for k in p.contents if not _blank(k)]
        if kids and all(isinstance(k, Tag) and k.name == "img" for k in kids):
            p.replace_with(*kids)
    return "".join(str(n) for n in soup.contents if not _blank(n)).strip()


_TASK = re.compile(r"^\s*\[( |x|X)\]\s*")


def _task_mark(li: Tag) -> bool | None:
    """Whether a list item is a ticked task (strips the "[x] " marker), or None if it isn't
    a task."""
    first = li.find(string=True)
    if first is None or not (m := _TASK.match(str(first))):
        return None
    first.replace_with(str(first)[m.end() :])
    return m[1] != " "


def _blank(node) -> bool:
    return isinstance(node, NavigableString) and not str(node).strip()


def blocks(html: str) -> list[str]:
    """The document's top-level blocks as HTML strings. Loose text is wrapped in <p>."""
    soup = BeautifulSoup(html or "", "html.parser")
    out: list[str] = []
    for node in soup.contents:
        if isinstance(node, NavigableString):
            if str(node).strip():
                out.append(f"<p>{node!s}</p>")
        elif isinstance(node, Tag):
            out.append(str(node))
    return out


def block_md(block: str) -> str:
    return _to_md(block).strip()


def to_markdown(html: str) -> str:
    return "\n\n".join(md for md in (block_md(b) for b in blocks(html)) if md)


def plain_text(html: str) -> str:
    """Text for search and previews."""
    soup = BeautifulSoup(html or "", "html.parser")
    return re.sub(r"\s+", " ", soup.get_text(" ")).strip()


def _level(block: str) -> int | None:
    m = re.match(r"\s*<h([1-6])[\s>]", block)
    return int(m[1]) if m else None


def _heading_text(block: str) -> str:
    return plain_text(block)


def headings(html: str) -> list[tuple[int, str]]:
    """(level, text) of each heading, in order: the document's outline."""
    return [(lvl, _heading_text(b)) for b in blocks(html) if (lvl := _level(b))]


def _norm(text: str) -> str:
    return re.sub(r"[\s#*_`]+", " ", text).strip().lower()


def find_section(parts: list[str], heading: str) -> tuple[int, int] | None:
    """Block range [start, end) of the section under ``heading`` (exact text first, then a
    heading that contains it)."""
    want = _norm(heading)
    found = [i for i, b in enumerate(parts) if _level(b) and _norm(_heading_text(b)) == want]
    if not found:
        found = [i for i, b in enumerate(parts) if _level(b) and want in _norm(_heading_text(b))]
    if not found:
        return None
    start = found[0]
    level = _level(parts[start]) or 1
    end = start + 1
    while end < len(parts) and not ((lv := _level(parts[end])) and lv <= level):
        end += 1
    return start, end


class EditError(ValueError):
    """An edit Amy asked for that doesn't fit the document; the message says why."""


def section_markdown(html: str, heading: str) -> str:
    parts = blocks(html)
    span = find_section(parts, heading)
    if span is None:
        raise EditError(_no_heading(html, heading))
    return "\n\n".join(block_md(b) for b in parts[span[0] : span[1]])


def _no_heading(html: str, heading: str) -> str:
    outline = ", ".join(f'"{t}"' for _, t in headings(html)) or "none"
    return f'No heading "{heading}" in this document. Its headings: {outline}.'


def replace_section(html: str, heading: str, markdown: str, keep_heading: bool = True) -> str:
    """Replace a section's content (keeping its heading unless the new text starts with
    one)."""
    parts = blocks(html)
    span = find_section(parts, heading)
    if span is None:
        raise EditError(_no_heading(html, heading))
    start, end = span
    new = blocks(to_html(markdown))
    if keep_heading and not (new and _level(new[0])):
        new = [parts[start], *new]
    return "".join(parts[:start] + new + parts[end:])


def insert(html: str, markdown: str, after: str | None = None, at_start: bool = False) -> str:
    """Insert Markdown at the end of the document, at its start, or at the end of a
    section."""
    parts = blocks(html)
    new = blocks(to_html(markdown))
    if at_start:
        return "".join(_join(new, parts))
    if after:
        span = find_section(parts, after)
        if span is None:
            raise EditError(_no_heading(html, after))
        return "".join(_join(parts[: span[1]], new) + parts[span[1] :])
    return "".join(_join(parts, new))


def _join(first: list[str], second: list[str]) -> list[str]:
    """first + second, merging a list that ends ``first`` with one of the same kind that
    starts ``second`` (adding bullets to a list keeps one list)."""
    if not first or not second:
        return first + second
    a = BeautifulSoup(first[-1], "html.parser").find()
    b = BeautifulSoup(second[0], "html.parser").find()
    same = (
        a is not None
        and b is not None
        and a.name == b.name
        and a.name in ("ul", "ol")
        and a.get("data-type") == b.get("data-type")
    )
    if not same:
        return first + second
    for li in b.find_all("li", recursive=False):
        a.append(li)
    return [*first[:-1], str(a), *second[1:]]


def find_replace(html: str, find: str, replace: str, replace_all: bool = False) -> tuple[str, int]:
    """Replace text as it appears in the Markdown. Only the blocks that contain it are
    converted; the match must be unique unless ``replace_all``. Returns (html, count)."""
    if not find:
        raise EditError("Say what text to find.")
    from app.suggest import accepted  # (a cycle at import time)

    parts = blocks(html)
    # Amy reads documents with suggestions accepted, so that's the text she quotes; a block she
    # changes takes its suggestions as accepted.
    mds = [block_md(accepted(b)) for b in parts]
    hits = sum(md.count(find) for md in mds)
    if hits == 0:
        # Matches that span blocks: fall back to the whole document as Markdown.
        whole = "\n\n".join(mds)
        count = whole.count(find)
        if count == 0:
            raise EditError(
                "That text isn't in the document. Read it again and copy the text exactly "
                "as it appears (as Markdown)."
            )
        if count > 1 and not replace_all:
            raise EditError(f"That text appears {count} times; include more around it.")
        return to_html(whole.replace(find, replace)), count
    if hits > 1 and not replace_all:
        raise EditError(f"That text appears {hits} times; include more around it, or replace all.")
    out = []
    for block, md in zip(parts, mds, strict=True):
        if find in md:
            out.append(to_html(md.replace(find, replace)))
        else:
            out.append(block)
    return "".join(out), hits
