"""Amy's tools for Docs (served over MCP at /mcp).

Amy reads and writes Markdown and addresses documents by id or title and parts of them by
heading; app.convert turns that into precise edits of the stored HTML. Every change is a
revision by "amy", so the user can see and undo it; only deleting asks first.
"""

import time

from app import convert
from app.db import Conflict
from app.mcp import McpTool, ToolFailed
from app.service import Documents

INSTRUCTIONS = (
    "The user's documents (rich text, like Word or Google Docs). Find them with "
    "list_documents, read them as Markdown with read_document, and change them with the editing "
    "tools: they edit just the part you name, keep the rest as it was, and save every change "
    "as a revision the user can undo. Prefer small edits (edit_document, replace_section, "
    "add_to_document) over rewriting a whole document."
)

READ_LIMIT = 30_000

DOC = {"type": "string", "description": "The document's id or exact title"}
MARKDOWN = {"type": "string", "description": "Markdown (headings, lists, tables, links...)"}


def _ago(ts: float) -> str:
    s = max(0, time.time() - ts)
    if s < 90:
        return "just now"
    if s < 3600:
        return f"{int(s // 60)} min ago"
    if s < 86400:
        return f"{int(s // 3600)} h ago"
    return f"{int(s // 86400)} days ago"


def _who(by: str) -> str:
    return "Amy" if by == "amy" else "the user" if by == "you" else by


def tools(docs: Documents) -> list[McpTool]:
    def get(args: dict) -> dict:
        ref = str(args.get("document") or "")
        doc = docs.find(ref)
        if doc is None:
            recent = ", ".join(f'"{d["title"]}"' for d in docs.db.list_documents(limit=8))
            raise ToolFailed(
                f'No document "{ref}". Use list_documents to find it'
                + (f" (recent: {recent})." if recent else "; there are no documents yet.")
            )
        return doc

    def change(doc: dict, html: str, note: str, title: str | None = None) -> str:
        try:
            saved = docs.save(
                doc["id"],
                html=html,
                title=title,
                author="amy",
                note=note,
                base_version=doc["version"],
                new_revision=True,
            )
        except Conflict as exc:
            raise ToolFailed(
                "The document changed while you were editing it; read it again and redo the edit."
            ) from exc
        return f'Saved "{saved["title"]}" (id {saved["id"]}, version {saved["version"]}). {note}'

    def edit_error(exc: convert.EditError) -> ToolFailed:
        return ToolFailed(str(exc))

    async def list_documents(args: dict) -> str:
        query = str(args.get("query") or "").strip()
        found = docs.db.search(query, limit=25) if query else docs.db.list_documents(limit=25)
        if not found:
            return "No documents match." if query else "There are no documents yet."
        lines = []
        for d in found:
            when, who = _ago(d["updated_at"]), _who(d["updated_by"])
            line = f'- "{d["title"]}" (id {d["id"]}), updated {when} by {who}'
            text = d.get("text") or d.get("preview") or ""
            if query and text:
                at = text.lower().find(query.split()[0].lower())
                snippet = text[max(0, at - 60) : at + 140] if at >= 0 else text[:200]
                line += f"\n  …{snippet.strip()}…"
            lines.append(line)
        return "\n".join(lines)

    async def read_document(args: dict) -> str:
        doc = get(args)
        section = str(args.get("section") or "").strip()
        try:
            body = (
                convert.section_markdown(doc["html"], section)
                if section
                else convert.to_markdown(doc["html"])
            )
        except convert.EditError as exc:
            raise edit_error(exc) from exc
        outline = convert.headings(doc["html"])
        head = [
            f"Title: {doc['title']}",
            f"Id: {doc['id']} · version {doc['version']} · updated {_ago(doc['updated_at'])} "
            f"by {_who(doc['updated_by'])}",
        ]
        if outline:
            head.append("Headings: " + " / ".join("#" * lvl + " " + t for lvl, t in outline))
        if len(body) > READ_LIMIT:
            body = (
                body[:READ_LIMIT]
                + "\n\n[…the rest is cut off. Read one part with the section argument.]"
            )
        return "\n".join(head) + "\n\n" + (body or "(empty)")

    async def create_document(args: dict) -> str:
        title = str(args.get("title") or "").strip()
        doc = docs.create(title, convert.to_html(str(args.get("content") or "")), "amy", "Created")
        return f'Created "{doc["title"]}" (id {doc["id"]}).'

    async def edit_document(args: dict) -> str:
        doc = get(args)
        try:
            html, n = convert.find_replace(
                doc["html"], str(args["find"]), str(args.get("replace") or ""),
                bool(args.get("replace_all")),
            )  # fmt: skip
        except convert.EditError as exc:
            raise edit_error(exc) from exc
        return change(doc, html, f"Replaced {n} place{'s' if n != 1 else ''}.")

    async def replace_section(args: dict) -> str:
        doc = get(args)
        heading = str(args["heading"])
        try:
            html = convert.replace_section(doc["html"], heading, str(args.get("content") or ""))
        except convert.EditError as exc:
            raise edit_error(exc) from exc
        return change(doc, html, f'Rewrote the "{heading}" section.')

    async def add_to_document(args: dict) -> str:
        doc = get(args)
        after = str(args.get("after_section") or "").strip() or None
        at_start = bool(args.get("at_start"))
        try:
            html = convert.insert(doc["html"], str(args["content"]), after, at_start)
        except convert.EditError as exc:
            raise edit_error(exc) from exc
        where = (
            f'at the end of "{after}"' if after else "at the start" if at_start else "at the end"
        )
        return change(doc, html, f"Added text {where}.")

    async def rewrite_document(args: dict) -> str:
        doc = get(args)
        title = str(args.get("title") or "").strip() or None
        content = args.get("content")
        if content is None and title is None:
            raise ToolFailed("Give new content, a new title, or both.")
        html = convert.to_html(str(content)) if content is not None else doc["html"]
        note = "Renamed it." if content is None else "Rewrote it."
        return change(doc, html, note, title)

    async def delete_document(args: dict) -> str:
        doc = get(args)
        docs.trash(doc["id"])
        return f'Moved "{doc["title"]}" to the trash (the user can restore it for 30 days).'

    return [
        McpTool(
            "list_documents",
            "Find documents",
            "List the user's documents, most recently changed first, or find them by words in "
            "their title or text.",
            list_documents,
            {"query": {"type": "string", "description": "Words to look for (optional)"}},
            read_only=True,
        ),
        McpTool(
            "read_document",
            "Read a document",
            "Read a document as Markdown, with its headings. For long documents, read one "
            "section by its heading.",
            read_document,
            {"document": DOC, "section": {"type": "string", "description": "A heading (optional)"}},
            ["document"],
            read_only=True,
        ),
        McpTool(
            "create_document",
            "Create a document",
            "Create a new document from Markdown.",
            create_document,
            {"title": {"type": "string"}, "content": MARKDOWN},
            ["title"],
        ),
        McpTool(
            "edit_document",
            "Edit text",
            "Replace text in a document. 'find' must match the Markdown from read_document "
            "exactly and only once (or set replace_all). Use an empty 'replace' to delete.",
            edit_document,
            {
                "document": DOC,
                "find": {"type": "string", "description": "Exact text to replace"},
                "replace": {"type": "string", "description": "New text (Markdown)"},
                "replace_all": {"type": "boolean"},
            },
            ["document", "find"],
        ),
        McpTool(
            "replace_section",
            "Rewrite a section",
            "Replace everything under a heading (up to the next heading of the same level) "
            "with new Markdown. The heading stays unless the new content starts with one.",
            replace_section,
            {"document": DOC, "heading": {"type": "string"}, "content": MARKDOWN},
            ["document", "heading", "content"],
        ),
        McpTool(
            "add_to_document",
            "Add to a document",
            "Add Markdown at the end of a document, at its start, or at the end of a section.",
            add_to_document,
            {
                "document": DOC,
                "content": MARKDOWN,
                "after_section": {
                    "type": "string",
                    "description": "Add at the end of the section under this heading (optional)",
                },
                "at_start": {"type": "boolean", "description": "Add at the very start"},
            },
            ["document", "content"],
        ),
        McpTool(
            "rewrite_document",
            "Rewrite or rename a document",
            "Replace a whole document's content and/or its title. Formatting Markdown can't "
            "express is lost, so prefer the smaller edits when you can.",
            rewrite_document,
            {"document": DOC, "content": MARKDOWN, "title": {"type": "string"}},
            ["document"],
        ),
        McpTool(
            "delete_document",
            "Delete a document",
            "Move a document to the trash.",
            delete_document,
            {"document": DOC},
            ["document"],
            destructive=True,
        ),
    ]
