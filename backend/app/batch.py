"""Many new pages in one call (AMY-251), for setting up a space: ``POST /api/documents/batch``
and Amy's ``create_document`` tool given a list.

All the pages go into one space: the call's ``space``, else the space of the existing pages
they go under, else your own space. Each item is a page:

- ``title``, and ``markdown`` or ``html`` (not both; neither is an empty page);
- ``ref``: a name of your own for it in this call, so other items can go under it;
- ``parent``: a ``ref`` from the same call or an existing page's id, in the same space.

Pages keep the order they're listed in under each parent, after any pages already there.

Everything is checked first, and every problem is reported at once with the item it's about.
``dry_run`` stops there. Otherwise nothing is saved unless every item is fine, and then all of
it is saved in one transaction; open pages and page lists hear about each page after that.
"""

from collections.abc import Callable

from app import convert, files, suggest
from app.access import AccessError
from app.service import DocsError, Documents

MAX_BATCH = 500
MAX_TOTAL = 20_000_000
ITEM_KEYS = {"ref", "title", "markdown", "html", "parent"}


class _Problems:
    def __init__(self, items: list):
        self.items = items
        self.found: list[dict] = []

    def add(self, i: int, why: str) -> None:
        item = self.items[i] if isinstance(self.items[i], dict) else {}
        self.found.append({"index": i, "ref": item.get("ref"), "title": item.get("title"),
                           "error": why})  # fmt: skip


def create_many(docs: Documents, items, space: str | None = None, dry_run: bool = False,
                max_html: int = 5_000_000,
                to_html: Callable[[str | None, str | None], str] | None = None,
                author: str | None = None) -> dict:  # fmt: skip
    if not isinstance(items, list) or not items:
        raise DocsError('Give pages as a list: [{"title": "Overview", "markdown": "..."}].')
    if len(items) > MAX_BATCH:
        raise DocsError(f"At most {MAX_BATCH} pages in one call; this has {len(items)}.")
    problems = _Problems(items)
    refs: dict[str, int] = {}
    for i, raw in enumerate(items):
        ref = str(raw.get("ref") or "").strip() if isinstance(raw, dict) else ""
        if not ref:
            continue
        if ref in refs:
            problems.add(i, f'The ref "{ref}" is used twice (also item {refs[ref] + 1}).')
        else:
            refs[ref] = i
    plans: dict[int, dict] = {}
    total = 0
    for i, raw in enumerate(items):
        plan = _check(i, raw, refs, max_html, to_html or _html_of, problems)
        if plan is not None:
            plans[i] = plan
            total += len(plan["html"])
    if total > MAX_TOTAL:
        raise DocsError(f"At most {MAX_TOTAL // 1_000_000} MB of pages in one call.")
    existing = _existing_parents(docs, plans, problems)
    target = _space(docs, space, existing, problems)
    if target is not None:
        for i, p in plans.items():
            page = existing.get(p["parent_id"]) if p["parent_id"] else None
            if page is not None and page["space_id"] != target["id"]:
                problems.add(i, f"Page {p['parent_id']} is in another space; all the pages of "
                                f"one call go into {target['key']}.")  # fmt: skip
    for i in sorted(plans):
        _check_tree(i, plans, problems)
    if problems.found:
        found = sorted(problems.found, key=lambda x: -1 if x["index"] is None else x["index"])
        return {"ok": False, "dry_run": dry_run, "saved": False, "problems": found,
                "space": None, "pages": []}  # fmt: skip
    ready = [plans[i] for i in sorted(plans)]
    where = {k: target[k] for k in ("id", "key", "name")}
    if dry_run:
        return {"ok": True, "dry_run": True, "saved": False, "problems": [], "space": where,
                "pages": [_summary(p, plans) for p in ready]}  # fmt: skip
    rows = [{"slot": p["index"], "title": p["title"], "html": p["html"],
             "text": convert.plain_text(suggest.accepted(p["html"])), "parent_slot": p["parent"],
             "parent_id": p["parent_id"]}
            for p in sorted(ready, key=lambda p: _depth(p, plans))]  # fmt: skip
    made = docs.db.create_many(rows, target["id"], author or docs.by(), "Created")
    for slot in sorted(made):
        docs._changed(made[slot], "created")
    out = [_summary(p, plans) | {"id": made[p["index"]]["id"],
                                 "parent_id": made[p["index"]]["parent_id"]}
           for p in ready]  # fmt: skip
    return {"ok": True, "dry_run": False, "saved": True, "problems": [], "space": where,
            "pages": out}  # fmt: skip


def _html_of(html: str | None, markdown: str | None) -> str:
    if html is not None:
        return files.sanitize(html)
    return convert.to_html(markdown or "")


ToHtml = Callable[[str | None, str | None], str]


def _check(i: int, raw, refs: dict[str, int], max_html: int, to_html: ToHtml,
           problems: _Problems) -> dict | None:  # fmt: skip
    if not isinstance(raw, dict):
        problems.add(i, "Each page is an object with at least a title.")
        return None
    unknown = sorted(k for k in raw if k not in ITEM_KEYS)
    if unknown:
        problems.add(i, f"Unknown field(s): {', '.join(unknown)}.")
    title = raw.get("title")
    if title is not None and not isinstance(title, str):
        problems.add(i, "The title is text.")
        return None
    title = (title or "").strip() or "Untitled"
    if len(title) > 300:
        problems.add(i, "A title is at most 300 characters.")
    html, markdown = raw.get("html"), raw.get("markdown")
    if html is not None and markdown is not None:
        problems.add(i, "Send html or markdown, not both.")
        return None
    body = html if html is not None else markdown
    if body is not None and not isinstance(body, str):
        problems.add(i, "The page's html or markdown is text.")
        return None
    if body is not None and len(body) > max_html:
        problems.add(i, f"A page is at most {max_html // 1_000_000} MB.")
        return None
    parent, parent_id = None, None
    raw_parent = raw.get("parent")
    if raw_parent is not None and not isinstance(raw_parent, str):
        problems.add(i, "The parent is a ref from this call or a page's id.")
    elif raw_parent and raw_parent.strip():
        name = raw_parent.strip()
        if name in refs:
            parent = refs[name]
            if parent == i:
                problems.add(i, "A page can't go under itself.")
        else:
            parent_id = name
    return {"index": i, "ref": str(raw.get("ref") or "").strip() or None, "title": title,
            "html": to_html(html, markdown), "parent": parent, "parent_id": parent_id}  # fmt: skip


def _existing_parents(docs: Documents, plans: dict, problems: _Problems) -> dict[str, dict]:
    found: dict[str, dict] = {}
    for i, p in plans.items():
        pid = p["parent_id"]
        if not pid or pid in found:
            continue
        try:
            found[pid] = docs.get(pid, "editor")
        except DocsError:
            problems.add(i, f'No page "{pid}" here, and no item in this call has that ref.')
        except AccessError as exc:
            problems.add(i, str(exc))
    return found


def _space(docs: Documents, ref: str | None, existing: dict[str, dict],
           problems: _Problems) -> dict | None:  # fmt: skip
    try:
        if ref and ref.strip():
            return docs.space(ref, "editor")
        if existing:
            first = next(iter(existing.values()))
            return docs.space(first["space_id"], "editor")
        s = docs.default_space()
        if docs.access is not None:
            docs.access.need_space(s, "editor")
        return s
    except (DocsError, AccessError) as exc:
        problems.found.append({"index": None, "ref": None, "title": None, "error": str(exc)})
        return None


def _check_tree(i: int, plans: dict, problems: _Problems) -> None:
    seen, at = {i}, plans[i]["parent"]
    while at is not None:
        if at in seen:
            problems.add(i, "These pages go under each other in a loop.")
            return
        seen.add(at)
        if at not in plans:
            return
        at = plans[at]["parent"]


def _depth(p: dict, plans: dict) -> tuple[int, int]:
    depth, at = 0, p["parent"]
    while at is not None and at in plans and depth <= len(plans):
        depth, at = depth + 1, plans[at]["parent"]
    return depth, p["index"]


def _summary(p: dict, plans: dict) -> dict:
    parent = p["parent"]
    return {"index": p["index"], "ref": p["ref"], "title": p["title"],
            "parent": plans[parent]["ref"] if parent is not None else p["parent_id"]}  # fmt: skip
