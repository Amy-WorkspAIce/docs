"""Docs' export in open formats (AMY-63): what ``GET /api/export`` returns:
documents as Markdown and Word in a folder per space, nested like the page tree, images, and
every table as JSON. Trashed items are only in database/."""

from pathlib import Path

from amy_common.backup import safe_name, sqlite_export

from app import files as files_mod

SKIP_TABLES = ["sessions", "used_tokens", "service_keys"]


def exporter(service, images, images_dir: Path):
    def files():
        spaces = {s["id"]: s for s in service.db.spaces() + service.db.spaces(archived=True)}
        for d in service.db.list_documents(limit=1_000_000):
            doc = service.db.get(d["id"])
            if doc is None:
                continue
            space = spaces.get(doc.get("space_id") or "")
            folder = safe_name(f"{space['key']} - {space['name']}", "space") if space else "other"
            above = [safe_name(a["title"], "page") for a in service.db.ancestors(doc["id"])]
            path = "/".join(["documents", folder, *above, safe_name(doc["title"], "document")])
            yield f"{path}.md", files_mod.export_markdown(doc["title"], doc["html"])
            yield f"{path}.docx", files_mod.export_docx(doc["title"], doc["html"], images)
        if images_dir.is_dir():
            for p in sorted(images_dir.iterdir()):
                if p.is_file():
                    yield f"images/{p.name}", p.read_bytes()
        # Sign-in sessions, used tokens and bots' keys are not data to take elsewhere.
        yield from sqlite_export(service.db.path, skip_tables=SKIP_TABLES)

    return files
