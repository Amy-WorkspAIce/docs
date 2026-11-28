"""Suggestions (track changes) and comment anchors, on the stored HTML.

A suggestion is markup the editor understands:

    <ins data-suggestion="s1" data-by="amy">new words</ins>
    <del data-suggestion="s1" data-by="amy">old words</del>

Accepting keeps the ``ins`` text and drops the ``del`` text; rejecting does the opposite. One id
groups everything one change suggested (Amy's edit, or a run of typing), so it's accepted or
rejected as a unit. A comment anchor is ``<span data-comment="thread id">quoted text</span>``.

Blocks left empty by accepting or rejecting a suggestion that covered all their text are
removed, so suggesting a whole new paragraph and rejecting it leaves no blank line behind.
"""

import difflib
import re
import uuid

from bs4 import BeautifulSoup, NavigableString, Tag

from app import convert

SUGGESTION = "[data-suggestion]"


def new_id() -> str:
    return uuid.uuid4().hex[:10]


def _soup(html: str) -> BeautifulSoup:
    return BeautifulSoup(html or "", "html.parser")


def has_suggestions(html: str) -> bool:
    return "data-suggestion" in (html or "")


def _apply(html: str, keep: str, ids: set[str] | None) -> str:
    """Resolve suggestions: ``keep`` is "ins" (accept) or "del" (reject). ``ids`` limits it."""
    if not has_suggestions(html):
        return html
    soup = _soup(html)
    touched: list[Tag] = []
    for tag in soup.find_all(["ins", "del"], attrs={"data-suggestion": True}):
        if ids is not None and tag["data-suggestion"] not in ids:
            continue
        block = _top(tag, soup)
        if block is not None:
            touched.append(block)
        if tag.name == keep:
            tag.unwrap()
        else:
            tag.decompose()
    for block in touched:
        if block.parent is not None and _empty(block):
            block.decompose()
    return str(soup)


def _top(tag: Tag, soup: BeautifulSoup) -> Tag | None:
    node = tag
    while node.parent is not None and node.parent is not soup:
        node = node.parent
    return node if isinstance(node, Tag) and node is not tag else None


def _empty(block: Tag) -> bool:
    return not block.get_text().strip() and not block.find(["img", "hr", "br", "table"])


def accepted(html: str, ids: set[str] | None = None) -> str:
    """The document with (these, or all) suggestions accepted."""
    return _apply(html, "ins", ids)


def rejected(html: str, ids: set[str] | None = None) -> str:
    return _apply(html, "del", ids)


def listing(html: str) -> list[dict]:
    """Pending suggestions, in document order: id, who, inserted and deleted text."""
    found: dict[str, dict] = {}
    for tag in _soup(html).find_all(["ins", "del"], attrs={"data-suggestion": True}):
        s = found.setdefault(tag["data-suggestion"], {"id": tag["data-suggestion"],
                                                        "by": tag.get("data-by", "you"),
                                                        "inserted": "", "deleted": ""})  # fmt: skip
        key = "inserted" if tag.name == "ins" else "deleted"
        s[key] = (s[key] + " " + tag.get_text(" ")).strip()
    return list(found.values())


# ---- making suggestions from a whole edit ----


def _wrap_text(block: Tag, name: str, attrs: dict, soup: BeautifulSoup) -> None:
    """Wrap every piece of text in a block in <ins>/<del>."""
    for s in list(block.find_all(string=True)):
        if not str(s).strip() or s.find_parent(["ins", "del"]):
            continue
        w = soup.new_tag(name, attrs=attrs)
        s.replace_with(w)
        w.append(s)


def _plain(block: Tag) -> bool:
    """A paragraph or heading with only text in it (word diffs keep it readable)."""
    return block.name in ("p", *convert.HEADINGS) and all(
        isinstance(c, NavigableString) for c in block.contents
    )


def _word_diff(old: Tag, new: Tag, attrs: dict, soup: BeautifulSoup) -> Tag:
    a = re.findall(r"\S+|\s+", old.get_text())
    b = re.findall(r"\S+|\s+", new.get_text())
    out = soup.new_tag(new.name, attrs=dict(new.attrs))
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(a=a, b=b, autojunk=False).get_opcodes():
        if op == "equal":
            out.append("".join(a[i1:i2]))
            continue
        if op in ("delete", "replace"):
            d = soup.new_tag("del", attrs=attrs)
            d.append("".join(a[i1:i2]))
            out.append(d)
        if op in ("insert", "replace"):
            i = soup.new_tag("ins", attrs=attrs)
            i.append("".join(b[j1:j2]))
            out.append(i)
    return out


def as_suggestion(old_html: str, new_html: str, by: str = "amy") -> tuple[str, str | None]:
    """The old document with the change to ``new_html`` written as one suggestion. Blocks that
    didn't change stay exactly as they were. Returns (html, suggestion id or None if nothing
    changed)."""
    sid = new_id()
    attrs = {"data-suggestion": sid, "data-by": by}
    old_blocks = convert.blocks(old_html)
    new_blocks = convert.blocks(new_html)
    soup = _soup("")
    out: list[str] = []
    changed = False
    matcher = difflib.SequenceMatcher(a=old_blocks, b=new_blocks, autojunk=False)
    for op, i1, i2, j1, j2 in matcher.get_opcodes():
        if op == "equal":
            out += old_blocks[i1:i2]
            continue
        changed = True
        olds = [_soup(b).find() for b in old_blocks[i1:i2]]
        news = [_soup(b).find() for b in new_blocks[j1:j2]]
        if op == "replace" and len(olds) == len(news):
            for o, n in zip(olds, news, strict=True):
                if o is not None and n is not None and o.name == n.name and _plain(o) and _plain(n):
                    out.append(str(_word_diff(o, n, attrs, soup)))
                    continue
                for tag, name in ((o, "del"), (n, "ins")):
                    if tag is not None:
                        _wrap_text(tag, name, attrs, soup)
                        out.append(str(tag))
            continue
        for o in olds:
            if o is not None:
                _wrap_text(o, "del", attrs, soup)
                out.append(str(o))
        for n in news:
            if n is not None:
                _wrap_text(n, "ins", attrs, soup)
                out.append(str(n))
    return ("".join(out), sid) if changed else (old_html, None)


# ---- comment anchors ----


class QuoteNotFound(ValueError):
    pass


def anchor(html: str, quote: str, thread: str) -> str:
    """Wrap the first place ``quote`` appears (as text, across formatting within one block) in
    a comment anchor. Raises QuoteNotFound."""
    want = re.sub(r"\s+", " ", (quote or "").strip())
    if not want:
        raise QuoteNotFound("Give the exact text to comment on.")
    soup = _soup(html)
    for block in [c for c in soup.contents if isinstance(c, Tag)]:
        strings = [s for s in block.find_all(string=True) if not s.find_parent("del")]
        text, spans = "", []
        for s in strings:
            spans.append((len(text), s))
            text += str(s)
        flat = re.sub(r"\s", " ", text)
        at = flat.find(want)
        if at < 0:
            # Collapsed whitespace in the quote: try a whitespace-tolerant search.
            pattern = r"\s+".join(re.escape(w) for w in want.split(" "))
            m = re.search(pattern, text)
            if not m:
                continue
            at, end = m.start(), m.end()
        else:
            end = at + len(want)
        for start, s in spans:
            s_end = start + len(s)
            if s_end <= at or start >= end:
                continue
            lo, hi = max(at, start) - start, min(end, s_end) - start
            value = str(s)
            span = soup.new_tag("span", attrs={"data-comment": thread})
            span.append(value[lo:hi])
            nodes = [p if isinstance(p, Tag) else NavigableString(p)
                     for p in (value[:lo], span, value[hi:]) if p != ""]  # fmt: skip
            s.replace_with(nodes[0])
            for before, node in zip(nodes, nodes[1:], strict=False):
                before.insert_after(node)
        return str(soup)
    raise QuoteNotFound(
        "That text isn't in the document. Copy a short exact phrase from read_document."
    )


def unanchor(html: str, thread: str) -> str:
    """Remove a comment's highlight (the text stays)."""
    if f'data-comment="{thread}"' not in (html or ""):
        return html
    soup = _soup(html)
    for span in soup.find_all("span", attrs={"data-comment": thread}):
        span.unwrap()
    return str(soup)


def anchored_text(html: str) -> dict[str, str]:
    """The text each comment thread is attached to, by thread id."""
    out: dict[str, str] = {}
    for span in _soup(html).find_all("span", attrs={"data-comment": True}):
        out[span["data-comment"]] = (out.get(span["data-comment"], "") + span.get_text()).strip()
    return out
