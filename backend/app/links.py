"""Docs' side of links shown both ways (AMY-264), meeting notes that follow their event
(AMY-266) and sharing that follows the work (AMY-272).

**Links pages hold.** Web addresses in a page (a task, an event, a sheet or a deck), and a
meeting page's event, are reported to the hub (``amy_common.links``) a moment after the page is
saved, with who may see the page, so the task or event shows "Linked from: Plan · Docs".

**Links to pages.** A task, an event or another page that links to a page shows under it.

**Meeting notes follow their event.** When a meeting's event changes in Calendar, the hub tells
Docs, which reads the event again (as the page's owner) and keeps the page's meeting in step:
its title, time and guests, a note when it moved (from when) or was cancelled, and the guests
added later can open the notes, shared as editors like the guests from the start.

**Sharing.** The hub asks, as the person sharing, which pages someone can't open yet and shares
them; a space or page's share dialog asks which linked items elsewhere it should offer.
"""

import asyncio
import logging
import time

import httpx
from amy_common.identity import Actor
from amy_common.links import LinkClient, LinkHooks, urls_in

from app.access import AccessError

log = logging.getLogger(__name__)

SCAN_SECONDS = 15.0
HEAL_SECONDS = 15 * 60


class DocLinks:
    def __init__(
        self, docs, client: LinkClient, calendar: tuple[str | None, str | None], http
    ) -> None:
        self.docs = docs
        self.db = docs.db
        self.access = docs.access
        self.client = client
        url, key = calendar
        self.calendar = (url.rstrip("/"), key) if url and key else None
        self.http = http
        self.since = 0.0

    def _space_people(self, space: dict | None) -> set[str]:
        if not space:
            return set()
        people = {s["username"] for s in self.access.shares("space", space["id"])}
        if space.get("owner"):
            people.add(space["owner"])
        return people

    def visible_to(self, doc: dict) -> list[str] | None:
        if self.access is None or not self.access.accounts:
            return None
        people = self._space_people(self.db.space(doc.get("space_id")))
        for pid in [doc["id"], *(a["id"] for a in self.db.ancestors(doc["id"]))]:
            people |= {s["username"] for s in self.access.shares("page", pid)}
        return sorted(people)

    def item(self, doc: dict) -> dict:
        targets = urls_in(doc.get("html"))
        meeting = self.db.meeting(doc["id"])
        if meeting:
            targets.insert(0, {"app": "calendar", "id": meeting["event"], "label": "notes"})
        return {
            "title": doc["title"] or "Untitled",
            "kind": "page",
            "open": f"/d/{doc['id']}",
            "visible_to": self.visible_to(doc),
            "targets": targets,
        }

    def _changed_since(self, since: float) -> list[dict]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM documents WHERE updated_at > ? OR deleted_at > ?", (since, since)
            ).fetchall()
        return [dict(r) for r in rows]

    def all_items(self) -> list[dict]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT d.* FROM documents d WHERE d.deleted_at IS NULL AND (d.html LIKE '%http%' "
                "OR d.id IN (SELECT document_id FROM meetings))"
            ).fetchall()
        out = []
        for r in rows:
            item = self.item(dict(r))
            if item["targets"]:
                out.append({"id": r["id"], **item})
        return out

    async def _send(self, doc: dict) -> None:
        if doc.get("deleted_at"):
            await self.client.forget(doc["id"])
        else:
            await self.client.report(doc["id"], **self.item(doc))
        await self.client.changed(doc["id"])

    async def scan(self) -> int:
        """Send what changed since the last look. Returns how many pages."""
        start = time.time()
        docs = self._changed_since(self.since)
        for doc in docs:
            try:
                await self._send(doc)
            except Exception:
                log.exception("Couldn't send links for page %s", doc["id"])
        self.since = start - 1
        return len(docs)

    async def run(self) -> None:
        if not self.client.managed:
            return
        healed = 0.0
        self.since = time.time()
        while True:
            now = time.time()
            try:
                if now - healed > HEAL_SECONDS:
                    healed = now
                    await self.client.report_all(self.all_items())
                else:
                    await self.scan()
            except Exception:
                log.exception("Couldn't send page links")
            await asyncio.sleep(SCAN_SECONDS)

    def hooks(self) -> LinkHooks:
        return LinkHooks(
            can_see=self._can_see,
            on_changed=self.on_changed,
            describe=self._describe,
            share=self._share,
            shared_ids=self._shared_ids,
            on_ask=self._ask,
        )

    async def _ask(self, doc_id: str, person: str) -> str | None:
        """Someone who can't open a page asks its space's owner to share it (AMY-272)."""
        doc = self.db.get(doc_id)
        space = self.db.space(doc.get("space_id")) if doc else None
        owner = (space or {}).get("owner")
        if not doc or not owner or owner.lower() == person.lower():
            return None
        inbox = getattr(self, "inbox", None)
        if inbox is not None:
            title = doc["title"] or "Untitled"
            await inbox.notices.add(
                owner,
                "access",
                f"{person} asks to open {title}",
                "Share it from its Share button if they should see it.",
                link=f"/d/{doc_id}",
                source=f"access:{doc_id}:{person.lower()}",
            )
        return owner

    def _can_see(self, doc_id: str) -> bool:
        doc = self.db.get(doc_id)
        return bool(doc and self.access.page_role(doc))

    async def on_changed(self, target_app: str, target_id: str, items: list[str], by: str) -> None:
        if target_app != "calendar":
            return
        for doc_id in set(items) | set(self.db.meeting_docs(target_id)):
            await self.follow(doc_id)

    async def _event(self, event_id: str, as_person: str | None) -> tuple[int, dict]:
        url, key = self.calendar or ("", "")
        headers = {"Authorization": f"Bearer {key}"}
        if as_person:
            headers["X-Amy-As"] = as_person
        resp = await self.http().get(f"{url}/api/events/{event_id}", headers=headers, timeout=4)
        return resp.status_code, (resp.json() if resp.status_code == 200 else {})

    async def follow(self, doc_id: str) -> dict | None:
        """Bring a meeting page's event up to date from Calendar (AMY-266)."""
        m = self.db.meeting(doc_id)
        doc = self.db.get(doc_id)
        if m is None or doc is None or self.calendar is None:
            return m
        space = self.db.space(doc.get("space_id")) or {}
        owner = space.get("owner") or None
        try:
            status, e = await self._event(m["event"], owner)
        except (httpx.HTTPError, ValueError):
            self.db.follow_meeting(doc_id, {})
            return m
        if status == 404:
            if m.get("status") != "cancelled":
                self.db.follow_meeting(doc_id, {"status": "cancelled"})
            return self.db.meeting(doc_id)
        if status != 200:
            self.db.follow_meeting(doc_id, {})
            return m
        fields: dict = {"title": e.get("title") or m["title"], "status": ""}
        guests = [a["username"] for a in e.get("attendees") or [] if a.get("username")]
        fields["guests"] = guests
        if not m.get("occurrence"):
            start = str(e.get("start") or m["start"])
            if start[:16] != (m.get("start") or "")[:16]:
                fields["was"] = m.get("was") or m["start"]
                fields["status"] = "moved"
            elif m.get("status") == "moved":
                fields["status"] = "moved"
            fields.update(
                start=start,
                end=str(e.get("end") or ""),
                all_day=bool(e.get("all_day")),
                tz=str(e.get("tz") or ""),
            )
        self.db.follow_meeting(doc_id, fields)
        self.share_with_guests(doc, guests)
        return self.db.meeting(doc_id)

    def share_with_guests(self, doc: dict, guests: list[str]) -> int:
        """The meeting's guests open its notes, as editors, like the people it was made with."""
        if self.access is None or not self.access.accounts:
            return 0
        space = self.db.space(doc.get("space_id")) or {}
        owner = space.get("owner")
        have = {s["username"].lower() for s in self.access.shares("page", doc["id"])}
        n = 0
        for name in guests:
            if not name or name.lower() in have or (owner and name.lower() == owner.lower()):
                continue
            if not self.access.id.is_user(name):
                continue
            self.access.id.set_share(
                "page", doc["id"], name, "editor", owner or "calendar", owner=owner
            )
            n += 1
        return n

    def _describe(self, ids: list[str], person: str) -> list[dict]:
        them = Actor(person, "member")
        out = []
        for doc_id in ids:
            doc = self.db.get(doc_id)
            if doc is None or not self.access.page_role(doc):
                continue
            space = self.db.space(doc.get("space_id"))
            can_share = bool(space) and self.access.space_role(space) == "owner"
            out.append(
                {
                    "id": doc_id,
                    "title": doc["title"] or "Untitled",
                    "kind": "page",
                    "can_share": can_share,
                    "person_sees": bool(self.access.page_role(doc, them)),
                }
            )
        return out

    def _share(self, ids: list[str], person: str, role: str) -> int:
        them = Actor(person, "member")
        n = 0
        for doc_id in ids:
            doc = self.db.get(doc_id)
            if doc is None or self.access.page_role(doc, them):
                continue
            try:
                self.access.share("page", doc, person, role)
                n += 1
            except AccessError:
                continue
        return n

    def _shared_ids(self, ids: list[str]) -> list[str]:
        out: list[str] = []
        for ref in ids:
            if ref.startswith("space:"):
                space = self.db.space(ref.removeprefix("space:"))
                if space and self.access.space_role(space) == "owner":
                    with self.db.connect() as conn:
                        rows = conn.execute(
                            "SELECT id FROM documents WHERE space_id = ? AND deleted_at IS NULL",
                            (space["id"],),
                        ).fetchall()
                    out += [r["id"] for r in rows]
            else:
                doc = self.db.get(ref)
                space = self.db.space(doc.get("space_id")) if doc else None
                if doc and space and self.access.space_role(space) == "owner":
                    out += [ref, *self.db.below(ref)]
        return out[:500]
