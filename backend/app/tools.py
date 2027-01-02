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
from amy_common import charts, diagrams
from amy_common.fetch import FetchError, allow_hosts, safe_fetch
from amy_common.images import MAX_BYTES, ImageError, Images
from amy_common.mcp import McpTool, ToolFailed

from app import batch, convert, suggest
from app.access import AccessError
from app.db import Conflict
from app.meeting import Meeting
from app.service import DocsError, Documents

INSTRUCTIONS = (
    "The user's documents (rich text, like Word or Google Docs), kept as pages in spaces (like "
    "a wiki: a team's, a project's, the user's own), each page possibly under another. See the "
    "spaces with list_spaces and a space's page tree with read_space. Find documents with "
    "list_documents, read them as Markdown with read_document, and change them with the editing "
    "tools: they edit just the part you name, keep the rest as it was, and save every change "
    "as a revision the user can undo. Prefer small edits (edit_document, replace_section, "
    "add_to_document) over rewriting a whole document. Put charts in with add_chart (give the "
    "numbers; it draws them), boxes-and-arrows diagrams with add_diagram (Mermaid source) and "
    "pictures with add_image. To propose changes for the user to "
    "review instead of making them, pass as_suggestion: they show as tracked changes the user "
    "accepts or rejects. Do that whenever the user asks you to suggest, or the document "
    "already has suggestions waiting (someone is reviewing changes in it). Comment on a "
    "passage with add_comment; read the user's comments with "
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
    def who() -> str:
        """Amy for the API key (chat); a bot's or person's own name otherwise."""
        return docs.suggester()

    def get(args: dict) -> dict:
        ref = str(args.get("document") or "")
        doc = docs.find(ref)
        if doc is None:
            recent = ", ".join(f'"{d["title"]}"' for d in docs.listing(limit=8))
            raise ToolFailed(
                f'No document "{ref}". Use list_documents to find it'
                + (f" (recent: {recent})." if recent else "; there are no documents yet.")
            )
        return doc

    def change(doc: dict, html: str, note: str, title: str | None = None,
               suggestion: bool = False) -> str:  # fmt: skip
        docs.need(doc, "editor")
        sid = None
        if suggestion:
            html, sid = suggest.as_suggestion(doc["html"], html, by=who())
            if sid is None:
                raise ToolFailed("That wouldn't change anything.")
            note = "Suggested: " + note[0].lower() + note[1:]
        try:
            saved = docs.save(
                doc["id"],
                html=html,
                title=title,
                author=who(),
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
        try:
            found = docs.listing(
                query,
                space=str(args.get("space") or "") or None,
                limit=25,
                sort=args.get("sort") or None,
                direction=args.get("dir") or None,
            )
        except DocsError as exc:
            raise ToolFailed(str(exc)) from exc
        spaces = {sp["id"]: sp["key"] for sp in docs.spaces()}
        if not found:
            return "No documents match." if query else "There are no documents yet."
        lines = []
        for d in found:
            when, who = _ago(d["updated_at"]), _who(d["updated_by"])
            where = spaces.get(d.get("space_id") or "", "")
            inside = f", in {where}" if where else ""
            line = f'- "{d["title"]}" (id {d["id"]}{inside}), updated {when} by {who}'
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
        html = suggest.accepted(doc["html"])
        try:
            body = convert.section_markdown(html, section) if section else convert.to_markdown(html)
        except convert.EditError as exc:
            raise edit_error(exc) from exc
        outline = convert.headings(html)
        place = docs.place_of(doc)
        trail = [place["space"]["key"]] if place["space"] else []
        trail += [a["title"] for a in place["ancestors"]]
        under = ", ".join(c["title"] for c in place["children"])
        head = [
            f"Title: {doc['title']}",
            *([f"In: {' › '.join(trail)}"] if trail else []),
            *([f"Pages under it: {under}"] if under else []),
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
        if args.get("pages") is not None:
            return create_pages(args)
        if not str(args.get("title") or "").strip():
            raise ToolFailed("Give the page a title, or give pages: a list of pages.")
        title = str(args.get("title") or "").strip()
        html = convert.to_html(str(args.get("content") or ""))
        parent = page_ref(args)
        space = str(args.get("space") or "") or None
        doc = docs.create(title, html, who(), "Created", space=space, parent=parent)
        sp = docs.db.space(doc["space_id"])
        return f'Created "{doc["title"]}" (id {doc["id"]}) in {sp["key"] if sp else "?"}.'

    def create_pages(args: dict) -> str:
        pages = args.get("pages")
        if not isinstance(pages, list) or not pages:
            raise ToolFailed("Give pages as a list of {title, content, ref, parent}.")
        refs = {str(p.get("ref") or "").strip() for p in pages if isinstance(p, dict)}
        items = []
        for p in pages:
            if not isinstance(p, dict):
                items.append(p)
                continue
            item = {k: p[k] for k in ("ref", "title") if k in p}
            if "content" in p:
                item["markdown"] = str(p.get("content") or "")
            parent = str(p.get("parent") or "").strip()
            if parent:
                found = None if parent in refs else docs.find(parent)
                item["parent"] = found["id"] if found else parent
            items.append(item)
        space = str(args.get("space") or "") or None
        try:
            out = batch.create_many(docs, items, space, bool(args.get("dry_run")),
                                    author=who())  # fmt: skip
        except DocsError as exc:
            raise ToolFailed(str(exc)) from exc
        if not out["ok"]:
            lines = [f"- item {x['index'] + 1}: {x['error']}" if x["index"] is not None
                     else f"- {x['error']}" for x in out["problems"]]  # fmt: skip
            raise ToolFailed("Nothing was saved. Fix these and try again:\n" + "\n".join(lines))
        key = out["space"]["key"]
        if out["dry_run"]:
            return f"All {len(out['pages'])} pages are fine; nothing saved yet (dry run) in {key}."
        made = ", ".join(f'"{p["title"]}" ({p["id"]})' for p in out["pages"][:20])
        more = f" and {len(out['pages']) - 20} more" if len(out["pages"]) > 20 else ""
        return f"Created {len(out['pages'])} pages in {key}: {made}{more}."

    async def meeting_notes(args: dict) -> str:
        try:
            m = Meeting.model_validate(args).model_dump()
        except ValueError as exc:
            raise ToolFailed(
                "Give the Calendar event's id, title and start (ISO date-time, as Calendar "
                "shows it), and its guests if any."
            ) from exc
        doc, created = docs.meeting_notes(m, who())
        made = "Made" if created else "Found"
        return f'{made} the meeting notes "{doc["title"]}" (id {doc["id"]}).'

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
        return change(doc, html, f"Added {what}.", suggestion=bool(args.get("as_suggestion")))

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

    async def add_diagram(args: dict) -> str:
        doc = get(args)
        try:
            source = diagrams.check(str(args.get("source") or ""))
        except diagrams.DiagramError as exc:
            raise ToolFailed(str(exc)) from exc
        caption = " ".join(str(args.get("caption") or "").split())
        md = diagrams.fence(source) + (f"\n\n*{caption}*" if caption else "")
        after = str(args.get("after_section") or "").strip() or None
        try:
            html = convert.insert(doc["html"], md, after, bool(args.get("at_start")))
        except convert.EditError as exc:
            raise edit_error(exc) from exc
        return change(doc, html, f"Added a {diagrams.kind_of(source)} diagram.",
                      suggestion=bool(args.get("as_suggestion")))  # fmt: skip

    async def add_image(args: dict) -> str:
        doc = get(args)
        url, data64 = str(args.get("url") or "").strip(), str(args.get("data") or "").strip()
        if bool(url) == bool(data64):
            raise ToolFailed("Give the image as a url or as base64 data (one of them).")
        if url:
            try:
                got = await safe_fetch(url, http=http(), allow=allow_hosts(), timeout=20,
                                       max_bytes=MAX_BYTES, who="Docs")  # fmt: skip
            except FetchError as exc:
                if "more than" in str(exc):
                    raise ToolFailed("That image is too big (15 MB at most).") from exc
                raise ToolFailed(f"Couldn't download it: {exc}") from exc
            if not got.ok:
                raise ToolFailed(f"Couldn't download it (HTTP {got.status}).")
            data = got.content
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
        docs.need(doc, "editor")
        made = docs.db.add_comment(doc["id"], who(), body, None, quote, cid=thread)
        change(doc, html, f'Commented on "{quote[:60]}".')
        await docs.commented(doc, made)
        docs.events.publish(doc["id"], {"type": "comments", "by": who()})
        return f'Added comment thread {thread} on "{quote[:80]}".'

    async def reply_comment(args: dict) -> str:
        doc = get(args)
        root = thread_of(doc, str(args.get("thread") or ""))
        body = str(args.get("text") or "").strip()
        if not body:
            raise ToolFailed("Write the reply's text.")
        made = docs.db.add_comment(doc["id"], who(), body, root["id"])
        docs.events.publish(doc["id"], {"type": "comments", "by": who()})
        await docs.commented(doc, made)
        return f"Replied in thread {root['id']}."

    async def resolve_comment(args: dict) -> str:
        doc = get(args)
        root = thread_of(doc, str(args.get("thread") or ""))
        resolved = args.get("resolved", True) is not False
        docs.need(doc, "editor")
        docs.db.resolve_thread(doc["id"], root["id"], resolved)
        if resolved:
            docs.settled(doc["id"], root["id"])
        docs.events.publish(doc["id"], {"type": "comments", "by": who()})
        return f"{'Resolved' if resolved else 'Reopened'} thread {root['id']}."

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
        ids = docs.trash(doc["id"])
        under = f" with the {len(ids) - 1} page(s) under it" if len(ids) > 1 else ""
        return f'Moved "{doc["title"]}"{under} to the trash (it can be restored for 30 days).'

    def page_ref(args: dict) -> str | None:
        ref = str(args.get("parent") or "").strip()
        if not ref:
            return None
        found = docs.find(ref)
        if found is None:
            raise ToolFailed(f'No document "{ref}" to put it under.')
        return found["id"]

    async def list_spaces(args: dict) -> str:
        found = docs.spaces()
        if not found:
            return "There are no spaces yet."
        lines = []
        for sp in found:
            mine = " (the user's own)" if sp["personal"] else ""
            about = f" — {sp['description'][:120]}" if sp["description"] else ""
            lines.append(f"- {sp['key']}: {sp['name']}{mine}, your role {sp['role']}{about}")
        return "\n".join(lines)

    async def read_space(args: dict) -> str:
        t = docs.tree(str(args.get("space") or ""))
        sp, pages = t["space"], t["pages"]
        kids: dict = {}
        for p in pages:
            kids.setdefault(p["parent_id"], []).append(p)
        lines = [f"{sp['key']}: {sp['name']} ({len(pages)} pages)"]

        def walk(parent, depth):
            for p in sorted(kids.get(parent, []), key=lambda x: x["position"]):
                home = " [home]" if p["id"] == sp.get("home_id") else ""
                lines.append(f"{'  ' * depth}- {p['title']} (id {p['id']}){home}")
                if depth < 20:
                    walk(p["id"], depth + 1)

        walk(None, 0)
        return "\n".join(lines)

    async def create_space(args: dict) -> str:
        sp = docs.create_space(str(args.get("key") or ""), str(args.get("name") or ""),
                               str(args.get("description") or ""))  # fmt: skip
        return f"Made space {sp['key']} ({sp['name']})."

    async def move_document(args: dict) -> str:
        doc = get(args)
        parent = page_ref(args)
        pos = args.get("position")
        index = int(pos) - 1 if isinstance(pos, int) and pos > 0 else None
        moved = docs.move(doc["id"], str(args.get("space") or "") or None, parent, index)
        if parent:
            where = f'under "{docs.db.get(parent)["title"]}"'
        else:
            where = f"at the top of {docs.db.space(moved['space_id'])['key']}"
        return f'Moved "{moved["title"]}" {where}.'

    def guarded(run):
        """Access and Docs errors read as a failed tool call, in words Amy can pass on."""

        async def wrapper(args: dict) -> str:
            try:
                return await run(args)
            except (AccessError, DocsError) as exc:
                raise ToolFailed(str(exc)) from None

        return wrapper

    out = [
        McpTool(
            "list_documents",
            "Find documents",
            "List the user's documents, most recently changed first (or sorted by name or by who "
            "changed them last), or find them by words in their title or text.",
            list_documents,
            {
                "query": {"type": "string", "description": "Words to look for (optional)"},
                "space": {"type": "string", "description": "Only this space (its key, optional)"},
                "sort": {
                    "type": "string",
                    "enum": ["updated", "name", "updated_by"],
                    "description": "Order: updated (default, newest first), name, or updated_by",
                },
                "dir": {
                    "type": "string",
                    "enum": ["asc", "desc"],
                    "description": "Direction (optional; newest first and A to Z by default)",
                },
            },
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
            "Create a new document from Markdown. To set up many pages at once (a page "
            "tree), give pages instead: all are checked first, and none is saved unless all "
            "are fine.",
            create_document,
            {
                "title": {"type": "string"},
                "pages": {
                    "type": "array",
                    "description": "Many pages in one go, instead of title and content. Each "
                    "has a title, content (Markdown), and optionally a ref of your own and a "
                    "parent: another page's ref in this list, or an existing page (id or "
                    "title). All go into one space.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "title": {"type": "string"},
                            "content": {"type": "string"},
                            "ref": {"type": "string"},
                            "parent": {"type": "string"},
                        },
                        "required": ["title"],
                    },
                },
                "dry_run": {
                    "type": "boolean",
                    "description": "With pages: only check them, save nothing",
                },
                "content": MARKDOWN,
                "space": {
                    "type": "string",
                    "description": "The space's key (default: the user's own)",
                },
                "parent": {"type": "string", "description": "A page to put it under (id or title)"},
            },
            [],
        ),
        McpTool(
            "meeting_notes",
            "Meeting notes",
            "Open the notes page of a Calendar event, or make it the first time: a page with "
            "the event's title, time and guests, and places for the agenda, notes and action "
            "items. The page links back to the event, and Calendar's event opens it.",
            meeting_notes,
            {
                "event": {"type": "string", "description": "The Calendar event's id"},
                "occurrence": {
                    "type": "string",
                    "description": "For one meeting of a repeating event: its start date",
                },
                "title": {"type": "string"},
                "start": {"type": "string", "description": "ISO date-time, e.g. 2027-01-05T14:00"},
                "end": {"type": "string", "description": "ISO date-time (optional)"},
                "all_day": {"type": "boolean"},
                "tz": {"type": "string", "description": "Time zone name (optional)"},
                "guests": {"type": "array", "items": {"type": "string"}},
            },
            ["event", "start"],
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
                "as_suggestion": AS_SUGGESTION,
            },
            ["document", "type", "labels", "series"],
        ),
        McpTool(
            "add_diagram",
            "Add a diagram",
            "Draw boxes and arrows in a document from Mermaid source: flowcharts, sequence, "
            "state, class and ER diagrams, timelines, Gantt charts, mind maps. Docs draws it, it "
            "can be edited later, and it exports to Markdown as a ```mermaid block (GitHub draws "
            'those too). Example source: "flowchart LR\\n  Idea --> Draft --> Review --> Done". '
            "For charts of numbers, use add_chart.",
            add_diagram,
            {
                "document": DOC,
                "source": {
                    "type": "string",
                    "description": "Mermaid source, starting with the diagram type (flowchart "
                    "LR, sequenceDiagram, stateDiagram-v2, classDiagram, erDiagram, gantt...)",
                },
                "caption": {"type": "string", "description": "A line under the diagram"},
                **WHERE,
                "as_suggestion": AS_SUGGESTION,
            },
            ["document", "source"],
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
                "as_suggestion": AS_SUGGESTION,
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
        McpTool(
            "list_spaces",
            "List spaces",
            "List the spaces (groups of pages, like a wiki's: a team's, a project's, the user's "
            "own) with your role in each.",
            list_spaces,
            read_only=True,
        ),
        McpTool(
            "read_space",
            "Read a space's page tree",
            "Show a space's pages as a tree (which page is under which), with their ids.",
            read_space,
            {"space": {"type": "string", "description": "The space's key, like ENG"}},
            ["space"],
            read_only=True,
        ),
        McpTool(
            "create_space",
            "Create a space",
            "Make a new space (a group of pages, like a wiki for a team or a project).",
            create_space,
            {
                "key": {"type": "string", "description": "2-10 letters or digits, like ENG"},
                "name": {"type": "string"},
                "description": {"type": "string"},
            },
            ["key", "name"],
        ),
        McpTool(
            "move_document",
            "Move a page",
            "Put a page under another page, or at the top of a space. The pages under it move "
            "with it.",
            move_document,
            {
                "document": DOC,
                "parent": {
                    "type": "string",
                    "description": "The page to put it under (id or title)",
                },
                "space": {"type": "string", "description": "Or a space's key: its top level"},
                "position": {
                    "type": "integer",
                    "description": "1 = first among its new siblings (default: last)",
                },
            },
            ["document"],
        ),
    ]
    for t in out:
        t.run = guarded(t.run)
    return out
