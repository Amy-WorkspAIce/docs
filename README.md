# Docs

Documents for [Amy-WorkspAIce](https://github.com/Amy-WorkspAIce): a rich-text editor like Word
or Google Docs that **Amy can work in**. Ask in chat ("write a project brief", "add a risks
section to my Q3 plan", "what did I decide in the offsite notes?") and Amy finds, reads, writes
and edits your documents. Every change, yours or Amy's, is kept in the document's history.

## Code and diagrams (v0.13, AMY-187)

- **Meeting notes for Calendar events** (0.16, AMY-220): Calendar's **Meeting notes** button
  opens `/meeting?event=…`, which finds the event's notes page or makes it (title, time,
  attendees, then Agenda, Notes and Action items; one page per meeting of a repeating event).
  The page shows which event it's for, with **Open in Calendar**. `POST /api/meetings` does
  the same, `GET /api/documents/{id}` includes `meeting`, and Amy has `meeting_notes`.
- **Sort the page list** (0.16, AMY-212) by last changed, name or who changed it last, either
  way, like Home's Files page (`GET /api/documents?sort=&dir=`; `list_documents` takes them).
- **Code blocks keep their language** through Markdown import, editing, `?format=markdown` and
  export (```` ```python ```` stays ```` ```python ````), with a language picker on each block and
  highlighting for common languages. Unknown languages stay plain.
- **Mermaid diagrams**: a ```` ```mermaid ```` block is drawn as a diagram (flowchart, sequence,
  state, class, ER, Gantt, timeline, mind map...). **Edit diagram** shows the source with a live
  preview; a diagram that doesn't parse shows its source and the error. Mermaid loads only on
  pages that have one. Revision previews draw them too.
- **Word export** keeps a diagram as its Mermaid source under a "Diagram (Mermaid source)" label
  (Word can't draw Mermaid); Markdown export keeps the block, which GitHub also draws.
- **Amy's `add_diagram` tool** puts a diagram in a document from Mermaid source, checked first.

## Bots and Markdown (v0.11)

- **A bot makes only what its grant names** (AMY-182): a hub service account may create a space
  only if its Docs grant names the key (`amy.py request --app docs:SBE:editor`); other keys are
  refused, naming the grant to add. A space someone makes later with that key is shared with the
  bot at its role.
- **Making that space needs no admin right** (AMY-249): with an editor grant, "Change pages"
  (`pages:write`) is enough to make a space the grant names, and only that one. Its sponsor then
  owns it and the bot is its editor, so its settings and sharing still need `spaces:admin`. A
  viewer grant can't make it, and the hub's note says what a grant still lacks.
- **No scopes, no access** (AMY-129): a hub service account may only do what its scopes list. A
  grant from an Admin Dashboard too old to send scopes may do nothing (a 403 asks to update the
  Admin Dashboard), and a key given only a role gets least privilege: a viewer reads, an editor
  reads and writes, never `spaces:admin`.
- **What a bot makes is shared with its sponsor** (AMY-183): the person who made or approved the
  account in the hub gets editor on the spaces it creates (the install's owner if none); the
  response says who (`shared_with`).
- **Update from Markdown** (AMY-184): `PUT`/`PATCH /api/documents/{id}` take `markdown` as well
  as `html` (converted the same way as on create; not both), and `GET /api/documents/{id}?format=markdown`
  adds the page as `markdown`, so a script can keep pages in step with Markdown files.
- **Many pages in one call** (AMY-251): `POST /api/documents/batch` `{space?, pages, dry_run?}` makes
  a page tree at once, up to 500 pages: each page has a `title`, `markdown` or `html`, and
  optionally a `ref` of your own and a `parent` (another page's `ref` in the call, or an existing
  page's id). All go into one space (`space`, else the existing parents' space, else your own).
  Every problem is listed at once with the page it's about, and nothing is saved unless all are
  fine (422); `dry_run` only checks (200). Saved in one transaction (201), pages after any
  already under the same parent; open pages hear about each. Amy's `create_document` takes
  `pages` the same way.

## Features (v0.8)

- **Files for Home** (v0.8): `GET/PATCH/DELETE /api/files` (from `amy_common.files`) lists the
  pages you can see, with spaces as folders, so the Home app shows them next to files from the
  other apps. Home calls it with a 5-minute access token from the hub, as you.
- **Scopes for service accounts** (v0.7): every API route and Amy tool belongs to a scope
  (`pages:read`, `pages:write`, `comments:read`, `comments:write`, `spaces:admin`, `ai:use`; the
  list is in `amy-app.json` and `GET /api/scopes`). A service account only gets what its scopes
  allow, in the spaces it was given; keys, backups and settings are never open to one. Without
  `pages:write` it only watches live editing. Keys from before keep their role's scopes.
- **Import from Confluence** (Settings): from Confluence Cloud (site, email and an API token,
  used only while the import runs) or a space's HTML export (zip, also from Server and Data
  Center). Each space comes in as a space here with its page tree in the same order, page
  content (panels, code, expand sections, status, task lists, tables), pictures, attached
  files, links between pages, comments (inline ones on their text), authors and dates.
  Confluence links keep working: `/wiki/spaces/…/pages/123/…` and
  `/pages/viewpage.action?pageId=123` on Docs' address open the imported page. Pages that had
  view restrictions are listed when it's done. Running it again picks up where it stopped.
  Left out: page history, labels, restrictions, watchers; macros with no equivalent here
  (Jira lists, roadmaps) become a note saying what was there.
- **Attached files** (PDFs, spreadsheets…) are linked from pages and always download.
- **Links between pages**: Ctrl/Cmd+click a link while editing (a plain click when reading).

- **A wiki, like Confluence**: pages live in **spaces** (a team or a topic, with a short key
  like `ENG`), nested in a **page tree** in the sidebar. Drag a page onto another to put it
  inside, or above or below one to reorder (or use **Move** on phones); the pages under it
  move with it, also to another space. Each page shows where it is (breadcrumbs) and the
  pages under it; a space has a front page with its home page, top pages and recent changes.
- **Accounts and sharing** (opened from the hub): everyone signs in with their hub account
  and has their own space. A space's owner shares it with people as viewer (read and
  comment) or editor (write, add, move, delete), or with everyone signed in; a single page
  can be shared on its own (with the pages under it). *Shared with me* lists what others
  shared. Changes are saved under each person's name. Viewers see live edits read-only.
- **Nothing typed is lost** (0.15): when Amy or a script changes a page you have open, the
  change is merged in block by block, so typing that wasn't saved yet stays (a part you were
  both changing keeps your version; theirs is in History). If the connection drops or Docs
  restarts, keep writing: your changes stay in the browser and go in when it's back, merged
  with what others did meanwhile. Live editing rooms are kept across restarts.
- **One live connection per browser** (0.15): every Docs tab shares one stream of changes
  (opened by one tab, passed to the others), so many open tabs never stall a page.
- **Service keys** for scripts and agents: a named bot with its own key, scoped to the spaces
  you pick (Settings, admins). Service accounts made in the hub show up here too.
- **Export by space**: the export is a folder per space, nested like the page tree.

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
  and reply too. With Directory installed, comment, suggestion and revision authors show the
  name and photo from their own card there, and clicking a name opens the card.
- **Suggesting mode** (track changes): your edits show as insertions and strike-throughs
  for others to accept or reject, one by one or all at once, credited to you by name. It
  covers everything that adds words or blocks: typing, pasting, writing help (credited to
  Amy), images, dividers and new code blocks; editing a code block or diagram suggests a
  new version of it (the old one shows as removed until you accept). It stays on for that
  page when you come back. Amy and scripts can suggest instead of editing too.
- **History**: every version, who made it (you or Amy) and what changed; preview and restore.
- **Live**: when Amy changes a document you have open, it updates in place. If you were typing
  at the same moment, you choose which version to keep (the other stays in history).
- **Import** Word (.docx, pictures included), Markdown, HTML and text; **export** Word,
  Markdown, HTML (images embedded), or print to PDF. Exports show pending suggestions as
  accepted (and leave comments out). Word exports have real links, a repeating table header
  row and code in a "Code" style, so a copy saved by Word imports back the same (title,
  code blocks and diagrams, checklist, divider, quotes).
- **Search** titles and text; **trash** keeps deleted documents for 30 days.
- **Amy's tools (MCP)** at `/mcp`: `list_spaces`, `read_space` (its page tree), `create_space`,
  `move_document`, `list_documents`, `read_document` (Markdown, or one section
  by heading), `create_document`, `edit_document` (find and replace), `replace_section`,
  `add_to_document`, `add_chart` (bar, line, area, pie, scatter... drawn from numbers),
  `add_image` (from a URL or base64), `rewrite_document`, `delete_document` (asks first);
  `list_comments`, `add_comment`, `reply_comment`, `resolve_comment`; `list_suggestions`,
  `accept_suggestions`, `reject_suggestions`. The edit tools (and `add_chart`, `add_diagram`,
  `add_image`) take `as_suggestion` to propose a change as tracked changes instead of making
  it. Edits touch only the part they name, so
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
| `AMY_HUB_SECRET` | | Signs the hub's "who is opening Docs" tokens, for accounts (the hub sets it). Without it, the API key is the only way in. |

## API

All under `/api`, with `Authorization: Bearer <key>`: the API key (full access: Amy,
scripts), a session from `/api/auth/hub` (a person: what they can see), or a service key (a
bot: the spaces it's scoped to). Spaces are named by key or id.

| Method | Path | |
|---|---|---|
| POST | `/api/auth/hub` | `{token}` from the hub's Open button: `{session, user}`. No key needed. |
| POST | `/api/auth/sign-out` · GET `/api/me` · GET `/api/users` | Sign out; who you are (and your space); people who have signed in. |
| GET/POST | `/api/spaces` | Spaces you can see (with your role), or a new one `{key, name, description?}`. |
| GET/PATCH | `/api/spaces/{key}` | A space and its page tree; change `{name?, description?, home_id?, archived?}` (owner). |
| POST | `/api/spaces/{key}/transfer` | `{username}`: give the space to someone else (owner). |
| GET/PUT/DELETE | `/api/shares/{space\|page}/{ref}` | Who has it; share `{username, role}` (`username: "*"` is everyone signed in; spaces only); stop sharing (`?username=`). |
| GET | `/api/shared` | Spaces and pages shared with you. |
| GET/POST | `/api/service-keys` | Bots (admins); a new one `{name, spaces, role}` returns its key once. |
| PUT/DELETE | `/api/service-keys/{id}` | Change its spaces and role; revoke. `POST …/{id}/rotate` gives a new key. |
| PUT/DELETE | `/api/service-keys/hub/{id}` | The hub's service accounts (`{name, key_hash, grants: {spaces, role, scopes}}`; API key only). Unknown scopes come back in `notes`. |
| GET | `/api/scopes` | Everything a service account can be given. |
| GET | `/api/service-accounts/me` | Who this key is, its `scopes` (null: not limited) and spaces. |
| GET/POST | `/api/documents` | List (`?q=` searches, `?space=`, `?trash=true`) or create (`{title, html?, markdown?, space?, parent?}`). |
| POST | `/api/documents/batch` | Many new pages at once, all or nothing (`{space?, pages: [{title, markdown? or html?, ref?, parent?}], dry_run?}`): 201 saved, 200 dry run, 422 with every problem. |
| POST | `/api/documents/{id}/move` | `{space?, parent?, index?}`: move it (and the pages under it). |
| GET/PUT/DELETE | `/api/documents/{id}` | Read (with `role`, `space`, `ancestors`, `children`); save `{title?, html? or markdown?, base_version?, as_suggestion?}` (409 with the current document if it changed since `base_version`; `as_suggestion` writes the change as one suggestion, credited to you or the bot, and returns its id as `suggestion`); move to trash with the pages under it (`?forever=true` from the trash: the space's owner). |
| POST | `/api/documents/{id}/restore` | Take it out of the trash. |
| GET | `/api/documents/{id}/revisions[/{rev}]` | History; one version with its HTML. |
| POST | `/api/documents/{id}/revisions/{rev}/restore` | Restore a version (as a new one). |
| GET | `/api/documents/{id}/export?format=md\|html\|docx` | Download. |
| POST | `/api/import[?space=&parent=]` | Multipart `file`: .docx, .md, .html, .txt. |
| POST | `/api/images` | Multipart `file` (PNG, JPEG, GIF, WebP): `{src}` to use in a document. |
| POST | `/api/import/confluence/spaces` | `{site, email, token}`: the Cloud site's spaces, with the key each would get here. |
| POST | `/api/import/confluence/zip` | Multipart `file`: a space's HTML export; returns a `file` to import within an hour. |
| POST | `/api/import/confluence` | `{cloud: {site, email, token}` or `file`, `spaces: [{confluence, key}]}`: starts the import (202). |
| GET | `/api/import/confluence/{id}` | Its progress and summary (spaces, restricted pages, names kept as written, notes). |
| GET | `/api/confluence/pages/{page id}` | The Docs page a Confluence page was imported into: `{id}`. |
| GET | `/files/{id}/{name}` | An attached file (a download). No key needed: the random id is the key. |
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
| GET | `/api/events[?document=id]` | Server-sent events: `{type: created\|changed\|deleted\|moved\|comments\|space, document, space, version, by, client}` (only what you can see). |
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
