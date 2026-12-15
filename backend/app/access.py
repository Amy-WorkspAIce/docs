"""Who can see and change what in Docs (ADR-0016). Sign-in, sessions, service keys and shares
come from ``amy_common.identity``; the rules for spaces and pages are here.

- A **space** belongs to its owner, who shares it with people (or everyone signed in) as
  **viewer** (read and comment) or **editor** (write, add, move and trash pages). Only the
  owner renames it, shares it, gives it away and empties pages from the trash for good.
- A **page** gets its space's access. A page can also be shared on its own: the person then
  sees that page and the pages under it, but not the rest of the space ("guest" of the space:
  they see its name only).
- The space's owner shares its pages. A service key (a bot) is given spaces, like a person.
- The API key is the service: it sees and changes everything.
"""

from dataclasses import dataclass

from amy_common.identity import (
    EVERYONE,
    RANK,
    SERVICE,
    AccessError,
    Actor,
    Identity,
    better,
    current,
)

from app.db import Database

__all__ = ["SERVICE", "AccessError", "Actor", "Access", "Visible", "current"]


@dataclass
class Visible:
    spaces: dict[str, str]  # space id -> role (owner, editor, viewer, guest)
    pages: dict[str, str]  # page id -> role, for pages shared on their own (and under them)


class Access:
    def __init__(self, db: Database, identity: Identity):
        self.db = db
        self.id = identity

    # ---- who ----

    @property
    def accounts(self) -> bool:
        return self.id.accounts

    def me(self, actor: Actor | None = None) -> str:
        return self.id.me(actor)

    def by(self, actor: Actor | None = None) -> str:
        """The name a change is credited to: the person, the bot, or for the API key its owner
        ("you" before anyone signed in)."""
        actor = actor or current()
        if actor.service:
            return self.id.owner() or "you"
        return actor.username

    # ---- roles ----

    def _owns(self, item: dict, actor: Actor) -> bool:
        return self.id.same(item.get("owner"), actor.username)

    def _page_shares(self, actor: Actor) -> dict[str, str]:
        """Pages shared with the person on their own: page id -> role."""
        return self.id.shared_ids("page", actor.username)

    def space_role(self, space: dict, actor: Actor | None = None) -> str | None:
        """owner, editor, viewer, guest (sees only pages shared on their own) or None."""
        actor = actor or current()
        if actor.service or self._owns(space, actor):
            return "owner"
        role = self.id.shared_role("space", space["id"], actor.username)
        if role:
            return role
        shared = self._page_shares(actor)
        if shared and any(self._page_space(pid) == space["id"] for pid in shared):
            return "guest"
        return None

    def _page_space(self, page_id: str) -> str | None:
        d = self.db.get(page_id)
        return d.get("space_id") if d else None

    def page_role(self, doc: dict, actor: Actor | None = None) -> str | None:
        """owner (the space's owner), editor, viewer or None."""
        actor = actor or current()
        if actor.service:
            return "owner"
        role = None
        space = self.db.space(doc.get("space_id"))
        if space is not None:
            role = self.space_role(space, actor)
            if role == "guest":
                role = None
        shared = self._page_shares(actor)
        if shared:
            for pid in [doc["id"], *(a["id"] for a in self.db.ancestors(doc["id"]))]:
                if pid in shared:
                    role = better(role, shared[pid])
        return role

    def need_space(self, space: dict, need: str = "viewer", actor: Actor | None = None) -> str:
        role = self.space_role(space, actor)
        if role is None or (role == "guest" and need != "guest"):
            raise AccessError(f'No space "{space["key"]}" (or it isn\'t shared with you).', 404)
        if RANK[role] < RANK[need]:
            what = {"viewer": "see", "editor": "change", "owner": "manage"}[need]
            raise AccessError(f"You can only view {space['key']}; ask its owner if you need to "
                              f"{what} it.")  # fmt: skip
        return role

    def need_page(self, doc: dict, need: str = "viewer", actor: Actor | None = None) -> str:
        role = self.page_role(doc, actor)
        if role is None:
            raise AccessError("No such document (or it isn't shared with you).", 404)
        if RANK[role] < RANK[need]:
            what = {"editor": "change it", "owner": "do that"}[need]
            raise AccessError(f"You can only view this document; ask its owner if you need to "
                              f"{what}.")  # fmt: skip
        return role

    def visible(self, actor: Actor | None = None) -> Visible | None:
        """Everything the actor can see, or None for everything (the service)."""
        actor = actor or current()
        if actor.service:
            return None
        spaces: dict[str, str] = {}
        for s in self.db.spaces():
            if self._owns(s, actor):
                spaces[s["id"]] = "owner"
        for sid, role in self.id.shared_ids("space", actor.username).items():
            if spaces.get(sid) != "owner":
                spaces[sid] = better(spaces.get(sid), role)
        pages: dict[str, str] = {}
        for pid, role in self._page_shares(actor).items():
            for i in [pid, *self.db.below(pid)]:
                pages[i] = better(pages.get(i), role)
            sid = self._page_space(pid)
            if sid and sid not in spaces:
                spaces[sid] = "guest"
        return Visible(spaces, pages)

    def can_see(self, doc: dict, vis: Visible | None) -> bool:
        if vis is None:
            return True
        role = vis.spaces.get(doc.get("space_id") or "")
        return (role is not None and role != "guest") or doc["id"] in vis.pages

    # ---- sharing ----

    def share(self, kind: str, item: dict, username: str, role: str | None,
              actor: Actor | None = None) -> list[dict]:  # fmt: skip
        """Share a space, or one page, as viewer or editor (role None stops it). The space's
        owner shares both."""
        actor = actor or current()
        space = item if kind == "space" else self.db.space(item.get("space_id"))
        if space is None or self.space_role(space, actor) != "owner":
            if kind == "space":
                self.need_space(item, "viewer", actor)
            else:
                self.need_page(item, "viewer", actor)
            raise AccessError(f"Only the space's owner can share this {kind}.")
        if space.get("personal") and username.strip().lower() in ("everyone", "all", EVERYONE):
            raise AccessError("Your own space can't be shared with everyone; make a team "
                              "space for that.", 400)  # fmt: skip
        return self.id.set_share(kind, item["id"], username, role, self.me(actor),
                                 owner=space.get("owner"))  # fmt: skip

    def shares(self, kind: str, item_id: str) -> list[dict]:
        return self.id.shares(kind, item_id)

    def transfer(self, space: dict, username: str, actor: Actor | None = None) -> dict:
        """Give a space to someone else; the old owner keeps editor access."""
        actor = actor or current()
        if self.space_role(space, actor) != "owner":
            raise AccessError("Only the owner can give this space away.")
        user = self.id.user(username)
        if user is None or user.bot:
            raise AccessError(f"{username} hasn't signed in to Docs yet.", 400)
        old = space.get("owner")
        new = self.db.update_space(space["id"], {"owner": user.username, "personal": 0})
        self.id.set_share("space", space["id"], user.username, None, self.me(actor))
        if old and not self.id.same(old, user.username):
            self.id.set_share("space", space["id"], old, "editor", user.username,
                              owner=user.username)  # fmt: skip
        return new

    def shared_with_me(self, actor: Actor | None = None) -> dict:
        """Spaces and pages others shared with the actor."""
        actor = actor or current()
        out: dict[str, list] = {"spaces": [], "pages": []}
        seen: set[tuple[str, str]] = set()
        for r in self.id.shared_with(actor.username):
            k = (r["item_type"], r["item_id"])
            if k in seen:
                continue
            seen.add(k)
            meta = {"role": r["role"], "shared_by": r["created_by"], "shared_at": r["created_at"]}
            if r["item_type"] == "space":
                s = self.db.space(r["item_id"])
                if s and s["archived_at"] is None and not self._owns(s, actor):
                    out["spaces"].append({k: s[k] for k in ("id", "key", "name", "owner")} | meta)
            elif r["item_type"] == "page":
                d = self.db.get(r["item_id"])
                if d:
                    space = self.db.space(d.get("space_id")) or {}
                    out["pages"].append({"id": d["id"], "title": d["title"],
                                         "space": space.get("key"), "updated_at": d["updated_at"],
                                         **meta})  # fmt: skip
        return out
