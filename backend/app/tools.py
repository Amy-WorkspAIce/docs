"""Amy's tools for Docs (served over MCP at /mcp).

Amy reads and writes Markdown and addresses documents by id or title and parts of them by
heading; app.convert turns that into precise edits of the stored HTML. Every change is a
revision by "amy", so the user can see and undo it; only deleting asks first.
"""

import base64
import binascii
import time
from collections.abc import Callable

import httpx
from amy_common import charts
from amy_common.images import MAX_BYTES, ImageError, Images
from amy_common.mcp import McpTool, ToolFailed

from app import convert, suggest
from app.db import Conflict
from app.service import Documents

INSTRUCTIONS = (
    "The user's documents (rich text, like Word or Google Docs). Find them with "
    "list_documents, read them as Markdown with read_document, and change them with the editing "
    "tools: they edit just the part you name, keep the rest as it was, and save every change "
    "as a revision the user can undo. Prefer small edits (edit_document, replace_section, "
    "add_to_document) over rewriting a whole document. Put charts in with add_chart (give the "
    "numbers; it draws them) and pictures with add_image. To propose changes for the user to "
    "review instead of making them, pass as_suggestion: they show as tracked changes the user "
    "accepts or rejects. Comment on a passage with add_comment; read the user's comments with "
    "list_comments."
)

READ_LIMIT = 30_000

DOC = {"type": "string", "description": "The document's id or exact title"}
MARKDOWN = {"type": "string", "description": "Markdown (headings, lists, tables, links...)"}
AS_SUGGESTION = {
    "type": "boolean",
    "description": "Propose the change as a tracked suggestion the user accepts or rejects",
}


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


WHERE = {
    "after_section": {
        "type": "string",
        "description": "Put it at the end of the section under this heading (optional)",
    },
    "at_start": {"type": "boolean", "description": "Put it at the very start"},
}


def tools(docs: Documents, images: Images, http: Callable[[], httpx.AsyncClient]) -> list[McpTool]:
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

    def change(doc: dict, html: str, note: str, title: str | None = None,
               suggestion: bool = False) -> str:  # fmt: skip
        sid = None
        if suggestion:
            html, sid = suggest.as_suggestion(doc["html"], html)
            if sid is None:
                raise ToolFailed("That wouldn't change anything.")
            note = "Suggested: " + note[0].lower() + note[1:]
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
        done = f'Saved "{saved["title"]}" (id {saved["id"]}, version {saved["version"]}). {note}'
        if sid:
            done += f" Suggestion {sid} is waiting for the user to accept or reject it."
        return done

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
        html = suggest.accepted(doc["html"])  # how it reads once its suggestions are accepted
        try:
            body = convert.section_markdown(html, section) if section else convert.to_markdown(html)
        except convert.EditError as exc:
            raise edit_error(exc) from exc
        outline = convert.headings(html)
        head = [
            f"Title: {doc['title']}",
            f"Id: {doc['id']} · version {doc['version']} · updated {_ago(doc['updated_at'])} "
            f"by {_who(doc['updated_by'])}",
        ]
        if outline:
            head.append("Headings: " + " / ".join("#" * lvl + " " + t for lvl, t in outline))
        pending = suggest.listing(doc["html"])
        if pending:
            head.append(
                f"{len(pending)} suggestion(s) are waiting for review; the text below shows them "
                "accepted (list_suggestions shows each one)."
            )
        open_threads = [c for c in docs.db.comments(doc["id"]) if c["id"] == c["thread"]
                        and c["resolved_at"] is None]  # fmt: skip
        if open_threads:
            head.append(f"{len(open_threads)} open comment thread(s) (list_comments).")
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
        return change(doc, html, f"Replaced {n} place{'s' if n != 1 else ''}.",
                      suggestion=bool(args.get("as_suggestion")))  # fmt: skip

    async def replace_section(args: dict) -> str:
        doc = get(args)
        heading = str(args["heading"])
        try:
            html = convert.replace_section(doc["html"], heading, str(args.get("content") or ""))
        except convert.EditError as exc:
            raise edit_error(exc) from exc
        return change(doc, html, f'Rewrote the "{heading}" section.',
                      suggestion=bool(args.get("as_suggestion")))  # fmt: skip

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
        return change(doc, html, f"Added text {where}.",
                      suggestion=bool(args.get("as_suggestion")))  # fmt: skip

    async def rewrite_document(args: dict) -> str:
        doc = get(args)
        title = str(args.get("title") or "").strip() or None
        content = args.get("content")
        if content is None and title is None:
            raise ToolFailed("Give new content, a new title, or both.")
        html = convert.to_html(str(content)) if content is not None else doc["html"]
        note = "Renamed it." if content is None else "Rewrote it."
        as_suggestion = content is not None and bool(args.get("as_suggestion"))
        return change(doc, html, note, title, suggestion=as_suggestion)

    def place(doc: dict, src: str, alt: str, caption: str, args: dict, what: str) -> str:
        alt = " ".join(alt.replace("[", "(").replace("]", ")").split())
        caption = " ".join(caption.split())
        md = f"![{alt}]({src})" + (f"\n\n*{caption}*" if caption else "")
        after = str(args.get("after_section") or "").strip() or None
        try:
            html = convert.insert(doc["html"], md, after, bool(args.get("at_start")))
        except convert.EditError as exc:
            raise edit_error(exc) from exc
        return change(doc, html, f"Added {what}.")

    async def add_chart(args: dict) -> str:
        doc = get(args)
        title = str(args.get("title") or "").strip()
        try:
            png = charts.render(
                str(args.get("type") or "bar"),
                args.get("labels") or [],
                args.get("series") or [],
                title=title,
                x_label=str(args.get("x_label") or ""),
                y_label=str(args.get("y_label") or ""),
            )
        except charts.ChartError as exc:
            raise ToolFailed(str(exc)) from exc
        src = images.save(png)
        return place(doc, src, title or "Chart", str(args.get("caption") or ""), args,
                     f'a {args.get("type") or "bar"} chart')  # fmt: skip

    async def add_image(args: dict) -> str:
        doc = get(args)
        url, data64 = str(args.get("url") or "").strip(), str(args.get("data") or "").strip()
        if bool(url) == bool(data64):
            raise ToolFailed("Give the image as a url or as base64 data (one of them).")
        if url:
            if not url.lower().startswith(("http://", "https://")):
                raise ToolFailed("The url must start with http:// or https://.")
            try:
                async with http().stream("GET", url, timeout=20, follow_redirects=True) as resp:
                    if resp.status_code >= 400:
                        raise ToolFailed(f"Couldn't download it (HTTP {resp.status_code}).")
                    data = b""
                    async for chunk in resp.aiter_bytes():
                        data += chunk
                        if len(data) > MAX_BYTES:
                            raise ToolFailed("That image is too big (15 MB at most).")
            except httpx.HTTPError as exc:
                raise ToolFailed(f"Couldn't download it ({exc.__class__.__name__}).") from exc
        else:
            try:
                data = base64.b64decode(data64.split(",", 1)[-1], validate=True)
            except (binascii.Error, ValueError) as exc:
                raise ToolFailed("That isn't valid base64.") from exc
        try:
            src = images.save(data)
        except ImageError as exc:
            raise ToolFailed(str(exc)) from exc
        alt = str(args.get("alt") or "").strip() or "Image"
        return place(doc, src, alt, str(args.get("caption") or ""), args, "an image")

    # ---- comments ----

    def thread_of(doc: dict, ref: str) -> dict:
        roots = [c for c in docs.db.comments(doc["id"]) if c["id"] == c["thread"]]
        found = next((c for c in roots if c["id"] == ref), None)
        if found is None:
            raise ToolFailed(
                f'No comment thread "{ref}". list_comments shows the threads and their ids.'
            )
        return found

    async def list_comments(args: dict) -> str:
        doc = get(args)
        everything = docs.db.comments(doc["id"])
        anchored = suggest.anchored_text(doc["html"])
        show_resolved = bool(args.get("include_resolved"))
        out = []
        for root in [c for c in everything if c["id"] == c["thread"]]:
            if root["resolved_at"] and not show_resolved:
                continue
            on = anchored.get(root["id"])
            where = f'on "{on[:120]}"' if on else f'(its text "{root["quote"][:80]}" was removed)'
            state = " [resolved]" if root["resolved_at"] else ""
            lines = [f"- Thread {root['id']}{state} {where}:"]
            for c in [x for x in everything if x["thread"] == root["id"]]:
                lines.append(f"  - {_who(c['author'])}, {_ago(c['created_at'])}: {c['body']}")
            out.append("\n".join(lines))
        if not out:
            return "No open comments." if not show_resolved else "No comments."
        return "\n".join(out)

    async def add_comment(args: dict) -> str:
        doc = get(args)
        body = str(args.get("text") or "").strip()
        if not body:
            raise ToolFailed("Write the comment's text.")
        quote = str(args.get("quote") or "")
        thread = suggest.new_id()
        try:
            html = suggest.anchor(doc["html"], quote, thread)
        except suggest.QuoteNotFound as exc:
            raise ToolFailed(str(exc)) from exc
        docs.db.add_comment(doc["id"], "amy", body, None, quote, cid=thread)
        change(doc, html, f'Commented on "{quote[:60]}".')
        docs.events.publish(doc["id"], {"type": "comments", "by": "amy"})
        return f'Added comment thread {thread} on "{quote[:80]}".'

    async def reply_comment(args: dict) -> str:
        doc = get(args)
        root = thread_of(doc, str(args.get("thread") or ""))
        body = str(args.get("text") or "").strip()
        if not body:
            raise ToolFailed("Write the reply's text.")
        docs.db.add_comment(doc["id"], "amy", body, root["id"])
        docs.events.publish(doc["id"], {"type": "comments", "by": "amy"})
        return f"Replied in thread {root['id']}."

    async def resolve_comment(args: dict) -> str:
        doc = get(args)
        root = thread_of(doc, str(args.get("thread") or ""))
        resolved = args.get("resolved", True) is not False
        docs.db.resolve_thread(doc["id"], root["id"], resolved)
        docs.events.publish(doc["id"], {"type": "comments", "by": "amy"})
        return f"{'Resolved' if resolved else 'Reopened'} thread {root['id']}."

    # ---- suggestions ----

    async def list_suggestions(args: dict) -> str:
        doc = get(args)
        found = suggest.listing(doc["html"])
        if not found:
            return "No suggestions are waiting."
        out = []
        for s in found:
            bits = []
            if s["deleted"]:
                bits.append(f'removes "{s["deleted"][:200]}"')
            if s["inserted"]:
                bits.append(f'adds "{s["inserted"][:200]}"')
            out.append(f"- {s['id']} by {_who(s['by'])}: {' and '.join(bits)}")
        return "\n".join(out)

    def resolve(args: dict, accept: bool) -> str:
        doc = get(args)
        pending = {s["id"] for s in suggest.listing(doc["html"])}
        if not pending:
            return "No suggestions are waiting."
        ids = args.get("ids")
        if ids:
            unknown = [i for i in ids if i not in pending]
            if unknown:
                raise ToolFailed(
                    f"No suggestion {', '.join(unknown)}. Waiting: {', '.join(sorted(pending))}."
                )
            chosen = set(ids)
        else:
            chosen = pending
        fn = suggest.accepted if accept else suggest.rejected
        verb = "Accepted" if accept else "Rejected"
        return change(doc, fn(doc["html"], chosen), f"{verb} {len(chosen)} suggestion(s).")

    async def accept_suggestions(args: dict) -> str:
        return resolve(args, True)

    async def reject_suggestions(args: dict) -> str:
        return resolve(args, False)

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
                "as_suggestion": AS_SUGGESTION,
            },
            ["document", "find"],
        ),
        McpTool(
            "replace_section",
            "Rewrite a section",
            "Replace everything under a heading (up to the next heading of the same level) "
            "with new Markdown. The heading stays unless the new content starts with one.",
            replace_section,
            {
                "document": DOC,
                "heading": {"type": "string"},
                "content": MARKDOWN,
                "as_suggestion": AS_SUGGESTION,
            },  # fmt: skip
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
                "as_suggestion": AS_SUGGESTION,
            },
            ["document", "content"],
        ),
        McpTool(
            "rewrite_document",
            "Rewrite or rename a document",
            "Replace a whole document's content and/or its title. Formatting Markdown can't "
            "express is lost, so prefer the smaller edits when you can.",
            rewrite_document,
            {
                "document": DOC,
                "content": MARKDOWN,
                "title": {"type": "string"},
                "as_suggestion": AS_SUGGESTION,
            },  # fmt: skip
            ["document"],
        ),
        McpTool(
            "add_chart",
            "Add a chart",
            "Draw a chart from numbers and put it in a document (as an image, so it also "
            "exports to Word). Types: bar, horizontal_bar, stacked_bar, line, area, pie, scatter. "
            'Example: labels ["Q1","Q2","Q3"], series [{"name": "Revenue", "values": [12, 15, '
            "19]}]. At most 8 series; a pie takes one.",
            add_chart,
            {
                "document": DOC,
                "type": {"type": "string", "enum": list(charts.KINDS)},
                "title": {"type": "string"},
                "labels": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "One per value: categories or dates along the axis",
                },
                "series": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string"},
                            "values": {"type": "array", "items": {"type": "number"}},
                        },
                        "required": ["values"],
                    },
                },
                "x_label": {"type": "string"},
                "y_label": {"type": "string"},
                "caption": {"type": "string", "description": "A line under the chart"},
                **WHERE,
            },
            ["document", "type", "labels", "series"],
        ),
        McpTool(
            "add_image",
            "Add an image",
            "Put a picture in a document, from a web address or base64 data (PNG, JPEG, GIF "
            "or WebP). For charts of numbers, use add_chart instead.",
            add_image,
            {
                "document": DOC,
                "url": {"type": "string", "description": "http(s) address of the image"},
                "data": {"type": "string", "description": "Base64 image data"},
                "alt": {"type": "string", "description": "What the image shows"},
                "caption": {"type": "string", "description": "A line under the image"},
                **WHERE,
            },
            ["document"],
        ),
        McpTool(
            "list_comments",
            "Read comments",
            "The comment threads on a document: who said what, and the text each is on.",
            list_comments,
            {"document": DOC, "include_resolved": {"type": "boolean"}},
            ["document"],
            read_only=True,
        ),
        McpTool(
            "add_comment",
            "Comment on text",
            "Start a comment thread on a passage. 'quote' is a short exact phrase from "
            "read_document that the comment is about.",
            add_comment,
            {"document": DOC, "quote": {"type": "string"}, "text": {"type": "string"}},
            ["document", "quote", "text"],
        ),
        McpTool(
            "reply_comment",
            "Reply to a comment",
            "Reply in a comment thread (ids from list_comments).",
            reply_comment,
            {"document": DOC, "thread": {"type": "string"}, "text": {"type": "string"}},
            ["document", "thread", "text"],
        ),
        McpTool(
            "resolve_comment",
            "Resolve a comment",
            "Mark a comment thread resolved (resolved=false reopens it).",
            resolve_comment,
            {"document": DOC, "thread": {"type": "string"}, "resolved": {"type": "boolean"}},
            ["document", "thread"],
        ),
        McpTool(
            "list_suggestions",
            "List suggestions",
            "Tracked changes waiting for review: who suggested them and what they add or remove.",
            list_suggestions,
            {"document": DOC},
            ["document"],
            read_only=True,
        ),
        McpTool(
            "accept_suggestions",
            "Accept suggestions",
            "Accept tracked changes: these ids, or all of them.",
            accept_suggestions,
            {"document": DOC, "ids": {"type": "array", "items": {"type": "string"}}},
            ["document"],
        ),
        McpTool(
            "reject_suggestions",
            "Reject suggestions",
            "Reject tracked changes: these ids, or all of them.",
            reject_suggestions,
            {"document": DOC, "ids": {"type": "array", "items": {"type": "string"}}},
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
