"""Docs' web API (``/api``), live change events, and the MCP endpoint (``/mcp``)."""

import asyncio
import json
import re
from typing import Literal

from amy_common.ai import AIClient, AIError
from amy_common.images import TYPES, ImageError, Images
from fastapi import (
    APIRouter,
    Depends,
    File,
    HTTPException,
    Query,
    Request,
    UploadFile,
    WebSocket,
)
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from app import __version__, convert, files, suggest, writer
from app.db import Conflict
from app.security import require_api_key
from app.service import ALL, Documents

public = APIRouter()
router = APIRouter(prefix="/api", dependencies=[Depends(require_api_key)])
mcp = APIRouter(dependencies=[Depends(require_api_key)])

MAX_HTML = 5_000_000
MAX_UPLOAD = 20_000_000


def _docs(request: Request) -> Documents:
    return request.app.state.docs


def _images(request: Request) -> Images:
    return request.app.state.images


def _full(doc: dict) -> dict:
    return {k: v for k, v in doc.items() if k != "text"}


@public.get("/health")
async def health() -> dict:
    return {"status": "ok", "version": __version__}


@router.get("/system")
async def system(request: Request) -> dict:
    s = request.app.state.settings
    return {"version": __version__, "ai": bool(s.ai_url and s.ai_key), "trash_days": s.trash_days}


# ---- documents ----


class NewDocument(BaseModel):
    title: str = Field(default="Untitled", max_length=300)
    html: str | None = Field(default=None, max_length=MAX_HTML)
    markdown: str | None = Field(default=None, max_length=MAX_HTML)


class DocumentPatch(BaseModel):
    title: str | None = Field(default=None, max_length=300)
    html: str | None = Field(default=None, max_length=MAX_HTML)
    # The version the editor started from; a newer one on the server is a conflict (409).
    base_version: int | None = None
    # The co-editing connection that saves (so its own save isn't sent back to it).
    client: str | None = Field(default=None, max_length=40)


@router.get("/documents")
async def list_documents(
    request: Request, q: str = Query("", max_length=200), trash: bool = False
) -> list[dict]:
    db = _docs(request).db
    if q.strip() and not trash:
        found = db.search(q, limit=200)
        return [{**{k: v for k, v in d.items() if k != "text"}, "preview": d["text"][:200]}
                for d in found]  # fmt: skip
    return db.list_documents(trash=trash)


@router.post("/documents", status_code=201)
async def create_document(request: Request, body: NewDocument) -> dict:
    html = (
        files.sanitize(body.html) if body.html is not None else convert.to_html(body.markdown or "")
    )
    return _full(_docs(request).create(body.title, html))


def _get(request: Request, doc_id: str, deleted: bool = False) -> dict:
    doc = _docs(request).db.get(doc_id, deleted=deleted)
    if doc is None:
        raise HTTPException(404, "No such document")
    return doc


@router.get("/documents/{doc_id}")
async def get_document(request: Request, doc_id: str) -> dict:
    return _full(_get(request, doc_id))


@router.put("/documents/{doc_id}")
async def save_document(request: Request, doc_id: str, body: DocumentPatch) -> dict:
    try:
        doc = _docs(request).save(
            doc_id,
            title=body.title,
            html=files.sanitize(body.html) if body.html is not None else None,
            base_version=body.base_version,
            client=body.client,
        )
    except KeyError:
        raise HTTPException(404, "No such document") from None
    except Conflict as exc:
        return JSONResponse(
            {"detail": "This document changed since you opened it", "current": _full(exc.current)},
            status_code=409,
        )
    return {k: doc[k] for k in ("id", "title", "version", "updated_at", "updated_by")}


@router.delete("/documents/{doc_id}", status_code=204)
async def delete_document(request: Request, doc_id: str, forever: bool = False) -> Response:
    docs = _docs(request)
    done = docs.db.purge(doc_id) if forever else docs.trash(doc_id)
    if not done:
        raise HTTPException(404, "No such document" + (" in the trash" if forever else ""))
    return Response(status_code=204)


@router.post("/documents/{doc_id}/restore")
async def restore_document(request: Request, doc_id: str) -> dict:
    if not _docs(request).untrash(doc_id):
        raise HTTPException(404, "No such document in the trash")
    return _full(_get(request, doc_id))


# ---- revisions ----


@router.get("/documents/{doc_id}/revisions")
async def list_revisions(request: Request, doc_id: str) -> list[dict]:
    _get(request, doc_id)
    return _docs(request).db.revisions(doc_id)


@router.get("/documents/{doc_id}/revisions/{rev_id}")
async def get_revision(request: Request, doc_id: str, rev_id: str) -> dict:
    rev = _docs(request).db.revision(doc_id, rev_id)
    if rev is None:
        raise HTTPException(404, "No such revision")
    return rev


@router.post("/documents/{doc_id}/revisions/{rev_id}/restore")
async def restore_revision(request: Request, doc_id: str, rev_id: str) -> dict:
    docs = _docs(request)
    rev = docs.db.revision(doc_id, rev_id)
    if rev is None:
        raise HTTPException(404, "No such revision")
    stamp = f"version {rev['version']}"
    doc = docs.save(
        doc_id, title=rev["title"], html=rev["html"], author="you",
        note=f"Restored {stamp}", new_revision=True,
    )  # fmt: skip
    return _full(doc)


# ---- import / export ----

EXPORTS = {
    "md": ("text/markdown; charset=utf-8", "md"),
    "html": ("text/html; charset=utf-8", "html"),
    "docx": ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", "docx"),
}


@router.get("/documents/{doc_id}/export")
async def export_document(
    request: Request, doc_id: str, format: Literal["md", "html", "docx"] = "md"
) -> Response:
    doc = _get(request, doc_id)
    title, html = doc["title"], doc["html"]
    if format == "md":
        body: bytes = files.export_markdown(title, html).encode()
    elif format == "html":
        body = files.export_html(title, html, _images(request)).encode()
    else:
        body = files.export_docx(title, html, _images(request))
    media, ext = EXPORTS[format]
    name = re.sub(r"[^\w\- ]+", "", title).strip()[:80] or "document"
    return Response(
        body,
        media_type=media,
        headers={"Content-Disposition": f'attachment; filename="{name}.{ext}"'},
    )


@router.post("/import", status_code=201)
async def import_document(request: Request, file: UploadFile = File(...)) -> dict:  # noqa: B008
    data = await file.read(MAX_UPLOAD + 1)
    if len(data) > MAX_UPLOAD:
        raise HTTPException(413, "That file is too big (20 MB at most).")
    try:
        title, html = files.import_file(file.filename or "Imported", data, _images(request))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return _full(
        _docs(request).create(title, html, author="import", note=f"Imported {file.filename}")
    )


# ---- images ----


@router.post("/images", status_code=201)
async def upload_image(request: Request, file: UploadFile = File(...)) -> dict:  # noqa: B008
    data = await file.read(MAX_UPLOAD + 1)
    try:
        return {"src": _images(request).save(data)}
    except ImageError as exc:
        raise HTTPException(400, str(exc)) from exc


@public.get("/images/{name}")
async def image(request: Request, name: str) -> FileResponse:
    """Images load without the key (an <img> can't send it): the random name is the key."""
    path = _images(request).path(name)
    if path is None:
        raise HTTPException(404, "No such image")
    return FileResponse(
        path,
        media_type=TYPES[path.suffix[1:]],
        headers={
            "Cache-Control": "private, max-age=31536000, immutable",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'",
        },
    )


# ---- comments ----


class NewComment(BaseModel):
    body: str = Field(min_length=1, max_length=20_000)
    thread: str | None = Field(default=None, max_length=40)  # reply to this thread
    quote: str = Field(default="", max_length=2000)  # the text a new thread is attached to


class ThreadPatch(BaseModel):
    resolved: bool


def threads(doc: dict, comments: list[dict]) -> list[dict]:
    """Comments grouped into threads, with the text each one is still attached to (None when
    that text is gone from the document)."""
    anchored = suggest.anchored_text(doc["html"])
    out: dict[str, dict] = {}
    for c in comments:
        t = out.setdefault(c["thread"], {"id": c["thread"], "comments": []})
        if c["id"] == c["thread"]:
            t |= {"quote": c["quote"], "resolved_at": c["resolved_at"], "author": c["author"],
                  "created_at": c["created_at"]}  # fmt: skip
        t["comments"].append(c)
    for t in out.values():
        t["anchored"] = anchored.get(t["id"])
        t.setdefault("quote", "")
        t.setdefault("resolved_at", None)
    return list(out.values())


@router.get("/documents/{doc_id}/comments")
async def list_comments(request: Request, doc_id: str) -> list[dict]:
    doc = _get(request, doc_id)
    return threads(doc, _docs(request).db.comments(doc_id))


@router.post("/documents/{doc_id}/comments", status_code=201)
async def add_comment(request: Request, doc_id: str, body: NewComment) -> dict:
    docs = _docs(request)
    _get(request, doc_id)
    if body.thread and not any(c["id"] == body.thread for c in docs.db.comments(doc_id)):
        raise HTTPException(404, "No such comment thread")
    c = docs.db.add_comment(doc_id, "you", body.body.strip(), body.thread, body.quote)
    docs.events.publish(doc_id, {"type": "comments", "by": "you"})
    return c


@router.patch("/documents/{doc_id}/comments/{thread}")
async def resolve_thread(request: Request, doc_id: str, thread: str, body: ThreadPatch) -> dict:
    docs = _docs(request)
    if not docs.db.resolve_thread(doc_id, thread, body.resolved):
        raise HTTPException(404, "No such comment thread")
    docs.events.publish(doc_id, {"type": "comments", "by": "you"})
    return {"id": thread, "resolved": body.resolved}


@router.delete("/documents/{doc_id}/comments/{comment_id}", status_code=204)
async def delete_comment(request: Request, doc_id: str, comment_id: str) -> Response:
    """Delete a reply, or a whole thread by its first comment. The editor removes the
    thread's highlight from the text itself (it may hold unsaved edits)."""
    docs = _docs(request)
    if not docs.db.delete_comment(doc_id, comment_id):
        raise HTTPException(404, "No such comment")
    docs.events.publish(doc_id, {"type": "comments", "by": "you"})
    return Response(status_code=204)


# ---- suggestions ----


class SuggestionIds(BaseModel):
    ids: list[str] | None = None  # None: all of them


@router.get("/documents/{doc_id}/suggestions")
async def list_suggestions(request: Request, doc_id: str) -> list[dict]:
    return suggest.listing(_get(request, doc_id)["html"])


@router.post("/documents/{doc_id}/suggestions/{action}")
async def resolve_suggestions(
    request: Request, doc_id: str, action: Literal["accept", "reject"], body: SuggestionIds
) -> dict:
    doc = _get(request, doc_id)
    ids = set(body.ids) if body.ids is not None else None
    fn = suggest.accepted if action == "accept" else suggest.rejected
    html = fn(doc["html"], ids)
    if html == doc["html"]:
        return _full(doc)
    n = len(ids) if ids is not None else len(suggest.listing(doc["html"]))
    verb = "Accepted" if action == "accept" else "Rejected"
    note = f"{verb} {n} suggestion{'s' if n != 1 else ''}"
    return _full(_docs(request).save(doc_id, html=html, author="you", note=note, new_revision=True))


# ---- conversions (for the editor's AI help) ----


class Markdown(BaseModel):
    markdown: str = Field(max_length=MAX_HTML)


class Html(BaseModel):
    html: str = Field(max_length=MAX_HTML)


@router.post("/convert/html")
async def markdown_to_html(body: Markdown) -> dict:
    return {"html": files.sanitize(convert.to_html(body.markdown))}


@router.post("/convert/markdown")
async def html_to_markdown(body: Html) -> dict:
    return {"markdown": convert.to_markdown(suggest.accepted(files.sanitize(body.html)))}


# ---- AI writing help ----


def _ai(request: Request) -> AIClient:
    s = request.app.state.settings
    return AIClient(s.ai_url, s.ai_key, request.app.state.http, app="Docs")


async def _model(request: Request, ai: AIClient) -> str:
    chosen = _docs(request).db.setting("ai_model")
    if chosen:
        return chosen
    models = await ai.chat_models()
    if not models:
        raise AIError("The AI Platform has no chat models yet. Download one on its Models page.")
    return models[0].id


class SettingsPatch(BaseModel):
    ai_model: str | None = Field(default=None, max_length=200)


@router.get("/settings")
async def get_settings(request: Request) -> dict:
    return {"ai": _ai(request).configured, "ai_model": _docs(request).db.setting("ai_model")}


@router.put("/settings")
async def put_settings(request: Request, body: SettingsPatch) -> dict:
    if body.ai_model is not None:
        _docs(request).db.set_setting("ai_model", body.ai_model.strip())
    return await get_settings(request)


@router.get("/ai/models")
async def ai_models(request: Request) -> dict:
    ai = _ai(request)
    if not ai.configured:
        return {"configured": False, "models": [], "error": None}
    try:
        models = [m.id for m in await ai.chat_models()]
    except AIError as exc:
        return {"configured": True, "models": [], "error": str(exc)}
    return {"configured": True, "models": models, "error": None}


class Write(BaseModel):
    action: str = Field(max_length=20)
    text: str | None = Field(default=None, max_length=MAX_HTML)  # Markdown
    html: str | None = Field(default=None, max_length=MAX_HTML)  # or the editor's HTML
    instruction: str = Field(default="", max_length=2000)
    language: str = Field(default="", max_length=60)
    title: str = Field(default="", max_length=300)


@router.post("/ai/write")
async def ai_write(request: Request, body: Write) -> StreamingResponse:
    """Rewrite a selection (or continue the text): server-sent events {"text"} as the model
    writes, then {"done": true}, or {"error"}."""
    ai = _ai(request)
    text = body.text
    if text is None:
        text = convert.to_markdown(suggest.accepted(files.sanitize(body.html or "")))
    if not text.strip() and body.action != "continue":
        raise HTTPException(400, "Select some text first.")
    try:
        msgs = writer.messages(body.action, text, body.instruction, body.language, body.title)
    except writer.WriteError as exc:
        raise HTTPException(400, str(exc)) from exc

    async def stream():
        try:
            model = await _model(request, ai)
            async for chunk in writer.stream(ai, model, msgs):
                yield f"data: {json.dumps({'text': chunk})}\n\n"
            yield 'data: {"done": true}\n\n'
        except AIError as exc:
            yield f"data: {json.dumps({'error': str(exc)})}\n\n"

    headers = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    return StreamingResponse(stream(), media_type="text/event-stream", headers=headers)


# ---- co-editing ----


@public.websocket("/api/collab/{doc_id}")
async def collab(ws: WebSocket, doc_id: str) -> None:
    """Real-time co-editing (see app/collab.py). The key comes in the first message."""
    await ws.app.state.collab.serve(ws, doc_id)


# ---- live changes ----


@router.get("/events")
async def events(request: Request, document: str | None = None) -> StreamingResponse:
    """Server-sent events: {"type": "created" | "changed" | "deleted", "document", "version",
    "by"} for one document, or for all of them."""
    hub = _docs(request).events
    channel = document or ALL

    async def stream():
        q = hub.subscribe(channel)
        try:
            yield "retry: 3000\n\n"
            while not await request.is_disconnected():
                try:
                    event = await asyncio.wait_for(q.get(), 15)
                except TimeoutError:
                    yield ": ping\n\n"
                    continue
                yield f"data: {json.dumps(event)}\n\n"
        finally:
            hub.unsubscribe(channel, q)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ---- MCP ----


@mcp.post("/mcp")
async def mcp_post(request: Request) -> Response:
    return await request.app.state.mcp.handle(request)


@public.get("/mcp")
async def mcp_get() -> Response:
    # No server-initiated stream: every answer comes back on its POST.
    return Response(status_code=405, headers={"Allow": "POST"})
