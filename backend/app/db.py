"""SQLite storage: documents and their revisions.

A document's content is HTML (what the editor works in). Every change is kept as a revision:
Amy's edits and restores always add one; the editor's autosaves update the latest revision
while the same person keeps typing, and start a new one after a pause, so history stays
readable without losing anything worth going back to.
"""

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
    text TEXT NOT NULL DEFAULT '',  -- plain text, for search and previews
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
    author TEXT NOT NULL,  -- you, amy, import, restore
    note TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS revisions_by_document ON revisions(document_id, created_at);
CREATE TABLE IF NOT EXISTS comments (
    id TEXT PRIMARY KEY,
    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    thread TEXT NOT NULL,             -- the id of the thread's first comment
    author TEXT NOT NULL,             -- you, amy
    body TEXT NOT NULL,
    quote TEXT NOT NULL DEFAULT '',   -- the text it was attached to, when it was made
    created_at REAL NOT NULL,
    resolved_at REAL                  -- on the first comment: the thread is resolved
);
CREATE INDEX IF NOT EXISTS comments_by_document ON comments(document_id, thread, created_at);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

# The editor's saves update the latest revision while the same author keeps going.
COALESCE_SECONDS = 10 * 60
# Revisions kept per document (the oldest go first).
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

    # ---- documents ----

    def list_documents(self, trash: bool = False, limit: int = 500) -> list[dict]:
        where = "deleted_at IS NOT NULL" if trash else "deleted_at IS NULL"
        with self.connect() as db:
            sql = (
                "SELECT id, title, substr(text, 1, 200) AS preview, version, created_at, "
                f"updated_at, updated_by, deleted_at FROM documents WHERE {where} "
                "ORDER BY updated_at DESC LIMIT ?"
            )
            rows = db.execute(sql, (limit,)).fetchall()
        return [dict(r) for r in rows]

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
                "SELECT id, title, text, version, created_at, updated_at, updated_by "
                f"FROM documents WHERE deleted_at IS NULL AND {clauses} "
                "ORDER BY (lower(title) LIKE ?) DESC, updated_at DESC LIMIT ?"
            )
            rows = db.execute(sql, (*params, f"%{words[0]}%", limit)).fetchall()
        return [dict(r) for r in rows]

    def create(self, title: str, html: str, text: str, author: str = "you", note: str = "") -> dict:
        now = time.time()
        doc = {
            "id": new_id(),
            "title": title,
            "html": html,
            "text": text,
            "version": 1,
            "created_at": now,
            "updated_at": now,
            "updated_by": author,
            "deleted_at": None,
        }
        with self.connect() as db:
            db.execute(
                "INSERT INTO documents VALUES (:id, :title, :html, :text, :version, :created_at, "
                ":updated_at, :updated_by, :deleted_at)",
                doc,
            )
            self._add_revision(db, doc, author, note, now)
        return doc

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
                and author == "you"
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

    def trash(self, doc_id: str) -> bool:
        with self.connect() as db:
            cur = db.execute(
                "UPDATE documents SET deleted_at = ? WHERE id = ? AND deleted_at IS NULL",
                (time.time(), doc_id),
            )
        return cur.rowcount > 0

    def untrash(self, doc_id: str) -> bool:
        with self.connect() as db:
            cur = db.execute(
                "UPDATE documents SET deleted_at = NULL WHERE id = ? AND deleted_at IS NOT NULL",
                (doc_id,),
            )
        return cur.rowcount > 0

    def purge(self, doc_id: str) -> bool:
        with self.connect() as db:
            cur = db.execute(
                "DELETE FROM documents WHERE id = ? AND deleted_at IS NOT NULL", (doc_id,)
            )
        return cur.rowcount > 0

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

    # ---- revisions ----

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

    # ---- comments ----

    def comments(self, doc_id: str) -> list[dict]:
        with self.connect() as db:
            rows = db.execute(
                "SELECT * FROM comments WHERE document_id = ? ORDER BY created_at", (doc_id,)
            ).fetchall()
        return [dict(r) for r in rows]

    def add_comment(self, doc_id: str, author: str, body: str, thread: str | None = None,
                    quote: str = "", cid: str | None = None) -> dict:  # fmt: skip
        now = time.time()
        cid = cid or new_id()
        row = {"id": cid, "document_id": doc_id, "thread": thread or cid, "author": author,
               "body": body, "quote": quote[:500], "created_at": now, "resolved_at": None}  # fmt: skip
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

    # ---- settings ----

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
