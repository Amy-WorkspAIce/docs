"""Document operations shared by the web API and Amy's tools: storage plus change events."""

import asyncio
from collections import defaultdict

from app import convert
from app.db import Database

ALL = "*"  # the channel for "some document was created, changed or deleted"


class Events:
    """Change notices for open editors and document lists (server-sent events)."""

    def __init__(self):
        self.queues: dict[str, set[asyncio.Queue]] = defaultdict(set)

    def publish(self, doc_id: str, event: dict) -> None:
        for channel in (doc_id, ALL):
            for q in list(self.queues.get(channel, ())):
                if not q.full():  # a stalled listener misses events rather than stall us
                    q.put_nowait({"document": doc_id, **event})

    def subscribe(self, channel: str) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=100)
        self.queues[channel].add(q)
        return q

    def unsubscribe(self, channel: str, q: asyncio.Queue) -> None:
        self.queues[channel].discard(q)
        if not self.queues[channel]:
            self.queues.pop(channel, None)


class Documents:
    def __init__(self, db: Database, events: Events):
        self.db = db
        self.events = events

    def _changed(self, doc: dict, kind: str = "changed") -> None:
        self.events.publish(
            doc["id"],
            {"type": kind, "version": doc.get("version"), "by": doc.get("updated_by", "you")},
        )

    def create(self, title: str, html: str, author: str = "you", note: str = "") -> dict:
        doc = self.db.create(
            title.strip() or "Untitled", html, convert.plain_text(html), author, note
        )
        self._changed(doc, "created")
        return doc

    def save(self, doc_id: str, **fields) -> dict:
        """Change a document (see Database.save); raises KeyError or Conflict."""
        if fields.get("html") is not None:
            fields["text"] = convert.plain_text(fields["html"])
        if fields.get("title") is not None:
            fields["title"] = fields["title"].strip() or "Untitled"
        doc = self.db.save(doc_id, **fields)
        self._changed(doc)
        return doc

    def trash(self, doc_id: str) -> bool:
        if self.db.trash(doc_id):
            self.events.publish(doc_id, {"type": "deleted"})
            return True
        return False

    def untrash(self, doc_id: str) -> bool:
        if self.db.untrash(doc_id):
            self.events.publish(doc_id, {"type": "created"})
            return True
        return False

    def find(self, ref: str) -> dict | None:
        """A document by id, or by title (exact, then a unique partial match)."""
        ref = ref.strip()
        if not ref:
            return None
        doc = self.db.get(ref)
        if doc:
            return doc
        wanted = ref.lower().strip("\"'“”")
        docs = self.db.list_documents()
        exact = [d for d in docs if d["title"].lower() == wanted]
        partial = [d for d in docs if wanted in d["title"].lower()]
        match = exact[:1] or (partial if len(partial) == 1 else [])
        return self.db.get(match[0]["id"]) if match else None
