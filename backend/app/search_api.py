"""Home's one search box and New menu for Docs (AMY-270, AMY-267): pages whose title or text
matches, with the line that shows why, and a new page made from Home."""

from amy_common.create import CreateError, CreateIn, create_router, created
from amy_common.identity import AccessError
from amy_common.search import search_item, search_router, snippet_around

from app import convert
from app.service import DocsError, Documents


def finder(docs: Documents):
    """``find(q, limit)`` for ``search_router``: the pages the person can see, best first."""

    def find(q: str, limit: int) -> list[dict]:
        rows = docs.listing(q, False, None, limit)
        spaces = {s["id"]: s["name"] for s in docs.spaces()}
        out = []
        for d in rows:
            full = docs.db.get(d["id"]) or {}
            where = spaces.get(d.get("space_id") or "", "")
            line = snippet_around(full.get("text") or d.get("preview") or "", q)
            out.append(search_item({"id": d["id"], "title": d.get("title") or "Untitled",
                                    "kind": "page", "snippet": line or where,
                                    "when": None, "open": f"/d/{d['id']}"}))  # fmt: skip
        return out

    return find


def search(docs: Documents, dependency):
    return search_router("Docs", finder(docs), dependency)


def create(docs: Documents, dependency):
    """A new page in your default space, its first paragraph from ``text``."""

    def make(kind: str, body: CreateIn) -> dict:
        try:
            doc = docs.create(body.title or "Untitled", convert.to_html(body.text or ""))
        except (DocsError, AccessError) as exc:
            raise CreateError(str(exc), getattr(exc, "status", 400)) from exc
        return created({"id": doc["id"], "title": doc["title"], "open": f"/d/{doc['id']}"})

    return create_router(["page"], make, dependency)
