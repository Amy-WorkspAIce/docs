"""Docs in the suite's one inbox (AMY-281, ADR-0023).

A person gets a notification when someone mentions them (``@username`` in a comment or in a
page), comments on a page they made, or replies in a comment thread they're part of. Each is
kept here and served at ``/api/inbox`` for Home; new ones reach their phone the way they chose
once in Home. Opening the page in Docs marks its notifications read, and resolving (or deleting)
a thread settles the thread's, both ways: nobody clears the same thing twice.

Only people who may see the page are told about it.
"""

import asyncio
import datetime as dt
import logging
import re
from pathlib import Path

from amy_common.identity import Actor, Identity
from amy_common.notify import Courier, Notices
from fastapi import HTTPException, Request

log = logging.getLogger(__name__)

MENTION = re.compile(r"(?<![\w@.])@([A-Za-z0-9][A-Za-z0-9._-]{1,31})")
EXCERPT = 240


def mentions(text: str) -> list[str]:
    out: list[str] = []
    for m in MENTION.finditer(text or ""):
        name = m.group(1).rstrip(".-_")
        if name and name.lower() not in (n.lower() for n in out):
            out.append(name)
    return out


def excerpt(text: str) -> str:
    one = " ".join((text or "").split())
    return one if len(one) <= EXCERPT else one[: EXCERPT - 1] + "…"


def thread_prefix(doc_id: str, thread: str) -> str:
    return f"doc:{doc_id}:t:{thread}:"


class DocsInbox:
    def __init__(self, data_dir: Path, identity: Identity, access, courier: Courier | None = None):
        self.identity = identity
        self.access = access
        self.notices = Notices(data_dir / "notices.db", "docs", courier=courier)

    def whoami(self, request: Request) -> str:
        a = request.state.actor
        if a.service or a.bot:
            raise HTTPException(403, "Notifications are for people.")
        return a.username

    def _can_see(self, doc: dict, name: str) -> Actor | None:
        actor = self.identity.user(name)
        if actor is None or actor.bot:
            return None
        return actor if self.access.page_role(doc, actor) else None

    async def _tell(self, name: str, kind: str, title: str, body: str, link: str, source: str,
                    group: str) -> bool:  # fmt: skip
        notice = await self.notices.add(name, kind, title, body, link=link, source=source,
                                        group=group)  # fmt: skip
        return notice is not None

    async def comment_added(self, doc: dict, comment: dict, thread: list[dict]) -> int:
        """Who hears about a new comment: people it mentions, the page's maker, and the others
        in the thread. One notification each, the strongest reason first."""
        author = comment["author"]
        title = doc["title"]
        link = f"/d/{doc['id']}?comment={comment['thread']}"
        text = excerpt(comment["body"])
        source = thread_prefix(doc["id"], comment["thread"]) + comment["id"]
        told: set[str] = {author.lower()}
        sent = 0
        reasons: list[tuple[str, str, str]] = []
        for name in mentions(comment["body"]):
            reasons.append((name, "mention", f"{author} mentioned you in {title}"))
        owner = doc.get("created_by") or ""
        if owner and owner not in ("you", "amy"):
            reasons.append((owner, "comment", f"{author} commented on {title}"))
        for c in thread:
            if c["id"] != comment["id"]:
                reasons.append((c["author"], "reply", f"{author} replied about {title}"))
        for name, kind, line in reasons:
            if name.lower() in told:
                continue
            actor = self._can_see(doc, name)
            if actor is None:
                continue
            told.add(name.lower())
            sent += await self._tell(actor.username, kind, line, text, link, source, doc["id"])
        return sent

    async def page_saved(self, doc: dict, before_text: str, author: str) -> int:
        """People newly ``@mentioned`` in a page's text (once a day per page at most)."""
        added = {n.lower(): n for n in mentions(doc.get("text") or "")}
        for n in mentions(before_text or ""):
            added.pop(n.lower(), None)
        sent = 0
        day = dt.date.today().isoformat()
        for name in added.values():
            if name.lower() == (author or "").lower():
                continue
            actor = self._can_see(doc, name)
            if actor is None:
                continue
            around = _around(doc.get("text") or "", name)
            sent += await self._tell(
                actor.username, "mention", f"{author} mentioned you in {doc['title']}", around,
                f"/d/{doc['id']}", f"doc:{doc['id']}:m:{actor.username.lower()}:{day}", doc["id"],
            )  # fmt: skip
        return sent

    def watch(self, doc: dict, before_text: str | None, author: str) -> None:
        """For ``Documents.save``: look for new mentions without holding up the save."""
        if before_text is None:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        task = loop.create_task(self.page_saved(doc, before_text, author))
        task.add_done_callback(_log_failure)

    def opened(self, doc_id: str, name: str) -> None:
        self.notices.read_prefix(f"doc:{doc_id}:", name)

    def thread_settled(self, doc_id: str, thread: str) -> None:
        self.notices.close_prefix(thread_prefix(doc_id, thread))

    def comment_gone(self, doc_id: str, comment_id: str) -> None:
        """A deleted reply settles its own notifications; a deleted thread, all of them."""
        self.notices.close_prefix(thread_prefix(doc_id, comment_id))
        for source in self.notices.open_sources(f"doc:{doc_id}:t:"):
            if source.endswith(f":{comment_id}"):
                self.notices.close(source)


def _around(text: str, name: str) -> str:
    at = text.lower().find(f"@{name.lower()}")
    if at < 0:
        return ""
    start = max(0, at - 80)
    return excerpt(("…" if start else "") + text[start : at + 160])


def _log_failure(task: asyncio.Task) -> None:
    if not task.cancelled() and task.exception() is not None:
        log.warning("Couldn't send a mention notification: %s", task.exception())
