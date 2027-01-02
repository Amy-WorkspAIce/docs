"""Document operations shared by the web API and Amy's tools: spaces, pages in a tree,
access checks (app.access) and change events."""

import asyncio
import re
from collections import defaultdict

from amy_common.files import FileError, sort_rows

from app import convert, meeting, suggest
from app.access import Access, AccessError, Visible, current
from app.db import Database

KEY = re.compile(r"^[A-Z][A-Z0-9]{1,9}$")
MANAGE_SCOPE = "spaces:admin"

ALL = "*"


class Events:
    """Change notices for open editors and document lists (server-sent events)."""

    def __init__(self):
        self.queues: dict[str, set[asyncio.Queue]] = defaultdict(set)

    def publish(self, doc_id: str, event: dict) -> None:
        for channel in (doc_id, ALL):
            for q in list(self.queues.get(channel, ())):
                if not q.full():
                    q.put_nowait({"document": doc_id, **event})

    def subscribe(self, channel: str) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=100)
        self.queues[channel].add(q)
        return q

    def unsubscribe(self, channel: str, q: asyncio.Queue) -> None:
        self.queues[channel].discard(q)
        if not self.queues[channel]:
            self.queues.pop(channel, None)


class DocsError(ValueError):
    """Shown to the user (HTTP 400, or 404 when it starts with "No ")."""


class Documents:
    def __init__(self, db: Database, events: Events, access: Access | None = None):
        self.db = db
        self.events = events
        self.access = access
        self.listeners: list = []
        self.text_watchers: list = []
        self.inbox = None

    def _changed(self, doc: dict, kind: str = "changed", client: str | None = None,
                 before: dict | None = None) -> None:  # fmt: skip
        event = {"type": kind, "version": doc.get("version"), "by": doc.get("updated_by", "you"),
                 "client": client, "space": doc.get("space_id")}  # fmt: skip
        self.events.publish(doc["id"], event)
        if before is not None:
            event = {**event, "base_version": before["version"], "base_html": before["html"]}
        for listener in self.listeners:
            listener(doc["id"], event)

    def by(self) -> str:
        return self.access.by() if self.access else "you"

    async def commented(self, doc: dict, comment: dict) -> None:
        """Tell the people a new comment concerns, through the suite's inbox (AMY-281)."""
        if self.inbox is None:
            return
        thread = [c for c in self.db.comments(doc["id"]) if c["thread"] == comment["thread"]]
        await self.inbox.comment_added(doc, comment, thread)

    def settled(self, doc_id: str, thread: str) -> None:
        if self.inbox is not None:
            self.inbox.thread_settled(doc_id, thread)

    def suggester(self) -> str:
        """Who a suggestion is credited to: Amy for the API key (chat), else the person or bot
        making it, so the review panel says whose words they are."""
        return "amy" if current().service else self.by()

    def visible(self) -> Visible | None:
        return self.access.visible() if self.access else None

    def can_see(self, doc: dict, vis: Visible | None = None) -> bool:
        return self.access.can_see(doc, vis if vis is not None else self.visible()) \
            if self.access else True  # fmt: skip

    def need(self, doc: dict, role: str = "viewer") -> str:
        return self.access.need_page(doc, role) if self.access else "owner"

    def ensure_default(self) -> None:
        """Before accounts, documents live in one space ("My documents"); documents from
        older versions (no space yet) are put there."""
        spaces = self.db.spaces() + self.db.spaces(archived=True)
        home = next((s for s in spaces if s["owner"] is None and s["personal"]), None)
        orphans = [d for d in self.db.list_documents(limit=1_000_000) + self.db.list_documents(
            trash=True, limit=1_000_000) if not d.get("space_id")]  # fmt: skip
        if home is None and (orphans or not spaces):
            owner = self.access.id.owner() if self.access else None
            home = self.personal_space(owner) if owner else None
            if home is None:
                key = self._free_key("ME")
                home = self.db.insert_space(key, "My documents", "Your own documents.", owner, True)
        if home is not None:
            for d in orphans:
                self.db.place(d["id"], home["id"], None, d.get("position") or 0)

    def claim(self, username: str) -> None:
        """The first admin to sign in gets what was made before accounts."""
        for s in self.db.spaces() + self.db.spaces(archived=True):
            if s["owner"] is None:
                self.db.update_space(s["id"], {"owner": username})

    def _free_key(self, base: str) -> str:
        base = re.sub(r"[^A-Z0-9]", "", base.upper())
        if not base or not base[0].isalpha():
            base = "S" + base
        base = base[:8] if len(base) >= 2 else base + "X"
        key, n = base, 1
        while self.db.space(key):
            n += 1
            key = f"{base[: 10 - len(str(n))]}{n}"
        return key

    def personal_space(self, username: str | None) -> dict | None:
        if not username:
            return None
        for s in self.db.spaces():
            if s["personal"] and s["owner"] and s["owner"].lower() == username.lower():
                return s
        return None

    def ensure_personal(self, username: str) -> dict:
        """Someone's own space, made the first time they sign in."""
        s = self.personal_space(username)
        if s is None:
            s = self.db.insert_space(self._free_key(username), "My documents",
                                     "Your own documents.", username, True)  # fmt: skip
            self._space_changed(s)
        return s

    def default_space(self) -> dict:
        """Where a new document without a space goes: your own space."""
        me = self.access.me() if self.access else "me"
        s = self.personal_space(me)
        if s is None:
            s = next((x for x in self.db.spaces() if x["personal"] and x["owner"] is None), None)
        if s is None and self.access is not None and me != "me" and not current().bot:
            s = self.ensure_personal(me)
        if s is None:
            vis = self.visible()
            for x in self.db.spaces():
                if vis is None or vis.spaces.get(x["id"]) in ("owner", "editor"):
                    return x
            raise DocsError("No space to put it in: pick a space you can edit.")
        return s

    def _space_changed(self, space: dict, kind: str = "space") -> None:
        self.events.publish(space["id"], {"type": kind, "space": space["id"]})

    def spaces(self, archived: bool = False) -> list[dict]:
        vis = self.visible()
        out = []
        for s in self.db.spaces(archived):
            role = "owner" if vis is None else vis.spaces.get(s["id"])
            if role:
                out.append({**s, "personal": bool(s["personal"]), "role": role})
        return out

    def space(self, ref: str, need: str = "viewer") -> dict:
        s = self.db.space((ref or "").strip())
        if s is not None and self.access is not None:
            try:
                role = self.access.need_space(s, need)
            except AccessError as exc:
                if exc.status != 404:
                    raise
                s = None
            else:
                return {**s, "personal": bool(s["personal"]), "role": role}
        if s is None:
            keys = ", ".join(f'{x["key"]} ("{x["name"]}")' for x in self.spaces())
            raise DocsError(f'No space "{ref}". Spaces: {keys or "none yet"}.')
        return {**s, "personal": bool(s["personal"]), "role": "owner"}

    def create_space(self, key: str, name: str, description: str = "") -> dict:

        actor = current()
        key = (key or "").strip().upper()
        if not KEY.match(key):
            raise DocsError("A space key is 2-10 letters or digits, starting with a letter "
                            "(like ENG).")  # fmt: skip
        if self.db.space(key):
            raise DocsError(f"There is already a space with the key {key}.")
        if self.access is not None:
            self.access.id.bot_may_create(actor, key, "space", admin=MANAGE_SCOPE)
        owner = None
        if self.access is not None:
            owner = self.access.id.owner() if actor.service else actor.username
            if actor.bot and MANAGE_SCOPE not in (actor.scopes or ()):
                owner = self.access.id.sponsor_of(actor.username)
        s = self.db.insert_space(key, (name or "").strip()[:120] or key,
                                 (description or "")[:5000], owner)  # fmt: skip
        shared = None
        if self.access is not None:
            ident = self.access.id
            for name, role in ident.bots_granted(key):
                if not ident.same(name, owner):
                    ident.set_share("space", s["id"], name, role, "hub", owner)
            shared = ident.share_bot_made("space", s["id"], actor, owner=owner)
        self._space_changed(s)
        out = {**s, "personal": False, "role": "owner"}
        return out | {"shared_with": shared} if shared else out

    def update_space(self, ref: str, fields: dict) -> dict:
        s = self.space(ref, "owner")
        clean: dict = {}
        if fields.get("name") is not None:
            clean["name"] = str(fields["name"]).strip()[:120] or s["key"]
        if fields.get("description") is not None:
            clean["description"] = str(fields["description"])[:5000]
        if "home_id" in fields:
            home = fields["home_id"]
            if home:
                d = self.db.get(home)
                if d is None or d.get("space_id") != s["id"]:
                    raise DocsError("The home page has to be a page in this space.")
            clean["home_id"] = home or None
        if fields.get("archived") is not None:
            import time

            clean["archived_at"] = time.time() if fields["archived"] else None
        if not clean:
            return s
        new = self.db.update_space(s["id"], clean)
        self._space_changed(new)
        return {**new, "personal": bool(new["personal"]), "role": s["role"]}

    def tree(self, ref: str) -> dict:
        """A space and its pages ({id, title, parent_id, position}), as far as you can see.
        Pages you see without their parent appear at the top."""
        s = self.space(ref, "guest")
        pages = self.db.pages(s["id"])
        if s["role"] == "guest":
            vis = self.visible()
            pages = [p for p in pages if vis is None or p["id"] in vis.pages]
            ids = {p["id"] for p in pages}
            pages = [{**p, "parent_id": p["parent_id"] if p["parent_id"] in ids else None}
                     for p in pages]  # fmt: skip
        return {"space": s, "pages": pages}

    def get(self, doc_id: str, need: str = "viewer", deleted: bool = False) -> dict:
        doc = self.db.get(doc_id, deleted=deleted)
        if doc is None:
            raise DocsError("No such document")
        if self.access is not None:
            try:
                role = self.access.need_page(doc, need)
            except AccessError as exc:
                if exc.status == 404:
                    raise DocsError("No such document") from None
                raise
        else:
            role = "owner"
        return {**doc, "role": role}

    def place_of(self, doc: dict) -> dict:
        """Where a page is: its space, the pages above it, and the pages under it."""
        space = self.db.space(doc.get("space_id"))
        vis = self.visible()
        kids = [p for p in self.db.pages(doc["space_id"]) if p["parent_id"] == doc["id"]] \
            if doc.get("space_id") else []  # fmt: skip
        if vis is not None:
            role = vis.spaces.get(doc.get("space_id") or "")
            if role in (None, "guest"):
                kids = [k for k in kids if k["id"] in vis.pages]
        crumbs = self.db.ancestors(doc["id"])
        if vis is not None and vis.spaces.get(doc.get("space_id") or "") in (None, "guest"):
            crumbs = [c for c in crumbs if c["id"] in vis.pages]
        return {
            "space": {k: space[k] for k in ("id", "key", "name", "personal", "owner", "home_id")}
            if space
            else None,
            "ancestors": crumbs,
            "children": [{"id": k["id"], "title": k["title"]} for k in kids],
        }

    def create(self, title: str, html: str, author: str | None = None, note: str = "",
               space: str | None = None, parent: str | None = None) -> dict:  # fmt: skip
        author = author or self.by()
        if parent:
            p = self.get(parent, "editor")
            space_id = p["space_id"]
        else:
            s = self.space(space, "editor") if space else self.default_space()
            if self.access is not None and not space:
                self.access.need_space(s, "editor")
            space_id = s["id"]
        doc = self.db.create(
            title.strip() or "Untitled",
            html,
            convert.plain_text(suggest.accepted(html)),
            author,
            note,
            space_id=space_id,
            parent_id=parent or None,
        )
        self._changed(doc, "created")
        return doc

    def save(self, doc_id: str, client: str | None = None, **fields) -> dict:
        """Change a document (see Database.save); raises KeyError or Conflict. ``client`` is
        the editor (co-editing connection) that made the change, if any. Check access first."""
        if fields.get("html") is not None:
            fields["text"] = convert.plain_text(suggest.accepted(fields["html"]))
        if fields.get("title") is not None:
            fields["title"] = fields["title"].strip() or "Untitled"
        fields.setdefault("author", self.by())
        outside = fields.get("html") is not None and client is None and self.listeners
        watch = fields.get("html") is not None and self.text_watchers
        before = self.db.get(doc_id) if outside or watch else None
        doc = self.db.save(doc_id, **fields)
        self._changed(doc, client=client, before=before if outside else None)
        for watcher in self.text_watchers if watch else []:
            watcher(doc, (before or {}).get("text", ""), fields["author"])
        return doc

    def move(self, doc_id: str, space: str | None = None, parent: str | None = None,
             index: int | None = None) -> dict:  # fmt: skip
        """Put a page under another page (or at the top of a space), at an index among its
        new siblings (the end when None). The pages under it move with it."""
        doc = self.get(doc_id, "editor")
        if parent:
            p = self.get(parent, "editor")
            if p["id"] == doc["id"] or p["id"] in self.db.below(doc["id"]):
                raise DocsError("A page can't go under itself or a page under it.")
            space_id = p["space_id"]
        elif space:
            space_id = self.space(space, "editor")["id"]
        else:
            space_id = doc["space_id"]
            s = self.db.space(space_id)
            if self.access is not None and s is not None:
                self.access.need_space(s, "editor")
        if space_id != doc["space_id"] and self.access is not None:
            old = self.db.space(doc["space_id"])
            if old is not None and self.access.space_role(old) not in ("owner", "editor"):
                raise AccessError("Moving a page to another space needs edit access to both.")
        sibs = [x for x in self.db.siblings(space_id, parent or None) if x["id"] != doc["id"]]
        at = len(sibs) if index is None else max(0, min(int(index), len(sibs)))
        order = [x["id"] for x in sibs]
        order.insert(at, doc["id"])
        for i, pid in enumerate(order):
            if pid == doc["id"]:
                self.db.place(pid, space_id, parent or None, float(i + 1))
            else:
                with self.db.connect() as conn:
                    conn.execute("UPDATE documents SET position = ? WHERE id = ?",
                                 (float(i + 1), pid))  # fmt: skip
        moved = self.db.get(doc["id"])
        self._changed(moved, "moved")
        if space_id != doc["space_id"]:
            self.events.publish(doc["id"], {"type": "moved", "space": doc["space_id"]})
        return moved

    def trash(self, doc_id: str) -> list[str]:
        doc = self.get(doc_id, "editor")
        ids = self.db.trash(doc_id)
        for i in ids:
            self.events.publish(i, {"type": "deleted", "space": doc.get("space_id")})
        return ids

    def untrash(self, doc_id: str) -> list[str]:
        doc = self.get(doc_id, "editor", deleted=True)
        if doc.get("deleted_at") is None:
            return []
        ids = self.db.untrash(doc_id)
        for i in ids:
            self.events.publish(i, {"type": "created", "space": doc.get("space_id")})
        return ids

    def purge(self, doc_id: str) -> bool:
        doc = self.get(doc_id, "viewer", deleted=True)
        space = self.db.space(doc.get("space_id"))
        if self.access is not None and space is not None:
            if self.access.space_role(space) != "owner":
                raise AccessError("Only the space's owner can delete pages for good.")
        return self.db.purge(doc_id)

    def listing(self, q: str = "", trash: bool = False, space: str | None = None,
                limit: int = 500, sort: str | None = None,
                direction: str | None = None) -> list[dict]:  # fmt: skip
        """Documents you can see: recent first, or matching a search, or in the files API's
        order with ``sort`` and ``direction``, the same as Home's Files page (AMY-212)."""
        vis = self.visible()
        sid = self.space(space, "guest")["id"] if space else None
        if q.strip() and not trash:
            found = self.db.search(q, limit=2000)
            rows = [{**{k: v for k, v in d.items() if k != "text"}, "preview": d["text"][:200]}
                    for d in found]  # fmt: skip
        else:
            wide = vis or sort
            rows = self.db.list_documents(trash=trash, limit=100_000 if wide else limit)
        out = []
        for d in rows:
            if sid and d.get("space_id") != sid:
                continue
            if not self.can_see(d, vis):
                continue
            if trash and self.access is not None and self.access.page_role(d) not in (
                "owner", "editor"):  # fmt: skip
                continue
            out.append(d)
            if len(out) >= limit and not sort:
                break
        try:
            return sort_rows(out, sort, direction)[:limit]
        except FileError as exc:
            raise DocsError(str(exc)) from None

    def meeting_notes(self, m: dict, author: str | None = None) -> tuple[dict, bool]:
        """The notes page of a Calendar meeting (AMY-220): the first one you can see, else a new
        one in your default space, started with when and who. Returns it and whether it's new."""
        for doc_id in self.db.meeting_pages(m["event"], m.get("occurrence") or ""):
            doc = self.db.get(doc_id)
            if doc and self.can_see(doc):
                return doc, False
        doc = self.create(meeting.title_of(m), meeting.page(m), author, "Meeting notes")
        self.db.link_meeting(doc["id"], m)
        return doc, True

    def find(self, ref: str) -> dict | None:
        """A document you can see, by id, or by title (exact, then a unique partial match)."""
        ref = ref.strip()
        if not ref:
            return None
        doc = self.db.get(ref)
        if doc and self.can_see(doc):
            return doc
        wanted = ref.lower().strip("\"'“”")
        docs = self.listing(limit=100_000)
        exact = [d for d in docs if d["title"].lower() == wanted]
        partial = [d for d in docs if wanted in d["title"].lower()]
        match = exact[:1] or (partial if len(partial) == 1 else [])
        return self.db.get(match[0]["id"]) if match else None
