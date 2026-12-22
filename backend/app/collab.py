"""Real-time co-editing: a room per open document, relaying Yjs updates between editors.

The stored HTML stays the source of truth; the Yjs document only lives while someone has the
document open. The protocol is small and our own (one WebSocket per editor at
``/api/collab/{doc}``):

- The client's first message is JSON ``{"type": "auth", "key", "name", "color"}`` (browsers
  can't send headers on WebSockets, and a key in the URL would end up in logs). The key is the
  API key, a session or a service key; someone who can only view the document joins
  ``readonly``: they get the changes, but what they send is dropped, and they never seed or
  save.
- The server answers ``{"type": "welcome", "client", "leader", "seed", "seeded", "version",
  "name"}`` (``name``: the account's, for signed-in people; others see that, not a typed one),
  then the room's current state as a binary update.
- Binary frames: first byte 0 = a Yjs document update, 1 = an awareness update (cursors and
  names). The server merges document updates into its copy (pycrdt) so newcomers get the
  whole state, and relays both kinds to everyone else in the room.
- **Seeding**: the first editor into an empty room is told ``seed``: it loads the stored HTML
  into the editor, which writes it into the shared document. Others wait for it. If the seeder
  leaves first, the next editor is asked to seed.
- **Saving**: one editor is the ``leader`` and saves the document's HTML (the normal PUT, with
  its client id) a moment after changes; the others don't save. When the leader leaves, the
  next editor is promoted (``{"type": "leader"}``).
- **Changes from outside** (Amy's tools, a restore from History): the room's leader gets
  ``{"type": "reload", "version", "by", "base_version", "base_html"}`` and merges the change
  into the editor block by block (``base_html`` is what the change started from), so typing
  that wasn't saved yet stays. That change reaches every editor through Yjs. The PUTs the
  leader makes itself carry its client id, so they don't bounce back.
- **Restarts**: a room's Yjs state is kept in the database (``live_rooms``) a moment after
  changes and when the last editor leaves or the app stops. Each room has an ``epoch`` (sent
  in the welcome); after a restart the room comes back with the same epoch, so editors that
  kept writing while it was gone reconnect and send what they have, and Yjs merges it. A change
  from outside while no room is open makes the kept state stale, so it's dropped; editors
  that reconnect to a room with another epoch merge their offline changes as HTML instead.

If the WebSocket can't connect, editors fall back to saving with ``base_version`` and the
"changed while you were editing" banner.
"""

import asyncio
import contextlib
import json
import logging
import time
import uuid
from dataclasses import dataclass, field

from fastapi import WebSocket, WebSocketDisconnect
from pycrdt import Doc

log = logging.getLogger(__name__)

DOC_UPDATE, AWARENESS = 0, 1
AUTH_TIMEOUT = 10
MAX_FRAME = 8_000_000
KEEP_DELAY = 2
KEEP_DAYS = 30


@dataclass
class Peer:
    id: str
    ws: WebSocket
    name: str
    awareness: bytes | None = None
    editor: bool = True


@dataclass
class Room:
    doc_id: str
    ydoc: Doc = field(default_factory=Doc)
    peers: dict[str, Peer] = field(default_factory=dict)
    leader: str | None = None
    seeder: str | None = None
    seeded: bool = False
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    epoch: str = field(default_factory=lambda: uuid.uuid4().hex)
    unkept: bool = False
    stale: bool = False
    keeper: asyncio.Task | None = None


class Collab:
    def __init__(self, docs, api_key: str, identity=None):
        self.docs = docs
        self.api_key = api_key
        self.identity = identity
        self.rooms: dict[str, Room] = {}
        docs.listeners.append(self._changed)
        docs.db.prune_live_rooms(time.time() - KEEP_DAYS * 86400)

    def clients(self, doc_id: str) -> set[str]:
        room = self.rooms.get(doc_id)
        return set(room.peers) if room else set()

    async def serve(self, ws: WebSocket, doc_id: str) -> None:
        await ws.accept()
        try:
            hello = json.loads(await asyncio.wait_for(ws.receive_text(), AUTH_TIMEOUT))
        except (TimeoutError, ValueError, WebSocketDisconnect, KeyError):
            await _close(ws, 4401, "Send the API key first")
            return
        key = str(hello.get("key") or "") if isinstance(hello, dict) else ""
        is_auth = isinstance(hello, dict) and hello.get("type") == "auth"
        actor = self._actor(key) if is_auth else None
        if actor is None:
            await _close(ws, 4401, "Invalid API key, or your sign-in expired")
            return
        doc = self.docs.db.get(doc_id)
        role = self._role(doc, actor) if doc is not None else None
        if role is None:
            await _close(ws, 4404, "No such document")
            return

        name = str(hello.get("name") or "Someone")[:40] if actor.service else actor.username
        peer = Peer(uuid.uuid4().hex[:12], ws, name, editor=role in ("owner", "editor"))
        room = self.rooms.get(doc_id) or self._open(doc_id)
        async with room.lock:
            room.peers[peer.id] = peer
            if room.leader is None and peer.editor:
                room.leader = peer.id
            seed = peer.editor and not room.seeded and room.seeder is None
            if seed:
                room.seeder = peer.id
            await ws.send_text(json.dumps({
                "type": "welcome", "client": peer.id, "leader": room.leader == peer.id,
                "seed": seed, "seeded": room.seeded, "version": doc["version"],
                "readonly": not peer.editor, "name": peer.name, "epoch": room.epoch,
            }))  # fmt: skip
            if room.seeded:
                await ws.send_bytes(bytes([DOC_UPDATE]) + room.ydoc.get_update())
            for other in room.peers.values():
                if other.id != peer.id and other.awareness:
                    await ws.send_bytes(bytes([AWARENESS]) + other.awareness)
        try:
            while True:
                msg = await ws.receive()
                if msg["type"] == "websocket.disconnect":
                    break
                data = msg.get("bytes")
                if not data or len(data) > MAX_FRAME:
                    continue
                kind, payload = data[0], data[1:]
                if kind == DOC_UPDATE:
                    if not peer.editor:
                        continue
                    async with room.lock:
                        try:
                            room.ydoc.apply_update(payload)
                        except Exception:  # noqa: BLE001
                            log.warning("Dropped an update that didn't apply (%s)", doc_id)
                            continue
                        room.seeded = True
                    self._keep_soon(room)
                    await self._broadcast(room, data, but=peer.id)
                elif kind == AWARENESS:
                    peer.awareness = payload
                    await self._broadcast(room, data, but=peer.id)
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            await self._leave(room, peer)

    def _actor(self, key: str):
        if self.identity is None:
            import hmac

            ok = key and hmac.compare_digest(key.encode(), self.api_key.encode())
            return "service" if ok else None
        return self.identity.actor_for(key, self.api_key)

    def _role(self, doc: dict, actor) -> str | None:
        if actor == "service" or self.docs.access is None:
            return "owner"
        if doc.get("deleted_at") is not None:
            return None
        role = self.docs.access.page_role(doc, actor)
        scopes = getattr(actor, "scopes", None)
        if role in ("editor", "owner") and scopes is not None and "pages:write" not in scopes:
            return "viewer"
        return role

    def _open(self, doc_id: str) -> Room:
        """A new room, picking up the state kept before a restart if there is one."""
        room = Room(doc_id)
        kept = self.docs.db.live_room(doc_id)
        if kept is not None:
            try:
                room.ydoc.apply_update(kept[1])
                room.epoch, room.seeded = kept[0], True
            except Exception:  # noqa: BLE001
                log.warning("Couldn't restore the live state of %s; starting afresh", doc_id)
                room = Room(doc_id)
                self.docs.db.drop_live_room(doc_id)
        self.rooms[doc_id] = room
        return room

    def _keep_soon(self, room: Room) -> None:
        room.unkept = True
        if room.keeper is None:
            room.keeper = asyncio.get_running_loop().create_task(self._keep_later(room))

    async def _keep_later(self, room: Room) -> None:
        await asyncio.sleep(KEEP_DELAY)
        room.keeper = None
        self._keep(room)

    def _keep(self, room: Room) -> None:
        if not room.unkept or not room.seeded or room.stale:
            return
        room.unkept = False
        try:
            self.docs.db.keep_live_room(room.doc_id, room.epoch, room.ydoc.get_update())
        except Exception:  # noqa: BLE001
            log.exception("Couldn't keep the live state of %s", room.doc_id)

    def flush(self) -> None:
        """Keep every open room's state now (when the app stops)."""
        for room in list(self.rooms.values()):
            if room.keeper is not None:
                room.keeper.cancel()
                room.keeper = None
            self._keep(room)

    async def _leave(self, room: Room, peer: Peer) -> None:
        async with room.lock:
            room.peers.pop(peer.id, None)
            if not room.peers:
                if room.keeper is not None:
                    room.keeper.cancel()
                    room.keeper = None
                self._keep(room)
                self.rooms.pop(room.doc_id, None)
                return
            nxt = next((p for p in room.peers.values() if p.editor), None)
            if room.leader == peer.id:
                room.leader = nxt.id if nxt else None
                if nxt:
                    await _send(nxt.ws, {"type": "leader"})
            if room.seeder == peer.id and not room.seeded:
                room.seeder = nxt.id if nxt else None
                if nxt:
                    await _send(nxt.ws, {"type": "seed"})

    async def _broadcast(self, room: Room, data: bytes, but: str) -> None:
        for p in list(room.peers.values()):
            if p.id != but:
                with contextlib.suppress(Exception):
                    await p.ws.send_bytes(data)

    def _changed(self, doc_id: str, event: dict) -> None:
        room = self.rooms.get(doc_id)
        if event.get("type") == "deleted" or (room is None and event.get("type") == "changed"):
            self.docs.db.drop_live_room(doc_id)
            return
        if room is None or event.get("type") != "changed" or event.get("client") in room.peers:
            return
        leader = room.peers.get(room.leader or "")
        if leader is None:
            room.stale = True
            self.docs.db.drop_live_room(doc_id)
            return
        msg = {
            "type": "reload",
            "version": event.get("version"),
            "by": event.get("by"),
            "base_version": event.get("base_version"),
            "base_html": event.get("base_html"),
        }
        with contextlib.suppress(RuntimeError):
            asyncio.get_running_loop().create_task(_send(leader.ws, msg))


async def _send(ws: WebSocket, message: dict) -> None:
    with contextlib.suppress(Exception):
        await ws.send_text(json.dumps(message))


async def _close(ws: WebSocket, code: int, reason: str) -> None:
    with contextlib.suppress(Exception):
        await ws.close(code=code, reason=reason)
