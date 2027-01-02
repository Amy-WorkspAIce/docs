"""SQLite storage: spaces, documents (pages in a tree) and their revisions.

A space (like ENG) holds pages; each page has a parent (None: at the top of the space) and a
position among its siblings. Trashing a page trashes the pages under it with the same time,
so restoring it brings them back together.

A document's content is HTML (what the editor works in). Every change is kept as a revision:
Amy's edits and restores always add one; the editor's autosaves update the latest revision
while the same person keeps typing, and start a new one after a pause, so history stays
readable without losing anything worth going back to.
"""

import json
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    html TEXT NOT NULL DEFAULT '',
    text TEXT NOT NULL DEFAULT '',
    version INTEGER NOT NULL DEFAULT 1,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    updated_by TEXT NOT NULL DEFAULT 'you',
    deleted_at REAL
);
CREATE INDEX IF NOT EXISTS documents_by_update ON documents(deleted_at, updated_at);
CREATE TABLE IF NOT EXISTS revisions (
    id TEXT PRIMARY KEY,
    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    title TEXT NOT NULL,
    html TEXT NOT NULL,
    author TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS revisions_by_document ON revisions(document_id, created_at);
CREATE TABLE IF NOT EXISTS comments (
    id TEXT PRIMARY KEY,
    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    thread TEXT NOT NULL,
    author TEXT NOT NULL,
    body TEXT NOT NULL,
    quote TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    resolved_at REAL
);
CREATE INDEX IF NOT EXISTS comments_by_document ON comments(document_id, thread, created_at);
CREATE TABLE IF NOT EXISTS spaces (
    id TEXT PRIMARY KEY,
    key TEXT NOT NULL UNIQUE COLLATE NOCASE,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    owner TEXT,
    personal INTEGER NOT NULL DEFAULT 0,
    home_id TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    archived_at REAL
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS live_rooms (
    document_id TEXT PRIMARY KEY,
    epoch TEXT NOT NULL,
    state BLOB NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS meetings (
    document_id TEXT PRIMARY KEY,
    event TEXT NOT NULL,
    occurrence TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    start TEXT NOT NULL,
    end TEXT NOT NULL DEFAULT '',
    all_day INTEGER NOT NULL DEFAULT 0,
    tz TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS meetings_by_event ON meetings(event, occurrence);
"""

MIGRATIONS = [
    ("documents", "space_id", "TEXT"),
    ("documents", "parent_id", "TEXT"),
    ("documents", "position", "REAL NOT NULL DEFAULT 0"),
    ("documents", "created_by", "TEXT NOT NULL DEFAULT 'you'"),
    ("meetings", "guests", "TEXT NOT NULL DEFAULT '[]'"),
    ("meetings", "status", "TEXT NOT NULL DEFAULT ''"),
    ("meetings", "was", "TEXT NOT NULL DEFAULT ''"),
    ("meetings", "checked_at", "REAL NOT NULL DEFAULT 0"),
]
TREE_COLUMNS = "space_id, parent_id, position, created_by"

COALESCE_SECONDS = 10 * 60
MAX_REVISIONS = 200


def new_id() -> str:
    return uuid.uuid4().hex[:12]


class Conflict(Exception):
    """The document changed since the version the caller started from."""

    def __init__(self, current: dict):
        super().__init__("The document changed since you opened it")
        self.current = current


class Database:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)
            for table, column, definition in MIGRATIONS:
                have = {r[1] for r in db.execute(f"PRAGMA table_info({table})")}
                if column not in have:
                    db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
            db.execute("CREATE INDEX IF NOT EXISTS documents_by_parent "
                       "ON documents(space_id, parent_id, position)")  # fmt: skip

    @contextmanager
    def connect(self):
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def list_documents(self, trash: bool = False, limit: int = 500) -> list[dict]:
        where = "deleted_at IS NOT NULL" if trash else "deleted_at IS NULL"
        with self.connect() as db:
            sql = (
                "SELECT id, title, substr(text, 1, 200) AS preview, version, created_at, "
                f"updated_at, updated_by, deleted_at, {TREE_COLUMNS} FROM documents WHERE {where} "
                "ORDER BY updated_at DESC LIMIT ?"
            )
            rows = db.execute(sql, (limit,)).fetchall()
        return [dict(r) for r in rows]

    def meeting_pages(self, event: str, occurrence: str = "") -> list[str]:
        """The notes pages made for one meeting, oldest first."""
        with self.connect() as db:
            rows = db.execute(
                "SELECT document_id FROM meetings WHERE event = ? AND occurrence = ? "
                "ORDER BY created_at",
                (event, occurrence),
            ).fetchall()
        return [r["document_id"] for r in rows]

    def link_meeting(self, doc_id: str, m: dict) -> None:
        with self.connect() as db:
            db.execute(
                "INSERT OR REPLACE INTO meetings (document_id, event, occurrence, title, start, "
                "end, all_day, tz, created_at, guests, checked_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (doc_id, m["event"], m.get("occurrence") or "", m.get("title") or "",
                 m["start"], m.get("end") or "", int(bool(m.get("all_day"))), m.get("tz") or "",
                 time.time(), json.dumps(m.get("guests") or []), time.time()),
            )  # fmt: skip

    def meeting(self, doc_id: str) -> dict | None:
        """The Calendar event a page holds the notes of, if any."""
        with self.connect() as db:
            row = db.execute(
                "SELECT event, occurrence, title, start, end, all_day, tz, guests, status, was, "
                "checked_at FROM meetings WHERE document_id = ?",
                (doc_id,),
            ).fetchone()
        if row is None:
            return None
        out = {**dict(row), "all_day": bool(row["all_day"])}
        try:
            out["guests"] = json.loads(row["guests"] or "[]")
        except ValueError:
            out["guests"] = []
        return out

    def meeting_docs(self, event: str) -> list[str]:
        """Every notes page of an event, any occurrence."""
        with self.connect() as db:
            rows = db.execute(
                "SELECT document_id FROM meetings WHERE event = ?", (event,)
            ).fetchall()
        return [r["document_id"] for r in rows]

    def follow_meeting(self, doc_id: str, fields: dict) -> None:
        """The event changed in Calendar (AMY-266): its title, time, guests, or it was
        cancelled. ``was`` keeps the time before a move, shown on the page."""
        allowed = ("title", "start", "end", "all_day", "tz", "guests", "status", "was")
        sets = {k: v for k, v in fields.items() if k in allowed}
        if "guests" in sets:
            sets["guests"] = json.dumps(sets["guests"])
        if "all_day" in sets:
            sets["all_day"] = int(bool(sets["all_day"]))
        sets["checked_at"] = time.time()
        cols = ", ".join(f"{k} = ?" for k in sets)
        with self.connect() as db:
            db.execute(f"UPDATE meetings SET {cols} WHERE document_id = ?",  # noqa: S608
                       (*sets.values(), doc_id))  # fmt: skip

    def live_room(self, doc_id: str) -> tuple[str, bytes] | None:
        """A co-editing room kept from before a restart: (epoch, Yjs state)."""
        with self.connect() as db:
            row = db.execute(
                "SELECT epoch, state FROM live_rooms WHERE document_id = ?", (doc_id,)
            ).fetchone()
        return (row["epoch"], bytes(row["state"])) if row else None

    def keep_live_room(self, doc_id: str, epoch: str, state: bytes) -> None:
        with self.connect() as db:
            db.execute(
                "INSERT INTO live_rooms VALUES (?, ?, ?, ?) ON CONFLICT(document_id) DO UPDATE "
                "SET epoch = excluded.epoch, state = excluded.state, "
                "updated_at = excluded.updated_at",
                (doc_id, epoch, state, time.time()),
            )

    def drop_live_room(self, doc_id: str) -> None:
        with self.connect() as db:
            db.execute("DELETE FROM live_rooms WHERE document_id = ?", (doc_id,))

    def prune_live_rooms(self, older_than: float) -> int:
        with self.connect() as db:
            cur = db.execute("DELETE FROM live_rooms WHERE updated_at < ?", (older_than,))
            return cur.rowcount

    def get(self, doc_id: str, deleted: bool = False) -> dict | None:
        with self.connect() as db:
            row = db.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone()
        if row is None or (row["deleted_at"] is not None and not deleted):
            return None
        return dict(row)

    def search(self, query: str, limit: int = 20) -> list[dict]:
        """Documents whose title or text contains every word of the query, titles first."""
        words = [w for w in query.lower().split() if w][:8]
        if not words:
            return self.list_documents(limit=limit)
        clauses = " AND ".join(["(lower(title) LIKE ? OR lower(text) LIKE ?)"] * len(words))
        params: list = []
        for w in words:
            params += [f"%{w}%", f"%{w}%"]
        with self.connect() as db:
            sql = (
                f"SELECT id, title, text, version, created_at, updated_at, updated_by, {TREE_COLUMNS} "
                f"FROM documents WHERE deleted_at IS NULL AND {clauses} "
                "ORDER BY (lower(title) LIKE ?) DESC, updated_at DESC LIMIT ?"
            )
            rows = db.execute(sql, (*params, f"%{words[0]}%", limit)).fetchall()
        return [dict(r) for r in rows]

    def create(self, title: str, html: str, text: str, author: str = "you", note: str = "",
               space_id: str | None = None, parent_id: str | None = None,
               position: float | None = None, doc_id: str | None = None) -> dict:  # fmt: skip
        now = time.time()
        if position is None:
            position = self.end_position(space_id, parent_id)
        doc = {
            "id": doc_id or new_id(),
            "title": title,
            "html": html,
            "text": text,
            "version": 1,
            "created_at": now,
            "updated_at": now,
            "updated_by": author,
            "deleted_at": None,
            "space_id": space_id,
            "parent_id": parent_id,
            "position": position,
            "created_by": author,
        }
        with self.connect() as db:
            db.execute(
                "INSERT INTO documents (id, title, html, text, version, created_at, updated_at, "
                "updated_by, deleted_at, space_id, parent_id, position, created_by) VALUES (:id, "
                ":title, :html, :text, :version, :created_at, :updated_at, :updated_by, "
                ":deleted_at, :space_id, :parent_id, :position, :created_by)",
                doc,
            )
            self._add_revision(db, doc, author, note, now)
        return doc

    def create_many(self, rows: list[dict], space_id: str, author: str,
                    note: str = "") -> dict[int, dict]:  # fmt: skip
        """New pages in one transaction, all or none (AMY-251). Each row has ``slot``,
        ``title``, ``html``, ``text`` and ``parent_slot`` (a row before it) or ``parent_id``
        (an existing page); rows come parents first. Pages go after those already under the
        same parent, in the order given. Returns the new pages by slot."""
        now = time.time()
        made: dict[int, dict] = {}
        ends: dict[str | None, float] = {}
        with self.connect() as db:
            for row in rows:
                if row["parent_slot"] is not None:
                    parent_id = made[row["parent_slot"]]["id"]
                else:
                    parent_id = row["parent_id"] or None
                if parent_id not in ends:
                    top = db.execute(
                        "SELECT max(position) FROM documents WHERE space_id IS ? AND "
                        "parent_id IS ? AND deleted_at IS NULL",
                        (space_id, parent_id),
                    ).fetchone()
                    ends[parent_id] = top[0] or 0
                ends[parent_id] += 1
                doc = {"id": new_id(), "title": row["title"], "html": row["html"],
                       "text": row["text"], "version": 1, "created_at": now, "updated_at": now,
                       "updated_by": author, "deleted_at": None, "space_id": space_id,
                       "parent_id": parent_id, "position": ends[parent_id],
                       "created_by": author}  # fmt: skip
                db.execute(
                    "INSERT INTO documents (id, title, html, text, version, created_at, "
                    "updated_at, updated_by, deleted_at, space_id, parent_id, position, "
                    "created_by) VALUES (:id, :title, :html, :text, :version, :created_at, "
                    ":updated_at, :updated_by, :deleted_at, :space_id, :parent_id, :position, "
                    ":created_by)",
                    doc,
                )
                self._add_revision(db, doc, author, note, now)
                made[row["slot"]] = doc
        return made

    def save(
        self,
        doc_id: str,
        *,
        title: str | None = None,
        html: str | None = None,
        text: str | None = None,
        author: str = "you",
        note: str = "",
        base_version: int | None = None,
        new_revision: bool = False,
    ) -> dict:
        """Change a document. With ``base_version``, refuse (Conflict) if it moved on since.
        Raises KeyError if there's no such document."""
        now = time.time()
        with self.connect() as db:
            row = db.execute(
                "SELECT * FROM documents WHERE id = ? AND deleted_at IS NULL", (doc_id,)
            ).fetchone()
            if row is None:
                raise KeyError(doc_id)
            doc = dict(row)
            if base_version is not None and base_version != doc["version"]:
                raise Conflict(doc)
            if title is not None:
                doc["title"] = title
            if html is not None:
                doc["html"], doc["text"] = html, text if text is not None else doc["text"]
            doc |= {"version": doc["version"] + 1, "updated_at": now, "updated_by": author}
            db.execute(
                "UPDATE documents SET title = ?, html = ?, text = ?, version = ?, updated_at = ?, "
                "updated_by = ? WHERE id = ?",
                (doc["title"], doc["html"], doc["text"], doc["version"], now, author, doc_id),
            )
            last = db.execute(
                "SELECT * FROM revisions WHERE document_id = ? ORDER BY created_at DESC LIMIT 1",
                (doc_id,),
            ).fetchone()
            if (
                not new_revision
                and last is not None
                and last["author"] == author
                and author not in ("amy", "import")
                and now - last["created_at"] < COALESCE_SECONDS
            ):
                db.execute(
                    "UPDATE revisions SET version = ?, title = ?, html = ?, updated_at = ? "
                    "WHERE id = ?",
                    (doc["version"], doc["title"], doc["html"], now, last["id"]),
                )
            else:
                self._add_revision(db, doc, author, note, now)
        return doc

    def _add_revision(self, db, doc: dict, author: str, note: str, now: float) -> None:
        db.execute(
            "INSERT INTO revisions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (new_id(), doc["id"], doc["version"], doc["title"], doc["html"], author, note[:300],
             now, now),
        )  # fmt: skip
        db.execute(
            "DELETE FROM revisions WHERE document_id = ? AND id NOT IN (SELECT id FROM revisions "
            "WHERE document_id = ? ORDER BY created_at DESC LIMIT ?)",
            (doc["id"], doc["id"], MAX_REVISIONS),
        )

    def trash(self, doc_id: str) -> list[str]:
        """Trash a page and the pages under it (with the same time). Returns their ids."""
        now = time.time()
        with self.connect() as db:
            row = db.execute("SELECT 1 FROM documents WHERE id = ? AND deleted_at IS NULL",
                             (doc_id,)).fetchone()  # fmt: skip
            if row is None:
                return []
            ids = [doc_id, *self._below(db, doc_id, deleted=False)]
            db.executemany("UPDATE documents SET deleted_at = ? WHERE id = ?",
                           [(now, i) for i in ids])  # fmt: skip
        return ids

    def untrash(self, doc_id: str) -> list[str]:
        """Restore a page and the pages trashed with it. If its parent is gone, it goes to
        the top of its space. Returns their ids."""
        with self.connect() as db:
            row = db.execute("SELECT * FROM documents WHERE id = ? AND deleted_at IS NOT NULL",
                             (doc_id,)).fetchone()  # fmt: skip
            if row is None:
                return []
            when = row["deleted_at"]
            below = [i for i in self._below(db, doc_id, deleted=True, when=when)]
            ids = [doc_id, *below]
            db.executemany("UPDATE documents SET deleted_at = NULL WHERE id = ?",
                           [(i,) for i in ids])  # fmt: skip
            if row["parent_id"]:
                parent = db.execute("SELECT deleted_at FROM documents WHERE id = ?",
                                    (row["parent_id"],)).fetchone()  # fmt: skip
                if parent is None or parent["deleted_at"] is not None:
                    db.execute("UPDATE documents SET parent_id = NULL WHERE id = ?", (doc_id,))
        return ids

    def purge(self, doc_id: str) -> bool:
        """Delete a trashed page for good, with the pages trashed with it."""
        with self.connect() as db:
            row = db.execute("SELECT deleted_at FROM documents WHERE id = ? AND deleted_at "
                             "IS NOT NULL", (doc_id,)).fetchone()  # fmt: skip
            if row is None:
                return False
            ids = [doc_id, *self._below(db, doc_id, deleted=True, when=row["deleted_at"])]
            db.executemany("DELETE FROM documents WHERE id = ?", [(i,) for i in ids])
        return True

    @staticmethod
    def _below(db, doc_id: str, deleted: bool, when: float | None = None) -> list[str]:
        """The pages under one (any depth): live ones, or ones trashed at ``when``."""
        cond = "d.deleted_at IS NULL" if not deleted else "d.deleted_at = ?"
        params = (doc_id,) if not deleted else (doc_id, when)
        rows = db.execute(
            "WITH RECURSIVE below(id, depth) AS (SELECT ?, 0 UNION ALL SELECT d.id, b.depth + 1 "
            f"FROM documents d JOIN below b ON d.parent_id = b.id WHERE {cond} AND b.depth < 100) "
            "SELECT id FROM below WHERE depth > 0",
            params,
        ).fetchall()
        return [r[0] for r in rows]

    def below(self, doc_id: str) -> list[str]:
        with self.connect() as db:
            return self._below(db, doc_id, deleted=False)

    def ancestors(self, doc_id: str) -> list[dict]:
        """The pages above one, top first: [{id, title}]."""
        out: list[dict] = []
        with self.connect() as db:
            row = db.execute("SELECT parent_id FROM documents WHERE id = ?", (doc_id,)).fetchone()
            seen = {doc_id}
            while row and row["parent_id"] and row["parent_id"] not in seen and len(out) < 100:
                pid = row["parent_id"]
                seen.add(pid)
                row = db.execute("SELECT id, title, parent_id, deleted_at FROM documents "
                                 "WHERE id = ?", (pid,)).fetchone()  # fmt: skip
                if row is None or row["deleted_at"] is not None:
                    break
                out.append({"id": row["id"], "title": row["title"]})
        return list(reversed(out))

    def pages(self, space_id: str) -> list[dict]:
        """Every live page of a space, for its tree (no content)."""
        with self.connect() as db:
            rows = db.execute(
                "SELECT id, title, parent_id, position, updated_at, updated_by FROM documents "
                "WHERE space_id = ? AND deleted_at IS NULL ORDER BY position, created_at",
                (space_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def end_position(self, space_id: str | None, parent_id: str | None) -> float:
        with self.connect() as db:
            row = db.execute(
                "SELECT max(position) FROM documents WHERE space_id IS ? AND parent_id IS ? "
                "AND deleted_at IS NULL",
                (space_id, parent_id),
            ).fetchone()
        return (row[0] or 0) + 1

    def place(self, doc_id: str, space_id: str | None, parent_id: str | None,
              position: float) -> None:  # fmt: skip
        """Put a page (and, for another space, the pages under it) at a place in the tree."""
        with self.connect() as db:
            db.execute("UPDATE documents SET space_id = ?, parent_id = ?, position = ? "
                       "WHERE id = ?", (space_id, parent_id, position, doc_id))  # fmt: skip
            for i in self._below(db, doc_id, deleted=False):
                db.execute("UPDATE documents SET space_id = ? WHERE id = ?", (space_id, i))

    def siblings(self, space_id: str | None, parent_id: str | None) -> list[dict]:
        with self.connect() as db:
            rows = db.execute(
                "SELECT id, position FROM documents WHERE space_id IS ? AND parent_id IS ? "
                "AND deleted_at IS NULL ORDER BY position, created_at",
                (space_id, parent_id),
            ).fetchall()
        return [dict(r) for r in rows]

    def spaces(self, archived: bool = False) -> list[dict]:
        where = "archived_at IS NOT NULL" if archived else "archived_at IS NULL"
        with self.connect() as db:
            rows = db.execute(f"SELECT * FROM spaces WHERE {where} ORDER BY personal DESC, "
                              "name COLLATE NOCASE").fetchall()  # fmt: skip
        return [dict(r) for r in rows]

    def space(self, ref: str | None) -> dict | None:
        """By id or key (case-insensitive)."""
        if not ref:
            return None
        with self.connect() as db:
            row = db.execute("SELECT * FROM spaces WHERE id = ? OR key = ?",
                             (ref, ref)).fetchone()  # fmt: skip
        return dict(row) if row else None

    def insert_space(self, key: str, name: str, description: str, owner: str | None,
                     personal: bool = False) -> dict:  # fmt: skip
        now = time.time()
        sid = new_id()
        with self.connect() as db:
            db.execute(
                "INSERT INTO spaces (id, key, name, description, owner, personal, created_at, "
                "updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (sid, key, name, description, owner, int(personal), now, now),
            )
        return self.space(sid)

    def update_space(self, sid: str, fields: dict) -> dict:
        fields = {**fields, "updated_at": time.time()}
        cols = ", ".join(f"{k} = ?" for k in fields)
        with self.connect() as db:
            db.execute(f"UPDATE spaces SET {cols} WHERE id = ?", (*fields.values(), sid))
        return self.space(sid)

    def purge_older_than(self, seconds: float) -> int:
        with self.connect() as db:
            cur = db.execute(
                "DELETE FROM documents WHERE deleted_at IS NOT NULL AND deleted_at < ?",
                (time.time() - seconds,),
            )
        return cur.rowcount

    def image_names(self) -> set[str]:
        """Every stored image any document or revision (trash included) points to."""
        from amy_common.images import names_in

        found: set[str] = set()
        with self.connect() as db:
            for table in ("documents", "revisions"):
                sql = f"SELECT html FROM {table} WHERE html LIKE '%/images/%'"
                for (html,) in db.execute(sql):
                    found |= names_in(html)
        return found

    def revisions(self, doc_id: str) -> list[dict]:
        with self.connect() as db:
            rows = db.execute(
                "SELECT id, version, title, author, note, created_at, updated_at FROM revisions "
                "WHERE document_id = ? ORDER BY created_at DESC",
                (doc_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def revision(self, doc_id: str, rev_id: str) -> dict | None:
        with self.connect() as db:
            row = db.execute(
                "SELECT * FROM revisions WHERE document_id = ? AND id = ?", (doc_id, rev_id)
            ).fetchone()
        return dict(row) if row else None

    def comments(self, doc_id: str) -> list[dict]:
        with self.connect() as db:
            rows = db.execute(
                "SELECT * FROM comments WHERE document_id = ? ORDER BY created_at", (doc_id,)
            ).fetchall()
        return [dict(r) for r in rows]

    def add_comment(self, doc_id: str, author: str, body: str, thread: str | None = None,
                    quote: str = "", cid: str | None = None, at: float | None = None,
                    resolved_at: float | None = None) -> dict:  # fmt: skip
        now = at or time.time()
        cid = cid or new_id()
        row = {"id": cid, "document_id": doc_id, "thread": thread or cid, "author": author,
               "body": body, "quote": quote[:500], "created_at": now,
               "resolved_at": resolved_at}  # fmt: skip
        with self.connect() as db:
            db.execute(
                "INSERT INTO comments VALUES (:id, :document_id, :thread, :author, :body, :quote, "
                ":created_at, :resolved_at)",
                row,
            )
        return row

    def resolve_thread(self, doc_id: str, thread: str, resolved: bool) -> bool:
        with self.connect() as db:
            cur = db.execute(
                "UPDATE comments SET resolved_at = ? WHERE document_id = ? AND id = ?",
                (time.time() if resolved else None, doc_id, thread),
            )
        return cur.rowcount > 0

    def delete_comment(self, doc_id: str, cid: str) -> bool:
        """Delete a comment; deleting a thread's first comment deletes the thread."""
        with self.connect() as db:
            cur = db.execute(
                "DELETE FROM comments WHERE document_id = ? AND (id = ? OR thread = ?)",
                (doc_id, cid, cid),
            )
        return cur.rowcount > 0

    def setting(self, key: str, default: str = "") -> str:
        with self.connect() as db:
            row = db.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return row[0] if row else default

    def set_setting(self, key: str, value: str) -> None:
        with self.connect() as db:
            db.execute(
                "INSERT INTO settings VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )
