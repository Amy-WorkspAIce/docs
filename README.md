# Docs

Documents for [Amy-WorkspAIce](https://github.com/Amy-WorkspAIce): a rich-text editor like Word
or Google Docs that **Amy can work in**. Ask in chat ("write a project brief", "add a risks
section to my Q3 plan", "what did I decide in the offsite notes?") and Amy finds, reads, writes
and edits your documents. Every change, yours or Amy's, is kept in the document's history.

## Features (v0.3)

- **Editor** (TipTap/ProseMirror): headings, bold/italic/underline/strike, code, highlight,
  links, bulleted, numbered and check lists, quotes, code blocks, tables, dividers, alignment,
  **images** (toolbar, paste or drop; resize by dragging a corner or 25/50/75/100%; align
  left, center or right). Saves as you type.
- **Edit together, live**: everyone with the document open sees each other's changes and
  cursors (with names) as they type. Set your name in Settings.
- **Writing help** (through the AI Platform): select text and pick Improve, Fix spelling &
  grammar, Shorter, Longer, Summarize, a tone, Translate, or say what to do; or Continue
  writing at the cursor. The result streams in; replace the selection or insert it below.
- **Comments** on any passage: threads with replies, resolve and reopen. Amy can comment
  and reply too.
- **Suggesting mode** (track changes): your edits show as insertions and strike-throughs
  for others to accept or reject, one by one or all at once. Amy can suggest instead of
  editing.
- **History**: every version, who made it (you or Amy) and what changed; preview and restore.
- **Live**: when Amy changes a document you have open, it updates in place. If you were typing
  at the same moment, you choose which version to keep (the other stays in history).
- **Import** Word (.docx, pictures included), Markdown, HTML and text; **export** Word,
  Markdown, HTML (images embedded), or print to PDF. Exports show pending suggestions as
  accepted (and leave comments out).
- **Search** titles and text; **trash** keeps deleted documents for 30 days.
- **Amy's tools (MCP)** at `/mcp`: `list_documents`, `read_document` (Markdown, or one section
  by heading), `create_document`, `edit_document` (find and replace), `replace_section`,
  `add_to_document`, `add_chart` (bar, line, area, pie, scatter... drawn from numbers),
  `add_image` (from a URL or base64), `rewrite_document`, `delete_document` (asks first);
  `list_comments`, `add_comment`, `reply_comment`, `resolve_comment`; `list_suggestions`,
  `accept_suggestions`, `reject_suggestions`. The edit tools take `as_suggestion` to propose
  a change as tracked changes instead of making it. Edits touch only the part they name, so
  formatting elsewhere survives. Amy reads documents with suggestions accepted.

## Install

From the **hub**: install the AI Platform first, then Docs. The hub connects Docs to the AI
Platform (it appears under *Settings → Connected apps* there), and **Open** signs you in.

Standalone:

```bash
docker run -d --name amy-docs -p 8500:8500 -v amy-docs-data:/data ghcr.io/amy-workspaice/docs
docker logs amy-docs   # prints the generated API key once
```

Then connect it in the AI Platform: *Settings → Connected apps → Add*, URL
`http://<host>:8500/mcp`, and Docs' API key.

| Variable | Default | |
|---|---|---|
| `AMY_API_KEY` | generated into `/data/secrets/api_key` | Key for the web UI, API and MCP. |
| `AMY_DATA_DIR` | `/data` | SQLite database and secrets. |
| `AMY_TRASH_DAYS` | `30` | Days deleted documents are kept. |
| `AMY_AI_URL`, `AMY_AI_KEY` | | The AI Platform, for writing help in the editor (the hub sets these). |

## API

All under `/api`, with `Authorization: Bearer <key>`:

| Method | Path | |
|---|---|---|
| GET/POST | `/api/documents` | List (`?q=` searches, `?trash=true`) or create (`{title, html? , markdown?}`). |
| GET/PUT/DELETE | `/api/documents/{id}` | Read; save `{title?, html?, base_version?}` (409 with the current document if it changed since `base_version`); move to trash (`?forever=true` from the trash). |
| POST | `/api/documents/{id}/restore` | Take it out of the trash. |
| GET | `/api/documents/{id}/revisions[/{rev}]` | History; one version with its HTML. |
| POST | `/api/documents/{id}/revisions/{rev}/restore` | Restore a version (as a new one). |
| GET | `/api/documents/{id}/export?format=md\|html\|docx` | Download. |
| POST | `/api/import` | Multipart `file`: .docx, .md, .html, .txt. |
| POST | `/api/images` | Multipart `file` (PNG, JPEG, GIF, WebP): `{src}` to use in a document. |
| GET | `/images/{name}` | A stored image. No key needed (an `<img>` can't send one): the random name is the key. |
| GET/POST | `/api/documents/{id}/comments` | Threads (with the text each is on), or add a comment (`{body, quote?}` starts a thread, `{body, thread}` replies). |
| PATCH | `/api/documents/{id}/comments/{thread}` | `{resolved}`. |
| DELETE | `/api/documents/{id}/comments/{comment}` | A reply, or the whole thread by its first comment. |
| GET | `/api/documents/{id}/suggestions` | Pending suggestions: `{id, by, inserted, deleted}`. |
| POST | `/api/documents/{id}/suggestions/accept\|reject` | `{ids?}` (all if left out). |
| GET/PUT | `/api/settings` | `{ai, ai_model}`: the model for writing help (empty: the first chat model). |
| GET | `/api/ai/models` | The AI Platform's chat models. |
| POST | `/api/ai/write` | `{action, html\|text, instruction?, language?, title?}`: server-sent events `{text}`... `{done}` or `{error}`. |
| POST | `/api/convert/html`, `/api/convert/markdown` | Markdown to editor HTML and back. |
| WS | `/api/collab/{id}` | Live editing (first message `{type: auth, key, name, color}`; see `app/collab.py`). |
| GET | `/api/events[?document=id]` | Server-sent events: `{type: created\|changed\|deleted\|comments, document, version, by, client}`. |
| POST | `/mcp` | MCP (Streamable HTTP, JSON responses). |

## Develop

```bash
cd backend && pip install -e ".[dev]" && ruff check . && ruff format --check . && pytest
AMY_DATA_DIR=./data AMY_API_KEY=dev AMY_STATIC_DIR=../frontend/dist uvicorn app.main:create_app --factory --port 8500
cd frontend && npm ci && npm run dev   # proxies /api and /mcp to :8500
```

Design notes: [docs/design.md](docs/design.md). Decision: strategy ADR-0011.

## License

[AGPL-3.0-or-later](LICENSE). You may self-host, modify, and redistribute it. If you
offer a modified version to users over a network, you must publish your changes.
