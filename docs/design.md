# Docs: design

## Storage

One SQLite database (`/data/docs.db`): `documents` (current title and HTML, plain text for
search, a version number, who changed it last, `deleted_at` for the trash) and `revisions`
(full snapshots). Editor autosaves update the newest revision while the same person keeps
editing within 10 minutes; Amy's edits, imports and restores always start a new one. At most
200 revisions per document.

Every save goes through `files.sanitize`: the editor's tags and a few attributes (task-list
data, link targets, alignment and highlight colors), nothing that runs or loads.

## How Amy edits (app/convert.py)

The stored format is the editor's HTML; Amy works in Markdown. Converting a whole document
back and forth would lose what Markdown can't say (alignment, highlight colors), so edits are
done per **block**: the document is its list of top-level blocks, and an edit converts only the
blocks it changes.

- `edit_document` finds the text in each block's Markdown and rewrites just those blocks (a
  match that spans blocks falls back to the whole document).
- Sections are addressed by heading: a heading block and what follows, up to the next heading
  of the same or a higher level. `replace_section` and `add_to_document` work on those.
- Adding bullets right after a list joins that list.

Tool errors are written as advice for the model ("That text appears 2 times; include more
around it"), and tools take a document's id or its title.

## Images and charts (app/images.py, app/charts.py)

Images are files in `/data/images` named by 128 random bits, served at `/images/<name>`
without the key (an `<img>` can't send a header; the name is the capability) with `nosniff` and
a `default-src 'none'` CSP. Uploads are decoded with Pillow, so only real PNG, JPEG, GIF and
WebP are kept (no SVG: it can carry scripts), and big ones are scaled to 2400 px. The
sanitizer keeps an `<img>` only if its src is one of ours, so documents never load anything
from elsewhere. Word imports and pasted HTML have their embedded pictures stored the same way.
A daily sweep deletes images no document or revision points to (after a day's grace).

In the stored HTML an image is its own top-level block (`<img>`, not inside a `<p>`); in
Markdown it's `![alt](/images/...)`.

`add_chart` draws with matplotlib (Agg) to PNG, so charts look the same in the editor, the
HTML export and Word. Colors are a validated colorblind-safe categorical order on a white card,
used in order and never cycled: more than 8 series is refused with advice, and pies fold their
smallest slices into "Other".

## Comments

Threads live in the `comments` table (a thread is its first comment; replies point at it;
resolving marks the first one). The text a thread is about is marked in the document with
`<span data-comment="thread id">`, a mark that can overlap others, so it travels with the text
through edits, copy and paste, and live editing; deleting a thread removes the mark in the
editor. A thread whose text was deleted keeps the quote it was made on and says so. Amy's
`add_comment` anchors on an exact phrase (`suggest.anchor`, across formatting within a block).

## Suggestions (track changes)

Suggested insertions are `<ins data-suggestion="id" data-by="you|amy">`, suggested deletions
`<del ...>` (parsed ahead of plain strike-through). In suggesting mode the editor intercepts
typing, Backspace/Delete, paste and cut (ProseMirror `handleTextInput`, `handleKeyDown`,
`handlePaste`): deleted text gets the delete mark instead of going, typed text gets the insert
mark; deleting your own pending insertion removes it for real; consecutive typing continues one
suggestion. Formatting and paragraph breaks are made directly. Accepting drops `del` text and
unwraps `ins`; rejecting does the opposite; paragraphs that only held removed text go too.

Amy's edit tools with `as_suggestion` compute the edit as usual, then diff the old and new
documents block by block (`suggest.as_suggestion`): unchanged blocks stay as they were; a
changed plain paragraph or heading gets a word-level diff; other changed blocks are shown
whole as deleted and inserted. One id per call, so a change is accepted or rejected as a unit.

What Amy reads (`read_document`), search text and exports are the document with suggestions
accepted. When Amy edits a block that has suggestions, its suggestions count as accepted in
that block.

## Writing help

The editor sends the selection (as HTML; the server turns it into Markdown) and an action to
`/api/ai/write`; the server asks the AI Platform (`amy_common.ai`, the suite's shared client: no
thinking, `<think>` stripped; the suite's writing model unless one is picked in Settings) with a fixed prompt per action and streams the text back as server-sent
events, dropping code fences a model wraps around its answer. "Continue writing" sends the
document up to the cursor. The result is shown as it arrives and only goes into the document
when the user picks Replace or Insert; the Markdown is converted to editor HTML by the server.
The model is a setting (`/api/settings`); empty means the first chat model the platform has.

## Live editing (app/collab.py, frontend/src/collab.ts)

Editors with the same document open share a Yjs document over a WebSocket per editor at
`/api/collab/{id}`. The protocol is ours and small: an auth message (the key can't go in a
header or the URL), then binary frames for Yjs updates and awareness (cursors, names). The
server keeps one pycrdt document per open document, merging updates so newcomers get the
whole state, and relays everything to the others. TipTap's Collaboration and
CollaborationCaret extensions bind the editor to it (and replace the editor's own undo with
Yjs's, which only undoes your own changes).

The stored HTML stays the source of truth; the shared document exists only while someone has
the document open, and is dropped when the last editor leaves.

- **Seeding**: the first editor into a room loads the stored HTML into the shared document.
  Others wait for it; if it leaves first, the next one is asked.
- **Saving**: one editor, the room's leader, saves the HTML (the normal PUT, with its
  `client` id and `base_version`) shortly after any change, its own or anyone else's. The
  others never save the text (they do save title changes). When the leader leaves, the next
  editor takes over and saves.
- **Changes from outside** (Amy's tools, restoring a version): every change publishes an event
  with the `client` that made it; when it isn't someone in the room, the leader is told to
  reload, loads the stored version into the editor as one change, and it reaches everyone
  through Yjs. Typing in the second or so between Amy's save and the reload can be lost from
  the text (the previous version is in History). A leader's save that loses a race (409)
  takes the server's version the same way.
- **Without the WebSocket** (a proxy that blocks it), editors fall back to the v0.2 behavior:
  saves with `base_version` and the "changed while you were editing" banner.
- Losing the connection mid-session saves what the leader has and rejoins after a moment.

## Live changes

`service.Events` keeps a queue per open editor (and per document list); every change publishes
`{type, document, version, by}`. The browser reads `/api/events` over `fetch` (the key goes in
a header, which EventSource can't send) and reconnects after drops.

The editor saves with `base_version`. A newer version on the server answers 409 with the
current document: the editor shows "changed while you were editing" with **Use theirs** and
**Keep mine**. Without unsaved edits, it just loads the new version and says who changed it.

## Later

- Accounts instead of names typed per browser for live editing and comments (waits for the
  suite's shared identity).
- Persisting the shared Yjs document across server restarts, offline editing.
- Writing help that writes as a suggestion when suggesting mode is on.
