"""Confluence page content to Docs' HTML (AMY-122).

Two inputs, one result:
- ``storage_to_html``: Confluence Cloud's storage format (XHTML with ``ac:`` macros and ``ri:``
  resources), from the REST API.
- ``export_to_html``: the rendered HTML in a space's HTML export (Confluence Server or Data
  Center, or Cloud), where macros are already HTML with Confluence's classes.

Both map Confluence's blocks to what the editor has: panels (info, note, warning, tip) become
a quote starting with the panel's name, expand sections a bold title over their content,
status lozenges highlighted text, task lists check lists, code blocks code blocks. Pictures,
attached files, links to other pages, mentions and inline-comment markers go through a
``Context`` the importer provides, so they point at what was imported. Macros with no
equivalent (Jira issue lists, roadmaps...) become a note saying what was there. The result
still goes through ``files.sanitize`` before it's stored.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from html import escape

from bs4 import BeautifulSoup, CData, Comment, NavigableString, Tag

PANELS = {
    "info": "Info",
    "information": "Info",
    "note": "Note",
    "warning": "Warning",
    "tip": "Tip",
    "success": "Success",
    "error": "Error",
    "panel": "",
}
EMOTICONS = {
    "smile": "🙂", "sad": "🙁", "cheeky": "😛", "laugh": "😀", "wink": "😉", "thumbs-up": "👍",
    "thumbs-down": "👎", "information": "ℹ️", "tick": "✅", "cross": "❌", "warning": "⚠️",
    "plus": "➕", "minus": "➖", "question": "❓", "light-on": "💡", "light-off": "💡",
    "yellow-star": "⭐", "red-star": "⭐", "green-star": "⭐", "blue-star": "⭐", "heart": "❤️",
    "broken-heart": "💔",
}  # fmt: skip
# Macros that only show things Docs shows by itself (or nothing at all): dropped silently.
QUIET = {"toc", "children", "pagetree", "anchor", "recently-updated", "contributors",
         "excerpt-include", "include", "details-summary", "space-details", "attachments",
         "profile", "column", "section", "livesearch", "create-from-template",
         "blog-posts"}  # fmt: skip


@dataclass
class Context:
    """How references in a page turn into Docs references. Each returns None when there's
    nothing to point at (the macro or link then keeps its text)."""

    image: Callable[[str], str | None] = lambda name: None  # attachment name or URL -> src
    file: Callable[[str], str | None] = lambda name: None  # attachment name -> download URL
    page: Callable[..., str | None] = lambda **ref: None  # title/space/id/href -> /d/<id>
    user: Callable[[str], str] = lambda account: "someone"  # account id or key -> name
    comment: Callable[[str], str | None] = lambda ref: None  # inline marker ref -> thread id
    used_files: set = field(default_factory=set)  # attachment names the page refers to


def _soup(markup: str) -> BeautifulSoup:
    return BeautifulSoup(markup or "", "html.parser")


def _new(soup: BeautifulSoup, name: str, text: str | None = None, **attrs) -> Tag:
    tag = soup.new_tag(name, attrs={k.replace("_", "-"): v for k, v in attrs.items()})
    if text is not None:
        tag.string = text
    return tag


def _note(soup: BeautifulSoup, text: str) -> Tag:
    p = _new(soup, "p")
    p.append(_new(soup, "em", f"[{text}]"))
    return p


def _quote(soup: BeautifulSoup, label: str, body: Tag | None) -> Tag:
    q = _new(soup, "blockquote")
    if label:
        head = _new(soup, "p")
        head.append(_new(soup, "strong", label))
        q.append(head)
    if body is not None:
        _move_children(body, q)
    if not q.contents:
        q.append(_new(soup, "p"))
    return q


def _move_children(src: Tag, dst: Tag) -> None:
    for child in list(src.contents):
        dst.append(child.extract())


def _blockify(soup: BeautifulSoup, tag: Tag) -> None:
    """Loose text directly in a quote or list item goes in a paragraph."""
    run: list = []

    def flush():
        if run and any(not isinstance(x, NavigableString) or x.strip() for x in run):
            p = _new(soup, "p")
            run[0].insert_before(p)
            for x in run:
                p.append(x.extract())
        run.clear()

    for child in list(tag.contents):
        block = isinstance(child, Tag) and child.name in {
            "p", "ul", "ol", "pre", "blockquote", "table", "h1", "h2", "h3", "h4", "h5", "h6",
            "hr", "div",
        }  # fmt: skip
        if block:
            flush()
        else:
            run.append(child)
    flush()


# ---- storage format (Cloud API) ----


def _param(macro: Tag, name: str) -> str:
    for p in macro.find_all("ac:parameter", recursive=False):
        if p.get("ac:name") == name:
            return p.get_text().strip()
    return ""


def _plain_body(macro: Tag) -> str:
    body = macro.find("ac:plain-text-body", recursive=False)
    if body is None:
        return ""
    for c in body.contents:
        if isinstance(c, CData):
            return str(c)
    return body.get_text()


def _resource_name(node: Tag | None) -> str:
    if node is None:
        return ""
    return node.get("ri:filename") or node.get("ri:value") or ""


def storage_to_html(markup: str, ctx: Context) -> str:
    soup = _soup(markup)
    for c in soup.find_all(string=lambda s: isinstance(s, Comment)):
        c.extract()
    # Innermost first, so a panel's body is converted before the panel itself. Parts a
    # macro, link or task reads (its parameters, body, resource) are left to it.
    for node in reversed(soup.find_all(re.compile(r"^ac:"))):
        if node.name in READ_BY_PARENT or not _attached(node):
            continue
        _storage_node(soup, node, ctx)
    for node in soup.find_all(re.compile(r"^(ac|ri):")):  # what's left over
        if not _attached(node):
            continue
        if node.name in ("ac:parameter", "ac:plain-text-body", "ac:task-id", "ac:task-status"):
            node.decompose()
        else:
            node.unwrap()
    for a in soup.find_all("a", href=True):  # plain links to Confluence pages
        href = str(a["href"])
        if href.startswith("http") or "/wiki/" in href or "viewpage.action" in href:
            a["href"] = ctx.page(href=href) or href
    for tag in soup.find_all(["blockquote", "li"]):
        _blockify(soup, tag)
    return str(soup)


READ_BY_PARENT = {
    "ac:parameter", "ac:plain-text-body", "ac:rich-text-body", "ac:task", "ac:task-body",
    "ac:task-status", "ac:task-id", "ac:plain-text-link-body", "ac:link-body", "ac:adf-node",
    "ac:adf-content", "ac:adf-fallback", "ac:adf-attribute",
}  # fmt: skip


def _attached(node: Tag) -> bool:
    """Still in the document (not inside something already replaced)."""
    while node is not None:
        if isinstance(node, BeautifulSoup):
            return True
        node = node.parent
    return False


def _storage_node(soup: BeautifulSoup, node: Tag, ctx: Context) -> None:
    name = node.name
    if name in ("ac:structured-macro", "ac:macro"):
        node.replace_with(_macro(soup, node, ctx))
    elif name == "ac:image":
        node.replace_with(_image(soup, node, ctx))
    elif name == "ac:link":
        node.replace_with(_link(soup, node, ctx))
    elif name == "ac:emoticon":
        node.replace_with(
            EMOTICONS.get(node.get("ac:name", ""), node.get("ac:emoji-fallback") or "")
        )
    elif name == "ac:task-list":
        ul = _new(soup, "ul", data_type="taskList")
        for task in node.find_all("ac:task", recursive=False):
            done = (task.find("ac:task-status") or Tag(name="x")).get_text().strip() == "complete"
            li = _new(soup, "li", data_type="taskItem", data_checked="true" if done else "false")
            body = task.find("ac:task-body")
            p = _new(soup, "p")
            if body is not None:
                _move_children(body, p)
            li.append(p)
            ul.append(li)
        node.replace_with(ul)
    elif name == "ac:inline-comment-marker":
        thread = ctx.comment(node.get("ac:ref", ""))
        if thread:
            span = _new(soup, "span", data_comment=thread)
            _move_children(node, span)
            node.replace_with(span)
        else:
            node.unwrap()
    elif name == "ac:adf-extension":  # newer editor blocks (decision lists...): their fallback
        fallback = node.find("ac:adf-fallback")
        if fallback is not None:
            for x in list(node.children):
                if x is not fallback:
                    x.extract()
            fallback.unwrap()
            node.unwrap()
        else:
            node.decompose()
    elif name == "ac:placeholder":
        node.decompose()
    else:
        node.unwrap()


def _macro(soup: BeautifulSoup, macro: Tag, ctx: Context):
    kind = (macro.get("ac:name") or "").lower()
    body = macro.find("ac:rich-text-body", recursive=False)
    if kind in PANELS:
        label = _param(macro, "title") or PANELS[kind]
        return _quote(soup, label, body)
    if kind in ("code", "noformat"):
        pre = _new(soup, "pre")
        lang = _param(macro, "language")
        code = _new(soup, "code", _plain_body(macro).rstrip("\n"))
        if lang:
            code["class"] = f"language-{re.sub(r'[^a-z0-9+#-]', '', lang.lower())}"
        pre.append(code)
        return pre
    if kind == "expand":
        div = _new(soup, "div")
        title = _new(soup, "p")
        title.append(_new(soup, "strong", _param(macro, "title") or "Details"))
        div.append(title)
        if body is not None:
            _move_children(body, div)
        return _unwrapped(div)
    if kind == "status":
        text = _param(macro, "title") or _param(macro, "colour") or "Status"
        return _new(soup, "mark", text.upper())
    if kind in ("quote", "blockquote"):
        return _quote(soup, "", body)
    if kind == "excerpt" and body is not None:
        return _unwrapped_body(body)
    if kind == "view-file" or kind == "viewpdf":
        att = macro.find("ri:attachment")
        name = _resource_name(att)
        url = ctx.file(name) if name else None
        if url:
            ctx.used_files.add(name)
            p = _new(soup, "p")
            p.append(_new(soup, "a", name, href=url))
            return p
        return _note(soup, f"File {name} was here") if name else ""
    if kind in QUIET:
        return ""
    if kind == "jira":
        key = _param(macro, "key")
        return _note(soup, f"Jira issue {key}" if key else "A Jira issue list was here")
    if body is not None:  # an unknown macro with content: keep the content
        return _unwrapped_body(body)
    return _note(soup, f'Confluence "{kind or "macro"}" macro was here')


def _unwrapped(tag: Tag):
    """The children of a wrapper, as a fragment to put in its place."""
    frag = BeautifulSoup("", "html.parser")
    _move_children(tag, frag)
    return frag


_unwrapped_body = _unwrapped


def _image(soup: BeautifulSoup, node: Tag, ctx: Context):
    att = node.find("ri:attachment")
    url = node.find("ri:url")
    ref = _resource_name(att) if att is not None else _resource_name(url)
    src = ctx.image(ref) if ref else None
    if not src:
        return _note(soup, f"Picture {ref} could not be imported") if ref else ""
    if att is not None:
        ctx.used_files.add(ref)
    img = _new(soup, "img", src=src, alt=node.get("ac:alt") or ref)
    if (w := node.get("ac:width")) and str(w).isdigit():
        img["width"] = w
    if (align := node.get("ac:align")) in ("left", "center", "right"):
        img["data-align"] = align
    return img


def _link(soup: BeautifulSoup, node: Tag, ctx: Context):
    body = node.find(["ac:plain-text-link-body", "ac:link-body"])
    text = body.get_text() if body is not None else ""
    page = node.find("ri:page")
    att = node.find("ri:attachment")
    user = node.find("ri:user")
    if user is not None:
        return "@" + ctx.user(user.get("ri:account-id") or user.get("ri:userkey") or "")
    href = None
    if page is not None:
        title = page.get("ri:content-title", "")
        href = ctx.page(title=title, space=page.get("ri:space-key"))
        text = text or title
    elif att is not None:
        name = _resource_name(att)
        href = ctx.file(name)
        if href:
            ctx.used_files.add(name)
        text = text or name
    elif node.get("ac:anchor"):
        href = "#" + node["ac:anchor"]
        text = text or node["ac:anchor"]
    if not href:
        return text
    a = _new(soup, "a", text, href=href)
    if body is not None and body.name == "ac:link-body":
        a.string = ""
        _move_children(body, a)
    return a


# ---- the HTML export (Server / Data Center) ----


def export_to_html(markup: str, ctx: Context) -> str:
    """The content of one page of a space's HTML export (the inside of #main-content)."""
    soup = _soup(markup)
    for c in soup.find_all(string=lambda s: isinstance(s, Comment)):
        c.extract()
    for tag in soup.find_all(["script", "style"]):
        tag.decompose()
    # Panels
    for div in soup.find_all("div", class_=re.compile(r"confluence-information-macro\b")):
        classes = " ".join(div.get("class", []))
        kind = next((k for k in ("information", "note", "warning", "tip") if k in classes), "info")
        title = div.find(class_="title")
        body = div.find(class_="confluence-information-macro-body")
        div.replace_with(_quote(soup, title.get_text().strip() if title else PANELS[kind], body))
    for div in soup.find_all("div", class_="panel"):
        if "code" in div.get("class", []):
            continue
        head = div.find(class_="panelHeader")
        body = div.find(class_="panelContent")
        div.replace_with(_quote(soup, head.get_text().strip() if head else "", body))
    # Code blocks: keep the <pre>, with its language
    for div in soup.find_all("div", class_="code"):
        pre_src = div.find("pre")
        if pre_src is None:
            continue
        m = re.search(r"brush:\s*([\w+#-]+)", pre_src.get("data-syntaxhighlighter-params", ""))
        pre = _new(soup, "pre")
        code = _new(soup, "code", pre_src.get_text().rstrip("\n"))
        if m:
            code["class"] = f"language-{m[1].lower()}"
        pre.append(code)
        div.replace_with(pre)
    # Expand sections
    for div in soup.find_all("div", class_="expand-container"):
        title = div.find(class_="expand-control-text")
        content = div.find(class_="expand-content")
        head = _new(soup, "p")
        head.append(_new(soup, "strong", title.get_text().strip() if title else "Details"))
        div.insert_before(head)
        if content is not None:
            for child in list(content.contents):
                div.insert_before(child.extract())
        div.decompose()
    # Status lozenges
    for span in soup.find_all("span", class_=re.compile(r"status-macro|aui-lozenge")):
        span.replace_with(_new(soup, "mark", span.get_text().strip().upper()))
    # Task lists
    for ul in soup.find_all("ul", class_="inline-task-list"):
        ul.attrs = {"data-type": "taskList"}
        for li in ul.find_all("li", recursive=False):
            done = "checked" in li.get("class", [])
            li.attrs = {"data-type": "taskItem", "data-checked": "true" if done else "false"}
            p = _new(soup, "p")
            _move_children(li, p)
            li.append(p)
    # Pictures: attachments/<page>/<id>.<ext> in the export
    for img in soup.find_all("img"):
        ref = img.get("data-image-src") or img.get("src") or ""
        classes = img.get("class", [])
        if "emoticon" in classes:
            img.replace_with(img.get("data-emoji-fallback") or img.get("alt") or "")
            continue
        src = ctx.image(ref) if ref and not ref.startswith("images/icons") else None
        if not src:
            img.decompose() if ref.startswith("images/") else img.replace_with(
                _note(soup, "A picture could not be imported")
            )
            continue
        width = img.get("width")
        img.attrs = {"src": src, "alt": img.get("alt") or ""}
        if width and str(width).isdigit():
            img["width"] = width
    # Links: other pages of the export, attachments, mentions
    for a in soup.find_all("a"):
        href = a.get("href") or ""
        if "confluence-userlink" in a.get("class", []) or "user-mention" in a.get("class", []):
            a.replace_with("@" + a.get_text().strip().lstrip("@"))
            continue
        target = None
        if href.startswith("attachments/"):
            target = ctx.file(href)
            if target:
                ctx.used_files.add(href)
        elif href and not re.match(r"^(https?:|mailto:|#)", href):
            target = ctx.page(href=href)
        elif href.startswith("http"):
            target = ctx.page(href=href) or href
        else:
            target = href
        if target:
            a.attrs = {"href": target}
        else:
            a.unwrap()
    # Confluence's layout wrappers
    for div in soup.find_all(
        "div", class_=re.compile(r"contentLayout|columnLayout|cell|innerCell|table-wrap")
    ):
        div.unwrap()
    for tag in soup.find_all(["blockquote", "li"]):
        _blockify(soup, tag)
    return str(soup)


def comment_text(markup: str, storage: bool = True) -> str:
    """A comment's body as plain text (Docs' comments are text)."""
    soup = _soup(markup)
    if storage:
        for u in soup.find_all("ri:user"):
            u.replace_with("@user")
        for e in soup.find_all("ac:emoticon"):
            e.replace_with(EMOTICONS.get(e.get("ac:name", ""), ""))
    for br in soup.find_all("br"):
        br.replace_with("\n")
    for p in soup.find_all(["p", "li"]):
        p.append("\n")
    text = soup.get_text()
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def title_html(title: str) -> str:
    return escape(title)
