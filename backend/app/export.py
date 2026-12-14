"""Docs' export in open formats (AMY-63): what ``GET /api/export`` returns:
documents as Markdown and Word, images, and every table as JSON.
Trashed items are only in database/."""

from pathlib import Path

from amy_common.backup import safe_name, sqlite_export

from app import files as files_mod


def exporter(service, images, images_dir: Path):
    def files():
        for d in service.db.list_documents(limit=1_000_000):
            doc = service.db.get(d["id"])
            if doc is None:
                continue
            name = safe_name(doc["title"], "document")
            yield f"documents/{name}.md", files_mod.export_markdown(doc["title"], doc["html"])
            yield f"documents/{name}.docx", files_mod.export_docx(doc["title"], doc["html"], images)
        if images_dir.is_dir():
            for p in sorted(images_dir.iterdir()):
                if p.is_file():
                    yield f"images/{p.name}", p.read_bytes()
        yield from sqlite_export(service.db.path)

    return files
