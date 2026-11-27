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

## Live changes

`service.Events` keeps a queue per open editor (and per document list); every change publishes
`{type, document, version, by}`. The browser reads `/api/events` over `fetch` (the key goes in
a header, which EventSource can't send) and reconnects after drops.

The editor saves with `base_version`. A newer version on the server answers 409 with the
current document: the editor shows "changed while you were editing" with **Use theirs** and
**Keep mine**. Without unsaved edits, it just loads the new version and says who changed it.

## Later

- In-editor AI through the AI Platform (rewrite a selection, summarize, continue writing).
- Image resizing in the editor, comments, suggestions mode.
- Real-time co-editing (Yjs) once the suite has more than one user per app.
