"""Attached files (AMY-122): files that aren't pictures, such as PDFs and spreadsheets, linked
from a page. Imports from Confluence bring them; a page links to one as
``/files/<id>/<name>``.

Like pictures, a file is served without a key (a link in a page can't send one): its random
32-character id is the key. It's always a download (``Content-Disposition: attachment``,
``nosniff`` and a sandbox), so a file can't run as a page here.
"""

import mimetypes
import re
import time
import uuid
from pathlib import Path
from urllib.parse import quote

SCHEMA = """
CREATE TABLE IF NOT EXISTS attachments (
    id TEXT PRIMARY KEY,           -- 32 hex characters: also the file's name on disk
    document_id TEXT,
    name TEXT NOT NULL,
    mime TEXT NOT NULL,
    size INTEGER NOT NULL,
    created_at REAL NOT NULL,
    created_by TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS attachments_document ON attachments (document_id);
"""
ID = re.compile(r"^[0-9a-f]{32}$")
URL = re.compile(r"^/files/([0-9a-f]{32})/[^/?#]{1,255}$")
MAX_BYTES = 100 << 20


class Attachments:
    def __init__(self, folder: Path, connect):
        self.folder = folder
        self.connect = connect
        folder.mkdir(parents=True, exist_ok=True)
        with connect() as db:
            db.executescript(SCHEMA)

    @staticmethod
    def clean_name(name: str) -> str:
        name = re.sub(r"[\x00-\x1f/\\]+", "_", (name or "").strip()).strip(". ") or "file"
        return name[-200:]

    def save(self, data: bytes, name: str, mime: str = "", document_id: str | None = None,
             by: str = "") -> dict:  # fmt: skip
        if len(data) > MAX_BYTES:
            raise ValueError(f"{name} is over {MAX_BYTES >> 20} MB")
        aid = uuid.uuid4().hex
        name = self.clean_name(name)
        mime = (mime or mimetypes.guess_type(name)[0] or "application/octet-stream")[:100]
        (self.folder / aid).write_bytes(data)
        row = {"id": aid, "document_id": document_id, "name": name, "mime": mime,
               "size": len(data), "created_at": time.time(), "created_by": by}  # fmt: skip
        with self.connect() as db:
            db.execute(
                "INSERT INTO attachments VALUES (:id, :document_id, :name, :mime, :size, "
                ":created_at, :created_by)",
                row,
            )
        return {**row, "url": self.url(aid, name)}

    @staticmethod
    def url(aid: str, name: str) -> str:
        return f"/files/{aid}/{quote(name, safe='')}"

    def get(self, aid: str) -> dict | None:
        if not ID.match(aid or ""):
            return None
        with self.connect() as db:
            row = db.execute("SELECT * FROM attachments WHERE id = ?", (aid,)).fetchone()
        return dict(row) if row else None

    def path(self, aid: str) -> Path | None:
        p = self.folder / aid
        return p if ID.match(aid or "") and p.is_file() else None

    def attach(self, aid: str, document_id: str) -> None:
        with self.connect() as db:
            db.execute("UPDATE attachments SET document_id = ? WHERE id = ?", (document_id, aid))
